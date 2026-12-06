"""Reconciliation engine: proves the cross-service financial invariants and reports discrepancies.

Mutabakat motoru: servisler arası finansal değişmezleri doğrular ve uyumsuzlukları raporlar.

Checks (docs/api.md §8) / Kontroller:

* ``trial_balance`` – INV-2: Σ debits = Σ credits per currency in the ledger (else CRITICAL).
  Defterde para birimi başına Σ borç = Σ alacak (aksi halde KRİTİK).
* ``account_vs_ledger`` – ARCHITECTURE §2.1: ledger balance == available + reserved for every account.
  Differences on accounts with in-flight payments (or younger than the grace window) are LOW "in-flight"
  information; anything else is HIGH, journal integrity problems are CRITICAL.
  Her hesap için defter bakiyesi == kullanılabilir + rezerve. İşlemdeki ödemesi olan (veya tolerans
  süresinden genç) hesaplardaki farklar DÜŞÜK "işlemde" bilgisidir; diğerleri YÜKSEK, yevmiye bütünlüğü
  sorunları KRİTİK'tir.
* ``pending_payments`` – non-terminal payments older than the threshold (MEDIUM; LOW when parked for
  fraud review). / Eşikten eski, terminal olmayan ödemeler.
* ``stuck_sagas`` – sagas in ``STUCK`` (HIGH). / ``STUCK`` durumundaki sagalar.
* ``outbox_backlog`` – every service's outbox: FAILED rows (HIGH), old PENDING rows (MEDIUM).
  Her servisin outbox'ı: FAILED satırlar (YÜKSEK), eski PENDING satırlar (ORTA).
* ``expired_reservations`` – reservations still RESERVED after ``expires_at`` (MEDIUM).
  Süresi dolmuş ama hâlâ RESERVED olan rezervasyonlar.
* ``completed_without_ledger`` – INV-11: every COMPLETED payment references a posted ledger entry
  (CRITICAL). / Her tamamlanmış ödeme deftere işlenmiş bir kayda bağlı olmalıdır.

A check whose upstream service is unreachable is ``ERROR`` – never ``PASS``. Reconciliation is strictly
read-only towards other services: discrepancies are reported, never auto-corrected.
Erişilemeyen servise bağlı kontrol ``ERROR`` olur – asla ``PASS`` değil. Mutabakat diğer servisler için
yalnızca okuma yapar: uyumsuzluklar raporlanır, asla otomatik düzeltilmez.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.context import get_correlation_id
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.envelope import new_event
from finflow_common.events.schemas import AuditOutcome, SagaStatus
from finflow_common.logging import get_logger
from finflow_common.money import format_amount
from finflow_common.outbox.django_app.services import add_to_outbox, outbox_stats

from projections import event_sourcing
from projections.models import AccountDirectory, PaymentFact, SagaFact
from reconciliation.clients import InternalApi, ServiceClients, fetch_all_items
from reconciliation.models import Discrepancy, ReconciliationReport

log = get_logger(__name__)

PASS, FAIL, ERROR = "PASS", "FAIL", "ERROR"
LOW, MEDIUM, HIGH, CRITICAL = "LOW", "MEDIUM", "HIGH", "CRITICAL"
#: Severities that make a check FAIL (LOW is informational). / Kontrolü FAIL yapan önem dereceleri.
FAILING_SEVERITIES = frozenset({MEDIUM, HIGH, CRITICAL})

CHECK_NAMES: tuple[str, ...] = (
    "trial_balance",
    "account_vs_ledger",
    "pending_payments",
    "stuck_sagas",
    "outbox_backlog",
    "expired_reservations",
    "completed_without_ledger",
    "event_sourced_balances",
)
STALE_RUNNING_AFTER = timedelta(minutes=10)
REFERENCE_CHECK_CHUNK = 200


class ContractError(ValueError):
    """An upstream response violates the API contract (e.g. float amount). / Sözleşme ihlali."""


def to_decimal(value: Any, field_name: str = "amount") -> Decimal:
    """Parse a JSON money string. Floats are a contract violation (ARCHITECTURE §3).

    JSON para metnini ``Decimal``'e çevirir. Float değerler sözleşme ihlalidir.
    """
    if isinstance(value, bool | float):
        raise ContractError(f"{field_name} must be a string, got {type(value).__name__}")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        try:
            result = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ContractError(f"{field_name} is not a decimal: {value!r}") from exc
    else:
        raise ContractError(f"{field_name} has unsupported type {type(value).__name__}")
    if not result.is_finite():
        raise ContractError(f"{field_name} must be finite")
    return result


def money_str(value: Decimal) -> str:
    """Canonical 2-decimal string unless extra precision would be hidden. / Kanonik tutar metni."""
    quantized = value.quantize(Decimal("0.01"))
    return format_amount(value) if quantized == value else f"{value:f}"


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = parse_datetime(str(value))
    except ValueError:
        return None
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _uuid_str(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


@dataclass
class Finding:
    """A discrepancy draft (persisted as ``Discrepancy``). / Uyumsuzluk taslağı."""

    check: str
    severity: str
    resource_type: str
    resource_id: str
    message: str
    expected: str | None = None
    actual: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class CheckResult:
    status: str
    details: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    @classmethod
    def from_findings(cls, findings: list[Finding], details: dict[str, Any]) -> CheckResult:
        failing = any(f.severity in FAILING_SEVERITIES for f in findings)
        return cls(FAIL if failing else PASS, details, findings)

    @classmethod
    def error(cls, exc: BaseException, details: dict[str, Any] | None = None,
              findings: list[Finding] | None = None) -> CheckResult:
        info = dict(details or {})
        info["error"] = _error_text(exc)
        return cls(ERROR, info, findings or [])


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, ApiError):
        return f"{exc.code}: {exc.message}"
    return f"{exc.__class__.__name__}: {exc}"[:500]


def overall_status(results: dict[str, CheckResult]) -> str:
    """BALANCED (all PASS) · DISCREPANCIES (any FAIL) · ERROR (any ERROR, no FAIL)."""
    statuses = {r.status for r in results.values()}
    if FAIL in statuses:
        return ReconciliationReport.Status.DISCREPANCIES
    if ERROR in statuses:
        return ReconciliationReport.Status.ERROR
    return ReconciliationReport.Status.BALANCED


def _chunks[T](items: list[T], size: int) -> Iterable[list[T]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class ReconciliationService:
    """Runs all checks against injectable clients. / Tüm kontrolleri enjekte edilebilir istemcilerle çalıştırır."""

    def __init__(
        self,
        clients: ServiceClients,
        *,
        inflight_grace_seconds: int | None = None,
        pending_threshold_seconds: int | None = None,
        outbox_max_age_seconds: int | None = None,
        completed_lookback_seconds: int | None = None,
        page_size: int | None = None,
        clock: Callable[[], datetime] | None = None,
        local_outbox_stats: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.clients = clients
        self.grace = timedelta(seconds=inflight_grace_seconds if inflight_grace_seconds is not None
                               else settings.RECONCILIATION_INFLIGHT_GRACE_SECONDS)
        self.pending_threshold = (pending_threshold_seconds if pending_threshold_seconds is not None
                                  else settings.RECONCILIATION_PENDING_THRESHOLD_SECONDS)
        self.outbox_max_age = (outbox_max_age_seconds if outbox_max_age_seconds is not None
                               else settings.RECONCILIATION_OUTBOX_MAX_AGE_SECONDS)
        self.completed_lookback = timedelta(seconds=completed_lookback_seconds if completed_lookback_seconds
                                            is not None else settings.RECONCILIATION_COMPLETED_LOOKBACK_SECONDS)
        self.page_size = page_size or settings.RECONCILIATION_PAGE_SIZE
        self.clock = clock or timezone.now
        self.local_outbox_stats = local_outbox_stats or (lambda: outbox_stats(settings.SERVICE_NAME))

    # ----------------------------------------------------------------------------------------------
    # Orchestration / Akış
    # ----------------------------------------------------------------------------------------------
    def run(self, *, trigger: str = ReconciliationReport.Trigger.SCHEDULED,
            principal: Principal | None = None) -> ReconciliationReport:
        """Run every check, persist report + discrepancies, emit events via the outbox.

        Tüm kontrolleri çalıştırır; raporu ve uyumsuzlukları kaydeder, olayları outbox ile yayımlar.
        HTTP calls happen *outside* any DB transaction; results are written in one transaction.
        HTTP çağrıları DB işlemi *dışında* yapılır; sonuçlar tek bir işlemde yazılır.
        """
        started = self.clock()
        t0 = time.perf_counter()
        ReconciliationReport.objects.filter(
            status=ReconciliationReport.Status.RUNNING, started_at__lt=started - STALE_RUNNING_AFTER
        ).update(status=ReconciliationReport.Status.ERROR, finished_at=started,
                 checks={"error": "run interrupted / çalışma yarıda kesildi"})
        report = ReconciliationReport.objects.create(
            status=ReconciliationReport.Status.RUNNING,
            trigger=trigger,
            triggered_by=principal.user_id if principal else None,
            started_at=started,
            correlation_id=get_correlation_id()[:100],
        )
        results = self.run_checks()
        findings = [f for r in results.values() for f in r.findings]
        status = overall_status(results)
        with transaction.atomic():
            Discrepancy.objects.bulk_create([
                Discrepancy(
                    report=report,
                    check_name=f.check,
                    severity=f.severity,
                    resource_type=f.resource_type,
                    resource_id=str(f.resource_id)[:200],
                    expected=f.expected,
                    actual=f.actual,
                    message=f.message,
                    details=f.details,
                )
                for f in findings
            ])
            report.status = status
            report.checks = {name: {"status": r.status, "details": r.details} for name, r in results.items()}
            report.finished_at = self.clock()
            report.duration_ms = int((time.perf_counter() - t0) * 1000)
            report.discrepancy_count = len(findings)
            report.save()
            add_to_outbox(new_event(
                "reconciliation.completed",
                {"report_id": report.id, "status": status, "discrepancy_count": len(findings),
                 "run_at": report.started_at},
                producer=settings.SERVICE_NAME,
                key=str(report.id),
            ))
            add_to_outbox(audit_event(
                service=settings.SERVICE_NAME,
                action="reconciliation.run",
                resource_type="reconciliation_report",
                resource_id=report.id,
                principal=principal,
                outcome=AuditOutcome.SUCCESS if status != ReconciliationReport.Status.ERROR else AuditOutcome.FAILURE,
                details={"status": status, "trigger": trigger, "discrepancy_count": len(findings),
                         "checks": {name: r.status for name, r in results.items()}},
            ))
        by_severity: dict[str, int] = {}
        for f in findings:
            by_severity[f.severity] = by_severity.get(f.severity, 0) + 1
        level = log.warning if status != ReconciliationReport.Status.BALANCED else log.info
        level("reconciliation_completed", report_id=str(report.id), status=status, trigger=trigger,
              discrepancies=by_severity, duration_ms=report.duration_ms)
        return report

    def run_checks(self) -> dict[str, CheckResult]:
        results: dict[str, CheckResult] = {}
        for name in CHECK_NAMES:
            try:
                results[name] = getattr(self, f"check_{name}")()
            except Exception as exc:  # noqa: BLE001 - any failure → ERROR, never PASS
                log.warning("reconciliation_check_error", check=name, error=_error_text(exc))
                results[name] = CheckResult.error(exc)
        return results

    def _all(self, client: InternalApi, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return fetch_all_items(client, path, params, page_size=self.page_size)

    # ----------------------------------------------------------------------------------------------
    # trial_balance (INV-2)
    # ----------------------------------------------------------------------------------------------
    def check_trial_balance(self) -> CheckResult:
        """Σ debits must equal Σ credits per currency – recomputed here, the ``balanced`` flag is not trusted.

        Para birimi başına Σ borç = Σ alacak olmalı – burada yeniden hesaplanır, ``balanced`` bayrağına güvenilmez.
        """
        data = self.clients.ledger.get("/internal/v1/trial-balance")
        findings: list[Finding] = []
        rows = []
        for item in data.get("currencies") or []:
            currency = str(item.get("currency"))
            debits = to_decimal(item.get("total_debits"), "total_debits")
            credits = to_decimal(item.get("total_credits"), "total_credits")
            difference = debits - credits
            balanced = difference == 0
            rows.append({"currency": currency, "total_debits": money_str(debits), "total_credits": money_str(credits),
                         "difference": money_str(difference), "balanced": balanced})
            if not balanced:
                findings.append(Finding(
                    "trial_balance", CRITICAL, "currency", currency,
                    f"Trial balance for {currency} is off by {money_str(difference)}: Σdebits ≠ Σcredits (INV-2)",
                    expected=money_str(debits), actual=money_str(credits),
                    details={"difference": money_str(difference)},
                ))
        # Ledger shards (ADR-0015): every shard balanced on its own, inter-entity clearing mirrored.
        # Defter parçaları: her parça kendi içinde dengeli, kişilikler arası takas aynalı.
        for shard in data.get("shards") or []:
            if not shard.get("balanced"):
                findings.append(Finding(
                    "trial_balance", CRITICAL, "ledger_shard", str(shard.get("shard")),
                    f"Ledger shard {shard.get('shard')} is not balanced on its own (INV-1 per shard)",
                    expected="balanced", actual="unbalanced"))
        for pair in data.get("intershard") or []:
            if not pair.get("mirrored"):
                a, b, currency = pair.get("shard"), pair.get("peer"), pair.get("currency")
                findings.append(Finding(
                    "trial_balance", CRITICAL, "intershard_clearing", f"{a}-{b}:{currency}",
                    f"Inter-entity clearing {a}↔{b} in {currency} does not mirror: {pair.get('balance')} vs "
                    f"{pair.get('peer_balance')} – an entry was posted in one shard only",
                    expected="balance + peer_balance = 0",
                    actual=f"{pair.get('balance')} + {pair.get('peer_balance')}", details=pair))
        if data.get("all_balanced") is False and not findings:
            findings.append(Finding("trial_balance", CRITICAL, "ledger", "trial-balance",
                                    "Ledger reports an unbalanced trial balance (INV-2)",
                                    expected="all_balanced=true", actual="all_balanced=false"))
        details = {"currencies": rows, "entry_count": data.get("entry_count"), "all_balanced": not findings,
                   "shards": data.get("shards") or [], "intershard": data.get("intershard") or []}
        return CheckResult.from_findings(findings, details)

    # ----------------------------------------------------------------------------------------------
    # account_vs_ledger (ARCHITECTURE §2.1)
    # ----------------------------------------------------------------------------------------------
    def _inflight_accounts(self, now: datetime) -> tuple[set[str], str | None]:
        """Accounts touched by in-flight payments (+ recently finished ones and very young accounts).

        İşlemdeki ödemelerin (ve yakın zamanda biten ödemelerin) dokunduğu hesaplar ile çok yeni hesaplar.
        Sources: payment-service pending list (authoritative) + local projections for the grace window
        (a payment may complete between the balance reads). Returns ``(accounts, error)``.
        Kaynaklar: ödeme servisinin bekleyen listesi + tolerans penceresi için yerel projeksiyonlar.
        """
        accounts: set[str] = set()
        error: str | None = None
        pending_ids: list[str] = []
        try:
            for p in self._all(self.clients.payment, "/internal/v1/payments/pending", {"older_than_seconds": 0}):
                for key in ("source_account_id", "destination_account_id"):
                    if p.get(key):
                        accounts.add(str(p[key]))
                pid = _uuid_str(p.get("payment_id") or p.get("id"))
                if pid:
                    pending_ids.append(pid)
        except Exception as exc:  # noqa: BLE001
            error = _error_text(exc)
        since = now - self.grace
        recent = PaymentFact.objects.filter(
            Q(payment_id__in=pending_ids) | Q(status_changed_at__gte=since) | Q(created_at__gte=since)
        ).values_list("source_account_id", "destination_account_id")
        for src, dst in recent:
            accounts.update(str(a) for a in (src, dst) if a)
        young = AccountDirectory.objects.filter(created_at__gte=since).values_list("account_id", flat=True)
        accounts.update(str(a) for a in young)
        return accounts, error

    def check_account_vs_ledger(self) -> CheckResult:
        """Ledger balance == available + reserved for every account (never auto-corrected).

        Her hesap için defter bakiyesi == kullanılabilir + rezerve bakiye (asla otomatik düzeltilmez).
        """
        now = self.clock()
        ledger_items = self._all(self.clients.ledger, "/internal/v1/balances")
        account_items = self._all(self.clients.account, "/internal/v1/balances")
        inflight, inflight_error = self._inflight_accounts(now)

        ledger_by_ref = {str(i.get("account_ref")): i for i in ledger_items}
        findings: list[Finding] = []
        seen: set[str] = set()
        mismatches = in_flight_count = 0

        for ref, led in ledger_by_ref.items():
            # Journal integrity: stored balance must equal the balance recomputed from lines.
            # Yevmiye bütünlüğü: saklanan bakiye satırlardan yeniden hesaplanan bakiyeye eşit olmalı.
            if led.get("computed_balance") is not None:
                stored = to_decimal(led.get("balance"), "balance")
                computed = to_decimal(led.get("computed_balance"), "computed_balance")
                if stored != computed:
                    findings.append(Finding(
                        "account_vs_ledger", CRITICAL, "ledger_account", ref,
                        f"Ledger account {ref}: stored balance {money_str(stored)} ≠ balance recomputed from "
                        f"journal lines {money_str(computed)}",
                        expected=money_str(computed), actual=money_str(stored), details={"kind": "ledger_integrity"},
                    ))

        for acc in account_items:
            account_id = str(acc.get("account_id"))
            seen.add(account_id)
            currency = acc.get("currency")
            available = to_decimal(acc.get("available_balance"), "available_balance")
            reserved = to_decimal(acc.get("reserved_balance"), "reserved_balance")
            operational = available + reserved
            if reserved < 0:
                findings.append(Finding(
                    "account_vs_ledger", CRITICAL, "account", account_id,
                    f"Account {account_id} has a negative reserved balance {money_str(reserved)} (INV-6)",
                    expected=">= 0.00", actual=money_str(reserved), details={"kind": "negative_reserved"},
                ))
            led = ledger_by_ref.get(account_id)
            ledger_balance = to_decimal(led.get("balance"), "balance") if led else Decimal("0")
            if led and led.get("currency") and currency and led.get("currency") != currency:
                findings.append(Finding(
                    "account_vs_ledger", CRITICAL, "account", account_id,
                    f"Currency mismatch for {account_id}: account {currency} vs ledger {led.get('currency')}",
                    expected=str(currency), actual=str(led.get("currency")), details={"kind": "currency_mismatch"},
                ))
            if ledger_balance == operational:
                continue
            mismatches += 1
            difference = operational - ledger_balance
            details = {
                "kind": "balance_mismatch",
                "currency": currency,
                "customer_id": acc.get("customer_id"),
                "available_balance": money_str(available),
                "reserved_balance": money_str(reserved),
                "ledger_balance": money_str(ledger_balance),
                "difference": money_str(difference),
                "ledger_account_missing": led is None,
            }
            if account_id in inflight:
                # Saga between POST_LEDGER and CAPTURE (or just finished): expected, transient.
                # Saga POST_LEDGER ile CAPTURE arasında (veya yeni bitti): beklenen, geçici fark.
                in_flight_count += 1
                details["in_flight"] = True
                findings.append(Finding(
                    "account_vs_ledger", LOW, "account", account_id,
                    f"In-flight: account {account_id} differs from ledger by {money_str(difference)} "
                    f"while a payment is being processed / İşlemde: ödeme sürerken geçici fark",
                    expected=money_str(ledger_balance), actual=money_str(operational), details=details,
                ))
            else:
                details["in_flight"] = False
                findings.append(Finding(
                    "account_vs_ledger", HIGH, "account", account_id,
                    f"Account {account_id}: available + reserved = {money_str(operational)} but ledger balance = "
                    f"{money_str(ledger_balance)} (difference {money_str(difference)})",
                    expected=money_str(ledger_balance), actual=money_str(operational), details=details,
                ))

        for ref, led in ledger_by_ref.items():
            if ref in seen or ref.upper().startswith("SYSTEM:"):
                continue
            balance = to_decimal(led.get("balance"), "balance")
            if balance == 0:
                continue
            mismatches += 1
            severity = LOW if ref in inflight else HIGH
            if severity == LOW:
                in_flight_count += 1
            findings.append(Finding(
                "account_vs_ledger", severity, "ledger_account", ref,
                f"Ledger account {ref} holds {money_str(balance)} but the account service has no such account",
                expected="0.00", actual=money_str(balance),
                details={"kind": "missing_operational_account", "in_flight": severity == LOW,
                         "currency": led.get("currency")},
            ))

        details = {
            "accounts_checked": len(account_items),
            "ledger_accounts": len(ledger_items),
            "mismatches": mismatches,
            "in_flight": in_flight_count,
            "grace_seconds": int(self.grace.total_seconds()),
        }
        if inflight_error:
            # Without the pending list in-flight payments cannot be ruled out → not provable → ERROR.
            # Bekleyen liste olmadan işlemdeki ödemeler dışlanamaz → kanıtlanamaz → ERROR.
            return CheckResult.error(ApiError(ErrorCode.SERVICE_UNAVAILABLE, inflight_error), details, findings)
        return CheckResult.from_findings(findings, details)

    # ----------------------------------------------------------------------------------------------
    # event_sourced_balances (ADR-0010)
    # ----------------------------------------------------------------------------------------------
    def check_event_sourced_balances(self) -> CheckResult:
        """The event-sourced account model (latest snapshot + later events) must equal the account service.

        Olay kaynaklı hesap modeli (son anlık görüntü + sonraki olaylar) hesap servisine eşit olmalı. A difference
        on an account with an in-flight payment is LOW (its events are still on the way); otherwise HIGH: an event
        was lost or folded wrongly. / İşlemdeki ödemesi olan hesapta fark LOW; aksi hâlde HIGH (olay kayboldu).
        """
        folded = event_sourcing.current_balances()
        if not folded:
            # Not populated yet (the worker backfills it from the event log on its first start).
            # Henüz doldurulmadı (worker ilk açılışta olay günlüğünden doldurur).
            return CheckResult(PASS, {"streams": 0, "note": "account streams not populated yet"})
        now = self.clock()
        account_items = self._all(self.clients.account, "/internal/v1/balances")
        inflight, inflight_error = self._inflight_accounts(now)
        findings: list[Finding] = []
        mismatches = in_flight_count = 0
        for acc in account_items:
            account_id = str(acc.get("account_id"))
            available = to_decimal(acc.get("available_balance"), "available_balance")
            reserved = to_decimal(acc.get("reserved_balance"), "reserved_balance")
            model = folded.get(account_id)
            model_available = model["available"] if model else Decimal("0")
            model_reserved = model["reserved"] if model else Decimal("0")
            if model_available == available and model_reserved == reserved:
                continue
            mismatches += 1
            in_flight = account_id in inflight
            in_flight_count += in_flight
            details = {
                "available_balance": money_str(available), "reserved_balance": money_str(reserved),
                "model_available": money_str(model_available), "model_reserved": money_str(model_reserved),
                "stream_version": model["version"] if model else 0,
                "snapshot_seq": model["snapshot_seq"] if model else 0,
                "stream_missing": model is None, "in_flight": in_flight, "currency": acc.get("currency"),
            }
            findings.append(Finding(
                "event_sourced_balances", LOW if in_flight else HIGH, "account", account_id,
                (f"In-flight: event-sourced model of {account_id} lags the account service / İşlemde: model geride"
                 if in_flight else
                 f"Account {account_id}: event-sourced model {money_str(model_available)} available + "
                 f"{money_str(model_reserved)} reserved ≠ account service {money_str(available)} + "
                 f"{money_str(reserved)}"),
                expected=f"{money_str(available)} / {money_str(reserved)}",
                actual=f"{money_str(model_available)} / {money_str(model_reserved)}", details=details,
            ))
        details = {"accounts_checked": len(account_items), "streams": len(folded), "mismatches": mismatches,
                   "in_flight": in_flight_count, **event_sourcing.stream_stats()}
        if inflight_error:
            return CheckResult.error(ApiError(ErrorCode.SERVICE_UNAVAILABLE, inflight_error), details, findings)
        return CheckResult.from_findings(findings, details)

    # ----------------------------------------------------------------------------------------------
    # pending_payments
    # ----------------------------------------------------------------------------------------------
    def check_pending_payments(self) -> CheckResult:
        """Payments stuck in a non-terminal status longer than the threshold. / Eşikten uzun bekleyen ödemeler."""
        now = self.clock()
        items = self._all(self.clients.payment, "/internal/v1/payments/pending",
                          {"older_than_seconds": self.pending_threshold})
        ids = [i for i in (_uuid_str(p.get("payment_id") or p.get("id")) for p in items) if i]
        in_review = {str(x) for x in SagaFact.objects.filter(
            payment_id__in=ids, status=SagaStatus.AWAITING_REVIEW).values_list("payment_id", flat=True)}
        findings: list[Finding] = []
        scheduled = 0
        for p in items:
            pid = _uuid_str(p.get("payment_id") or p.get("id")) or str(p.get("payment_id") or p.get("id"))
            scheduled_for = _parse_dt(p.get("scheduled_for"))
            if scheduled_for and scheduled_for > now:
                scheduled += 1  # future-dated transfer: legitimately pending / ileri tarihli transfer
                continue
            created = _parse_dt(p.get("created_at"))
            age = int((now - created).total_seconds()) if created else None
            status = p.get("status")
            details = {"status": status, "age_seconds": age, "payment_type": p.get("payment_type")}
            if pid in in_review:
                findings.append(Finding("pending_payments", LOW, "payment", pid,
                                        f"Payment {pid} is waiting for manual fraud review / Manuel inceleme bekliyor",
                                        expected="terminal status", actual=str(status), details=details))
            else:
                findings.append(Finding(
                    "pending_payments", MEDIUM, "payment", pid,
                    f"Payment {pid} has been {status} for more than {self.pending_threshold}s",
                    expected="terminal status", actual=str(status), details=details,
                ))
        details = {"threshold_seconds": self.pending_threshold, "pending": len(items), "scheduled": scheduled,
                   "awaiting_review": len(in_review)}
        return CheckResult.from_findings(findings, details)

    # ----------------------------------------------------------------------------------------------
    # stuck_sagas
    # ----------------------------------------------------------------------------------------------
    def check_stuck_sagas(self) -> CheckResult:
        """Sagas that exhausted their retries (``STUCK``). / Yeniden deneme hakkı biten sagalar."""
        items = self._all(self.clients.orchestrator, "/internal/v1/sagas/stuck")
        findings = []
        for s in items:
            saga_id = str(s.get("id") or s.get("saga_id"))
            findings.append(Finding(
                "stuck_sagas", HIGH, "saga", saga_id,
                f"Saga {saga_id} (payment {s.get('payment_id')}) is STUCK at step {s.get('current_step')} "
                f"after {s.get('attempts')} attempts",
                expected="RUNNING|COMPLETED|FAILED", actual=str(s.get("status") or "STUCK"),
                details={"payment_id": s.get("payment_id"), "saga_type": s.get("saga_type"),
                         "current_step": s.get("current_step"), "attempts": s.get("attempts"),
                         "failure_reason": s.get("failure_reason")},
            ))
        return CheckResult.from_findings(findings, {"stuck": len(items)})

    # ----------------------------------------------------------------------------------------------
    # outbox_backlog
    # ----------------------------------------------------------------------------------------------
    def _evaluate_outbox(self, stats: dict[str, Any], service: str) -> list[Finding]:
        findings = []
        failed = int(stats.get("failed") or 0)
        pending = int(stats.get("pending") or 0)
        age = float(stats.get("oldest_pending_age_seconds") or 0)
        if failed > 0:
            findings.append(Finding("outbox_backlog", HIGH, "outbox", service,
                                    f"{service}: {failed} outbox message(s) permanently FAILED (never published)",
                                    expected="0", actual=str(failed), details=dict(stats)))
        if pending > 0 and age > self.outbox_max_age:
            findings.append(Finding("outbox_backlog", MEDIUM, "outbox", service,
                                    f"{service}: {pending} pending outbox message(s), oldest {age:.0f}s "
                                    f"(> {self.outbox_max_age}s)",
                                    expected=f"<= {self.outbox_max_age}s", actual=f"{age:.0f}s", details=dict(stats)))
        return findings

    def check_outbox_backlog(self) -> CheckResult:
        """Unpublished / failed outbox rows in every service. / Tüm servislerde yayımlanmamış outbox satırları."""
        findings: list[Finding] = []
        services: list[dict[str, Any]] = []
        unreachable: dict[str, str] = {}
        for service, client in self.clients.outbox.items():
            try:
                stats = client.get("/internal/v1/outbox/stats")
            except Exception as exc:  # noqa: BLE001
                unreachable[service] = _error_text(exc)
                continue
            stats = {**stats, "service": stats.get("service") or service}
            services.append(stats)
            findings += self._evaluate_outbox(stats, service)
        local = self.local_outbox_stats()
        services.append(local)
        findings += self._evaluate_outbox(local, local.get("service", settings.SERVICE_NAME))
        details = {"services": services, "unreachable": unreachable, "max_age_seconds": self.outbox_max_age}
        if unreachable:
            return CheckResult.error(ApiError(ErrorCode.SERVICE_UNAVAILABLE,
                                              f"unreachable: {', '.join(sorted(unreachable))}"), details, findings)
        return CheckResult.from_findings(findings, details)

    # ----------------------------------------------------------------------------------------------
    # expired_reservations
    # ----------------------------------------------------------------------------------------------
    def check_expired_reservations(self) -> CheckResult:
        """Reservations still holding funds after expiry. / Süresi dolduğu halde fon tutan rezervasyonlar."""
        items = self._all(self.clients.account, "/internal/v1/reservations/expired")
        findings = []
        for r in items:
            op = str(r.get("operation_id"))
            amount = to_decimal(r.get("amount"), "amount") if r.get("amount") is not None else None
            findings.append(Finding(
                "expired_reservations", MEDIUM, "reservation", op,
                f"Reservation {op} (payment {r.get('payment_id')}) expired at {r.get('expires_at')} but still holds "
                f"{money_str(amount) if amount is not None else '?'} {r.get('currency') or ''}".rstrip(),
                expected="RELEASED|CAPTURED", actual="RESERVED",
                details={"payment_id": r.get("payment_id"), "account_id": r.get("account_id"),
                         "amount": money_str(amount) if amount is not None else None,
                         "currency": r.get("currency"), "expires_at": r.get("expires_at")},
            ))
        return CheckResult.from_findings(findings, {"expired": len(items)})

    # ----------------------------------------------------------------------------------------------
    # completed_without_ledger (INV-11)
    # ----------------------------------------------------------------------------------------------
    def check_completed_without_ledger(self) -> CheckResult:
        """Every COMPLETED payment must reference a posted ledger entry (INV-11).

        Her tamamlanmış ödeme deftere işlenmiş bir kayda bağlı olmalıdır (INV-11).
        """
        since = self.clock() - self.completed_lookback
        items = self._all(self.clients.payment, "/internal/v1/payments/completed",
                          {"since": since.isoformat().replace("+00:00", "Z")})
        findings: list[Finding] = []
        with_ref: list[tuple[str, dict[str, Any]]] = []
        for p in items:
            pid = str(p.get("payment_id") or p.get("id"))
            ref = p.get("ledger_reference")
            if not ref:
                findings.append(Finding(
                    "completed_without_ledger", CRITICAL, "payment", pid,
                    f"Payment {pid} is COMPLETED without a ledger reference (INV-11)",
                    expected="ledger_reference", actual="null",
                    details={"amount": p.get("amount"), "currency": p.get("currency"),
                             "completed_at": p.get("completed_at")},
                ))
            else:
                with_ref.append((str(ref), p))
        missing: set[str] = set()
        for chunk in _chunks(with_ref, REFERENCE_CHECK_CHUNK):
            resp = self.clients.ledger.request("POST", "/internal/v1/references/check",
                                               json={"references": [ref for ref, _ in chunk]})
            missing.update(str(m) for m in (resp or {}).get("missing", []))
        for ref, p in with_ref:
            if ref in missing:
                pid = str(p.get("payment_id") or p.get("id"))
                findings.append(Finding(
                    "completed_without_ledger", CRITICAL, "payment", pid,
                    f"Payment {pid} is COMPLETED but ledger entry {ref} does not exist (INV-11)",
                    expected=ref, actual="missing",
                    details={"ledger_reference": ref, "amount": p.get("amount"), "currency": p.get("currency"),
                             "completed_at": p.get("completed_at")},
                ))
        details = {"since": since.isoformat(), "completed_checked": len(items), "missing": len(findings)}
        return CheckResult.from_findings(findings, details)


# --------------------------------------------------------------------------------------------------
# Discrepancy review workflow / Uyumsuzluk inceleme akışı
# --------------------------------------------------------------------------------------------------
ALLOWED_REVIEW_TRANSITIONS: dict[str, frozenset[str]] = {
    Discrepancy.Status.OPEN: frozenset({Discrepancy.Status.ACKNOWLEDGED, Discrepancy.Status.RESOLVED}),
    Discrepancy.Status.ACKNOWLEDGED: frozenset({Discrepancy.Status.RESOLVED}),
    Discrepancy.Status.RESOLVED: frozenset(),
}


def review_discrepancy(discrepancy_id: uuid.UUID, *, status: str, notes: str,
                       principal: Principal) -> Discrepancy:
    """OPEN → ACKNOWLEDGED → RESOLVED (or OPEN → RESOLVED) with notes + reviewer; audited.

    İnceleme: notlar ve inceleyen kimliğiyle; denetim olayı yazılır. Finansal veri değiştirilmez.
    """
    with transaction.atomic():
        d = Discrepancy.objects.select_for_update().filter(pk=discrepancy_id).first()
        if d is None:
            raise ApiError(ErrorCode.NOT_FOUND, "Discrepancy not found")
        previous = d.status
        if status not in ALLOWED_REVIEW_TRANSITIONS.get(previous, frozenset()):
            raise ApiError(ErrorCode.INVALID_STATE_TRANSITION,
                           f"Cannot move discrepancy from {previous} to {status}",
                           details={"from": previous, "to": status})
        d.status = status
        d.notes = notes
        d.reviewer_id = principal.user_id
        d.reviewed_at = timezone.now()
        d.save(update_fields=["status", "notes", "reviewer_id", "reviewed_at"])
        add_to_outbox(audit_event(
            service=settings.SERVICE_NAME,
            action="reconciliation.discrepancy.review",
            resource_type="reconciliation_discrepancy",
            resource_id=d.id,
            principal=principal,
            details={"from_status": previous, "to_status": status, "check": d.check_name, "severity": d.severity,
                     "report_id": str(d.report_id), "notes": notes[:500]},
        ))
    return d
