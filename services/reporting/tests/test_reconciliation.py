"""Reconciliation with injectable fake clients (no HTTP). / Sahte istemcilerle mutabakat testleri."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role
from finflow_common.outbox.django_app.models import OutboxMessage

from projections.models import AccountDirectory, PaymentFact
from reconciliation.clients import ServiceClients, fetch_all_items
from reconciliation.models import Discrepancy, ReconciliationReport
from reconciliation.services import (
    CHECK_NAMES,
    ContractError,
    ReconciliationService,
    money_str,
    to_decimal,
)
from tests.conftest import FakeClient
from tests.factories import deliver, saga_state

pytestmark = pytest.mark.django_db

SERVICES = ("identity-service", "account-service", "payment-service", "orchestrator-service", "ledger-service",
            "fraud-service", "notification-service")


def outbox_ok(service: str) -> dict[str, Any]:
    return {"service": service, "pending": 0, "failed": 0, "published": 25, "oldest_pending_age_seconds": 0.0}


@dataclass
class FakeSystem:
    """A consistent simulated bank; tests tweak attributes to inject faults. / Tutarlı simüle banka."""

    alice: uuid.UUID = field(default_factory=uuid.uuid4)
    acc_a: str = field(default_factory=lambda: str(uuid.uuid4()))
    acc_b: str = field(default_factory=lambda: str(uuid.uuid4()))
    paid: str = field(default_factory=lambda: str(uuid.uuid4()))
    accounts: list[dict[str, Any]] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    trial: dict[str, Any] = field(default_factory=dict)
    pending_all: list[dict[str, Any]] = field(default_factory=list)
    pending_old: list[dict[str, Any]] = field(default_factory=list)
    completed: list[dict[str, Any]] = field(default_factory=list)
    missing_refs: set[str] = field(default_factory=set)
    stuck: list[dict[str, Any]] = field(default_factory=list)
    expired: list[dict[str, Any]] = field(default_factory=list)
    outbox: dict[str, dict[str, Any]] = field(default_factory=dict)
    down: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.accounts = [
            {"account_id": self.acc_a, "customer_id": str(self.alice), "currency": "USD",
             "available_balance": "900.00", "reserved_balance": "100.00", "status": "ACTIVE"},
            {"account_id": self.acc_b, "customer_id": str(uuid.uuid4()), "currency": "USD",
             "available_balance": "500.00", "reserved_balance": "0.00", "status": "ACTIVE"},
        ]
        self.ledger = [
            {"account_ref": self.acc_a, "customer_id": str(self.alice), "currency": "USD", "balance": "1000.00",
             "computed_balance": "1000.00"},
            {"account_ref": self.acc_b, "customer_id": None, "currency": "USD", "balance": "500.00",
             "computed_balance": "500.00"},
            {"account_ref": "SYSTEM:CASH:USD", "customer_id": None, "currency": "USD", "balance": "1500.00",
             "computed_balance": "1500.00"},
        ]
        self.trial = {"currencies": [{"currency": "USD", "total_debits": "1700.00", "total_credits": "1700.00",
                                      "difference": "0.00", "balanced": True}],
                      "all_balanced": True, "entry_count": 4, "generated_at": timezone.now().isoformat()}
        self.completed = [{"payment_id": self.paid, "ledger_reference": f"PAY-{self.paid}", "amount": "200.00",
                           "currency": "USD", "completed_at": timezone.now().isoformat()}]
        self.outbox = {s: outbox_ok(s) for s in SERVICES}

    def _outbox(self, service: str):
        return lambda _p: self.outbox[service]

    def _pending(self, params: dict[str, Any]) -> dict[str, Any]:
        items = self.pending_all if int(params.get("older_than_seconds", 0)) == 0 else self.pending_old
        return {"items": items, "page": 1, "page_size": 100, "total": len(items), "total_pages": 1}

    def _refs(self, body: dict[str, Any]) -> dict[str, Any]:
        return {"missing": [r for r in body["references"] if r in self.missing_refs]}

    def clients(self) -> ServiceClients:
        stats = "/internal/v1/outbox/stats"
        account = FakeClient({
            "/internal/v1/balances": lambda _p: {"items": self.accounts, "page": 1, "total_pages": 1},
            "/internal/v1/reservations/expired": lambda _p: {"items": self.expired},
            stats: self._outbox("account-service"),
        }, down="account" in self.down)
        ledger = FakeClient({
            "/internal/v1/trial-balance": lambda _p: self.trial,
            "/internal/v1/balances": lambda _p: {"items": self.ledger},
            "/internal/v1/references/check": self._refs,
            stats: self._outbox("ledger-service"),
        }, down="ledger" in self.down)
        payment = FakeClient({
            "/internal/v1/payments/pending": self._pending,
            "/internal/v1/payments/completed": lambda _p: {"items": self.completed},
            stats: self._outbox("payment-service"),
        }, down="payment" in self.down)
        orchestrator = FakeClient({
            "/internal/v1/sagas/stuck": lambda _p: {"items": self.stuck},
            stats: self._outbox("orchestrator-service"),
        }, down="orchestrator" in self.down)
        others = {s: FakeClient({stats: self._outbox(s)}, down=s.split("-")[0] in self.down)
                  for s in ("identity-service", "fraud-service", "notification-service")}
        return ServiceClients(account=account, ledger=ledger, payment=payment, orchestrator=orchestrator,
                              outbox={"account-service": account, "ledger-service": ledger,
                                      "payment-service": payment, "orchestrator-service": orchestrator, **others})

    def run(self, **kwargs: Any) -> ReconciliationReport:
        return ReconciliationService(self.clients(), **kwargs).run()


def checks(report: ReconciliationReport) -> dict[str, str]:
    return {name: c["status"] for name, c in report.checks.items()}


def discrepancies(report: ReconciliationReport, check: str | None = None) -> list[Discrepancy]:
    qs = report.discrepancies.all()
    return list(qs.filter(check_name=check) if check else qs)


# --------------------------------------------------------------------------------------------------
# Balanced system / Dengeli sistem
# --------------------------------------------------------------------------------------------------
def test_balanced_system_all_checks_pass_and_events_emitted():
    report = FakeSystem().run()
    assert checks(report) == dict.fromkeys(CHECK_NAMES, "PASS")
    assert report.status == "BALANCED" and report.discrepancy_count == 0
    assert report.finished_at is not None and report.duration_ms is not None
    assert report.checks["account_vs_ledger"]["details"]["accounts_checked"] == 2
    assert report.checks["trial_balance"]["details"]["currencies"][0]["difference"] == "0.00"
    services = {s["service"] for s in report.checks["outbox_backlog"]["details"]["services"]}
    assert services == {*SERVICES, "reporting-service"}
    events = {m.event_type: m for m in OutboxMessage.objects.all()}
    assert set(events) == {"reconciliation.completed", "audit.recorded"}
    completed = events["reconciliation.completed"]
    assert completed.topic == "reconciliation.completed" and completed.message_key == str(report.id)
    assert completed.payload["payload"]["status"] == "BALANCED"
    assert events["audit.recorded"].payload["payload"]["action"] == "reconciliation.run"


def test_never_writes_to_other_services():
    system = FakeSystem()
    clients = system.clients()
    ReconciliationService(clients).run()
    methods = {(m, p) for c in (clients.account, clients.ledger, clients.payment, clients.orchestrator)
               for (m, p, _) in c.calls}
    assert {m for m, _ in methods} <= {"GET", "POST"}
    assert {p for m, p in methods if m == "POST"} == {"/internal/v1/references/check"}  # read-only query


# --------------------------------------------------------------------------------------------------
# account_vs_ledger
# --------------------------------------------------------------------------------------------------
def test_ledger_account_mismatch_is_high():
    system = FakeSystem()
    system.accounts[1]["available_balance"] = "450.00"  # 50 missing operationally
    report = system.run()
    assert checks(report)["account_vs_ledger"] == "FAIL"
    assert report.status == "DISCREPANCIES"
    [d] = discrepancies(report, "account_vs_ledger")
    assert (d.severity, d.resource_type, d.resource_id) == ("HIGH", "account", system.acc_b)
    assert (d.expected, d.actual) == ("500.00", "450.00")
    assert d.details["difference"] == "-50.00" and d.details["in_flight"] is False
    assert d.status == "OPEN"


def test_inflight_mismatch_is_low_and_check_passes():
    system = FakeSystem()
    # Saga between POST_LEDGER and CAPTURE: ledger already debited, reservation not yet captured.
    system.ledger[0]["balance"] = system.ledger[0]["computed_balance"] = "900.00"
    system.pending_all = [{"payment_id": str(uuid.uuid4()), "status": "PROCESSING",
                           "source_account_id": system.acc_a, "destination_account_id": system.acc_b}]
    report = system.run()
    assert checks(report)["account_vs_ledger"] == "PASS"
    [d] = discrepancies(report, "account_vs_ledger")
    assert d.severity == "LOW" and d.details["in_flight"] is True and "In-flight" in d.message
    assert report.checks["account_vs_ledger"]["details"]["in_flight"] == 1
    assert report.status == "BALANCED" and report.discrepancy_count == 1


def test_recently_finished_payment_within_grace_is_low():
    system = FakeSystem()
    system.ledger[1]["balance"] = system.ledger[1]["computed_balance"] = "520.00"
    PaymentFact.objects.create(payment_id=uuid.uuid4(), status="COMPLETED", source_account_id=uuid.UUID(system.acc_a),
                               destination_account_id=uuid.UUID(system.acc_b), status_changed_at=timezone.now(),
                               created_at=timezone.now() - timedelta(minutes=10))
    report = system.run()
    assert [d.severity for d in discrepancies(report, "account_vs_ledger")] == ["LOW"]
    # outside the grace window the same difference is HIGH / tolerans dışında YÜKSEK
    report = system.run(clock=lambda: timezone.now() + timedelta(minutes=5))
    assert [d.severity for d in discrepancies(report, "account_vs_ledger")] == ["HIGH"]


def test_young_account_without_ledger_account_is_low():
    system = FakeSystem()
    new_acc = uuid.uuid4()
    AccountDirectory.objects.create(account_id=new_acc, customer_id=system.alice, currency="USD",
                                    created_at=timezone.now())
    system.accounts.append({"account_id": str(new_acc), "customer_id": str(system.alice), "currency": "USD",
                            "available_balance": "10.00", "reserved_balance": "0.00", "status": "ACTIVE"})
    report = system.run()
    [d] = discrepancies(report, "account_vs_ledger")
    assert d.severity == "LOW" and d.details["ledger_account_missing"] is True


def test_ledger_integrity_and_negative_reserved_are_critical():
    system = FakeSystem()
    system.ledger[1]["computed_balance"] = "480.00"  # stored 500 ≠ journal 480
    system.accounts[0]["reserved_balance"] = "-5.00"
    system.accounts[0]["available_balance"] = "1005.00"
    report = system.run()
    severities = sorted((d.severity, d.details["kind"]) for d in discrepancies(report, "account_vs_ledger"))
    assert severities == [("CRITICAL", "ledger_integrity"), ("CRITICAL", "negative_reserved")]


def test_ledger_only_account_and_currency_mismatch():
    system = FakeSystem()
    orphan = str(uuid.uuid4())
    system.ledger.append({"account_ref": orphan, "currency": "USD", "balance": "75.00", "computed_balance": "75.00"})
    system.ledger[0]["currency"] = "EUR"
    report = system.run()
    found = {(d.resource_id, d.severity, d.details["kind"]) for d in discrepancies(report, "account_vs_ledger")}
    assert (orphan, "HIGH", "missing_operational_account") in found
    assert (system.acc_a, "CRITICAL", "currency_mismatch") in found


def test_pending_list_unavailable_makes_account_check_error_but_keeps_findings():
    system = FakeSystem()
    system.accounts[1]["available_balance"] = "450.00"
    system.down.add("payment")
    report = system.run()
    assert checks(report)["account_vs_ledger"] == "ERROR"
    assert [d.severity for d in discrepancies(report, "account_vs_ledger")] == ["HIGH"]
    assert checks(report)["pending_payments"] == "ERROR"
    assert report.status == "ERROR"  # no check FAILed; at least one ERROR


# --------------------------------------------------------------------------------------------------
# trial balance / service down
# --------------------------------------------------------------------------------------------------
def test_unbalanced_trial_balance_is_critical():
    system = FakeSystem()
    system.trial["currencies"].append({"currency": "EUR", "total_debits": "300.00", "total_credits": "299.99",
                                       "difference": "0.01", "balanced": True})  # flag lies, totals don't
    report = system.run()
    assert checks(report)["trial_balance"] == "FAIL"
    [d] = discrepancies(report, "trial_balance")
    assert (d.severity, d.resource_id, d.expected, d.actual) == ("CRITICAL", "EUR", "300.00", "299.99")
    assert report.status == "DISCREPANCIES"


def test_all_balanced_false_flag_is_reported():
    system = FakeSystem()
    system.trial["all_balanced"] = False
    report = system.run()
    assert [d.severity for d in discrepancies(report, "trial_balance")] == ["CRITICAL"]


def test_ledger_down_results_in_error_not_pass():
    system = FakeSystem()
    system.down.add("ledger")
    report = system.run()
    status = checks(report)
    assert status["trial_balance"] == "ERROR"
    assert status["account_vs_ledger"] == "ERROR"
    assert status["completed_without_ledger"] == "ERROR"
    assert status["outbox_backlog"] == "ERROR"
    assert "SERVICE_UNAVAILABLE" in report.checks["trial_balance"]["details"]["error"]
    assert report.checks["outbox_backlog"]["details"]["unreachable"].keys() == {"ledger-service"}
    assert report.status == "ERROR"
    audit = OutboxMessage.objects.get(event_type="audit.recorded")
    assert audit.payload["payload"]["outcome"] == "FAILURE"


def test_float_amount_is_contract_error():
    system = FakeSystem()
    system.trial["currencies"][0]["total_debits"] = 1700.0
    report = system.run()
    assert checks(report)["trial_balance"] == "ERROR"
    assert "ContractError" in report.checks["trial_balance"]["details"]["error"]


# --------------------------------------------------------------------------------------------------
# pending / stuck / outbox / reservations / INV-11
# --------------------------------------------------------------------------------------------------
def test_pending_payments_medium_review_low_scheduled_skipped():
    system = FakeSystem()
    in_review, stale, scheduled = (str(uuid.uuid4()) for _ in range(3))
    deliver(saga_state(uuid.uuid4(), uuid.UUID(in_review), "AWAITING_REVIEW", step="AWAITING_REVIEW"))
    old = (timezone.now() - timedelta(minutes=30)).isoformat()
    system.pending_old = [
        {"id": stale, "status": "FUNDS_RESERVED", "created_at": old, "payment_type": "TRANSFER"},
        {"payment_id": in_review, "status": "FRAUD_CHECK", "created_at": old},
        {"payment_id": scheduled, "status": "CREATED", "created_at": old,
         "scheduled_for": (timezone.now() + timedelta(days=1)).isoformat()},
    ]
    report = system.run()
    found = {d.resource_id: d.severity for d in discrepancies(report, "pending_payments")}
    assert found == {stale: "MEDIUM", in_review: "LOW"}
    assert checks(report)["pending_payments"] == "FAIL"
    details = report.checks["pending_payments"]["details"]
    assert details["scheduled"] == 1 and details["awaiting_review"] == 1
    stale_d = next(d for d in discrepancies(report, "pending_payments") if d.resource_id == stale)
    assert 1700 <= stale_d.details["age_seconds"] <= 1900


def test_stuck_sagas_high():
    system = FakeSystem()
    saga = str(uuid.uuid4())
    system.stuck = [{"id": saga, "payment_id": str(uuid.uuid4()), "status": "STUCK", "current_step": "POST_LEDGER",
                     "attempts": 8, "saga_type": "TRANSFER"}]
    report = system.run()
    [d] = discrepancies(report, "stuck_sagas")
    assert (d.severity, d.resource_type, d.resource_id) == ("HIGH", "saga", saga)
    assert "POST_LEDGER" in d.message


def test_outbox_failed_high_backlog_medium_and_unreachable_error():
    system = FakeSystem()
    system.outbox["fraud-service"] = {**outbox_ok("fraud-service"), "failed": 2}
    system.outbox["payment-service"] = {**outbox_ok("payment-service"), "pending": 40,
                                        "oldest_pending_age_seconds": 600.0}
    report = system.run()
    found = {(d.resource_id, d.severity) for d in discrepancies(report, "outbox_backlog")}
    assert found == {("fraud-service", "HIGH"), ("payment-service", "MEDIUM")}
    assert checks(report)["outbox_backlog"] == "FAIL"
    system.down.add("notification")
    report = system.run()
    assert checks(report)["outbox_backlog"] == "ERROR"
    assert len(discrepancies(report, "outbox_backlog")) == 2  # findings kept even with ERROR


def test_local_outbox_backlog_is_checked():
    system = FakeSystem()
    stats = {"service": "reporting-service", "pending": 3, "failed": 0, "published": 0,
             "oldest_pending_age_seconds": 3600.0}
    report = ReconciliationService(system.clients(), local_outbox_stats=lambda: stats).run()
    [d] = discrepancies(report, "outbox_backlog")
    assert (d.resource_id, d.severity) == ("reporting-service", "MEDIUM")


def test_expired_reservations_medium():
    system = FakeSystem()
    system.expired = [{"operation_id": "op-1", "payment_id": str(uuid.uuid4()), "account_id": system.acc_a,
                       "amount": "100.00", "currency": "USD", "expires_at": "2026-12-05T10:00:00Z"}]
    report = system.run()
    [d] = discrepancies(report, "expired_reservations")
    assert (d.severity, d.resource_id, d.expected, d.actual) == ("MEDIUM", "op-1", "RELEASED|CAPTURED", "RESERVED")
    assert d.details["amount"] == "100.00"


def test_completed_without_ledger_is_critical():
    system = FakeSystem()
    no_ref = str(uuid.uuid4())
    system.completed.append({"payment_id": no_ref, "ledger_reference": None, "amount": "5.00", "currency": "USD"})
    system.missing_refs = {f"PAY-{system.paid}"}
    report = system.run()
    found = {(d.resource_id, d.severity, d.actual) for d in discrepancies(report, "completed_without_ledger")}
    assert found == {(system.paid, "CRITICAL", "missing"), (no_ref, "CRITICAL", "null")}
    assert report.checks["completed_without_ledger"]["details"]["completed_checked"] == 2


def test_references_checked_in_chunks():
    system = FakeSystem()
    system.completed = [{"payment_id": str(uuid.uuid4()), "ledger_reference": f"PAY-{i}"} for i in range(450)]
    clients = system.clients()
    ReconciliationService(clients).run()
    posts = [c for c in clients.ledger.calls if c[0] == "POST"]
    assert [len(c[2]["references"]) for c in posts] == [200, 200, 50]


def test_stale_running_reports_marked_error():
    stale = ReconciliationReport.objects.create(status="RUNNING", started_at=timezone.now() - timedelta(hours=1))
    FakeSystem().run()
    stale.refresh_from_db()
    assert stale.status == "ERROR" and stale.finished_at is not None


# --------------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------------
def test_fetch_all_items_follows_pages():
    pages = {1: ["a", "b"], 2: ["c", "d"], 3: ["e"]}
    client = FakeClient({"/x": lambda p: {"items": pages[p["page"]], "page": p["page"], "total_pages": 3}})
    assert fetch_all_items(client, "/x", page_size=2) == ["a", "b", "c", "d", "e"]
    assert fetch_all_items(FakeClient({"/y": lambda p: [1, 2]}), "/y") == [1, 2]


def test_to_decimal_and_money_str():
    assert str(to_decimal("10.50")) == "10.50" and to_decimal(3) == 3
    for bad in (1.5, True, "abc", None, "NaN"):
        with pytest.raises(ContractError):
            to_decimal(bad)
    assert money_str(to_decimal("5")) == "5.00" and money_str(to_decimal("1.2345")) == "1.2345"


def test_celery_task_uses_default_clients(monkeypatch):
    from reconciliation import tasks

    system = FakeSystem()
    monkeypatch.setattr(tasks, "default_clients", system.clients)
    report_id = tasks.run_reconciliation.delay().get()
    report = ReconciliationReport.objects.get(pk=report_id)
    assert report.trigger == "SCHEDULED" and report.status == "BALANCED"


def test_default_clients_cover_every_service(settings):
    from reconciliation.clients import default_clients

    default_clients.cache_clear()
    clients = default_clients()
    assert set(clients.outbox) == set(SERVICES)
    assert clients.account.base_url == settings.ACCOUNT_SERVICE_URL.rstrip("/")
    default_clients.cache_clear()


# --------------------------------------------------------------------------------------------------
# API: run + review workflow / API: çalıştırma ve inceleme akışı
# --------------------------------------------------------------------------------------------------
@pytest.fixture
def faulty_system(monkeypatch) -> FakeSystem:
    system = FakeSystem()
    system.accounts[1]["available_balance"] = "450.00"
    monkeypatch.setattr("reconciliation.api.views.get_reconciliation_clients", system.clients)
    return system


def test_run_endpoint_admin_only(client_for, faulty_system):
    for role in (Role.OPERATOR, Role.AUDITOR, Role.CUSTOMER, Role.FRAUD_ANALYST):
        assert client_for(role).post("/api/v1/reconciliation/run").status_code == 403
    admin = client_for(Role.ADMIN)
    resp = admin.post("/api/v1/reconciliation/run")
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["status"] == "DISCREPANCIES" and body["trigger"] == "MANUAL"
    assert body["triggered_by"] == str(admin.user_id)
    assert set(body["checks"]) == set(CHECK_NAMES)
    [d] = body["discrepancies"]
    assert d["check"] == "account_vs_ledger" and d["severity"] == "HIGH" and d["report_id"] == body["id"]


def test_reports_and_discrepancies_read_access(client_for, faulty_system):
    report_id = client_for(Role.ADMIN).post("/api/v1/reconciliation/run").json()["id"]
    for role in (Role.OPERATOR, Role.AUDITOR, Role.ADMIN):
        c = client_for(role)
        listing = c.get("/api/v1/reconciliation/reports").json()
        assert listing["total"] == 1 and listing["items"][0]["discrepancy_count"] == 1
        assert "discrepancies" not in listing["items"][0]
        detail = c.get(f"/api/v1/reconciliation/reports/{report_id}").json()
        assert len(detail["discrepancies"]) == 1
        assert c.get("/api/v1/reconciliation/discrepancies?status=OPEN").json()["total"] == 1
    for role in (Role.CUSTOMER, Role.FRAUD_ANALYST):
        assert client_for(role).get("/api/v1/reconciliation/reports").status_code == 403
        assert client_for(role).get("/api/v1/reconciliation/discrepancies").status_code == 403
    c = client_for(Role.AUDITOR)
    assert c.get("/api/v1/reconciliation/discrepancies?severity=LOW").json()["total"] == 0
    assert c.get("/api/v1/reconciliation/discrepancies?check=account_vs_ledger&search=450").json()["total"] == 1
    assert c.get("/api/v1/reconciliation/reports?status=BALANCED").json()["total"] == 0
    assert c.get("/api/v1/reconciliation/reports?status=NOPE").status_code == 400
    assert c.get(f"/api/v1/reconciliation/reports/{uuid.uuid4()}").status_code == 404


def test_review_workflow(client_for, faulty_system):
    admin = client_for(Role.ADMIN)
    admin.post("/api/v1/reconciliation/run")
    d = Discrepancy.objects.get()
    url = f"/api/v1/reconciliation/discrepancies/{d.id}/review"
    assert client_for(Role.OPERATOR).post(url, {"status": "ACKNOWLEDGED", "notes": "x"}, format="json") \
        .status_code == 403
    assert admin.post(url, {"status": "ACKNOWLEDGED", "notes": ""}, format="json").status_code == 400
    assert admin.post(url, {"status": "OPEN", "notes": "x"}, format="json").status_code == 400
    resp = admin.post(url, {"status": "ACKNOWLEDGED", "notes": "Investigating capture delay"}, format="json")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ACKNOWLEDGED" and body["reviewer_id"] == str(admin.user_id)
    assert body["notes"] == "Investigating capture delay" and body["reviewed_at"]
    resp = admin.post(url, {"status": "RESOLVED", "notes": "Account service replayed capture"}, format="json")
    assert resp.json()["status"] == "RESOLVED"
    again = admin.post(url, {"status": "ACKNOWLEDGED", "notes": "reopen?"}, format="json")
    assert again.status_code == 409 and again.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    audits = [m.payload["payload"] for m in OutboxMessage.objects.filter(event_type="audit.recorded")
              if m.payload["payload"]["action"] == "reconciliation.discrepancy.review"]
    assert [(a["details"]["from_status"], a["details"]["to_status"]) for a in audits] == [
        ("OPEN", "ACKNOWLEDGED"), ("ACKNOWLEDGED", "RESOLVED")]
    assert all(a["actor_id"] == str(admin.user_id) and a["actor_role"] == "ADMIN" for a in audits)
    detail = client_for(Role.AUDITOR).get(f"/api/v1/reconciliation/discrepancies/{d.id}")
    assert detail.json()["status"] == "RESOLVED"
    missing = admin.post(f"/api/v1/reconciliation/discrepancies/{uuid.uuid4()}/review",
                         {"status": "RESOLVED", "notes": "x"}, format="json")
    assert missing.status_code == 404


def test_open_can_be_resolved_directly(client_for, faulty_system):
    admin = client_for(Role.ADMIN)
    admin.post("/api/v1/reconciliation/run")
    d = Discrepancy.objects.get()
    resp = admin.post(f"/api/v1/reconciliation/discrepancies/{d.id}/review",
                      {"status": "RESOLVED", "notes": "false positive"}, format="json")
    assert resp.status_code == 200 and resp.json()["status"] == "RESOLVED"


def test_internal_errors_are_reported_per_check(monkeypatch):
    system = FakeSystem()
    clients = system.clients()
    clients.orchestrator.routes["/internal/v1/sagas/stuck"] = ApiError(ErrorCode.CIRCUIT_OPEN, "circuit open")
    report = ReconciliationService(clients).run()
    assert checks(report)["stuck_sagas"] == "ERROR"
    assert "CIRCUIT_OPEN" in report.checks["stuck_sagas"]["details"]["error"]


def test_fetch_all_items_uses_total_when_total_pages_is_missing():
    """The ledger balances list reports only ``total``; every page must still be read (regression: >100 accounts
    were reported as mismatches). / Yalnızca ``total`` dönen listede tüm sayfalar okunmalı."""
    rows = [f"acc{i}" for i in range(250)]

    def page(p):
        start = (p["page"] - 1) * p["page_size"]
        return {"items": rows[start:start + p["page_size"]], "total": len(rows), "mismatched": 0}

    assert fetch_all_items(FakeClient({"/balances": page}), "/balances", page_size=100) == rows


def test_trial_balance_flags_unmirrored_intershard_clearing():
    """ADR-0015: a part posted in one shard only shows up as clearing that does not mirror (CRITICAL).
    Yalnızca bir parçada yazılmış kayıt, aynalanmayan takas olarak görünür."""
    system = FakeSystem()
    system.trial = {**system.trial,
                    "shards": [{"shard": 0, "balanced": True, "entry_count": 3},
                               {"shard": 1, "balanced": True, "entry_count": 1}],
                    "intershard": [{"shard": 0, "peer": 1, "currency": "USD", "balance": "40.00",
                                    "peer_balance": "0.00", "mirrored": False}]}
    report = system.run()
    assert checks(report)["trial_balance"] == "FAIL"
    [finding] = discrepancies(report, "trial_balance")
    assert (finding.severity, finding.resource_type, finding.resource_id) == ("CRITICAL", "intershard_clearing",
                                                                             "0-1:USD")
