"""Read models built from Kafka events (eventual consistency, ARCHITECTURE §8).

Kafka olaylarından oluşturulan okuma modelleri (nihai tutarlılık, ARCHITECTURE §8).
Money columns are ``NUMERIC(20,4)`` – never float. / Para sütunları ``NUMERIC(20,4)`` – asla float değil.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models

MONEY = {"max_digits": 20, "decimal_places": 4}


class AccountDirectory(models.Model):
    """account_id → customer, currency, type, status (account.created / account.status_changed)."""

    account_id = models.UUIDField(primary_key=True)
    customer_id = models.UUIDField(null=True, blank=True, db_index=True)
    account_number_last4 = models.CharField(max_length=4, null=True, blank=True)
    currency = models.CharField(max_length=3, null=True, blank=True)
    account_type = models.CharField(max_length=16, null=True, blank=True)
    status = models.CharField(max_length=16, null=True, blank=True)
    created_at = models.DateTimeField(null=True, blank=True)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "account_directory"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.account_id} ({self.status})"


class PaymentFact(models.Model):
    """Latest known state of a payment (payment.requested + payment.status_changed)."""

    payment_id = models.UUIDField(primary_key=True)
    payment_type = models.CharField(max_length=20, null=True, blank=True)
    status = models.CharField(max_length=20, default="CREATED", db_index=True)
    amount = models.DecimalField(**MONEY, null=True, blank=True)
    currency = models.CharField(max_length=3, null=True, blank=True, db_index=True)
    # Cross-currency transfers: what the beneficiary received. / Dövizli transfer: alıcıya geçen tutar.
    destination_amount = models.DecimalField(**MONEY, null=True, blank=True)
    destination_currency = models.CharField(max_length=3, null=True, blank=True)
    initiator_id = models.UUIDField(null=True, blank=True, db_index=True)
    source_account_id = models.UUIDField(null=True, blank=True, db_index=True)
    destination_account_id = models.UUIDField(null=True, blank=True, db_index=True)
    source_customer_id = models.UUIDField(null=True, blank=True, db_index=True)
    destination_customer_id = models.UUIDField(null=True, blank=True, db_index=True)
    description = models.TextField(null=True, blank=True)
    original_payment_id = models.UUIDField(null=True, blank=True)
    ledger_reference = models.CharField(max_length=120, null=True, blank=True)
    failure_code = models.CharField(max_length=100, null=True, blank=True)
    failure_reason = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(null=True, blank=True, db_index=True)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    processing_latency_ms = models.BigIntegerField(null=True, blank=True)
    requested_seen = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payment_facts"
        indexes = [models.Index(fields=["status", "created_at"], name="ix_payment_facts_status_time")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.payment_id} {self.status}"


class LedgerLineFact(models.Model):
    """One row per posted journal line (ledger.posted)."""

    id = models.BigAutoField(primary_key=True)
    entry_id = models.UUIDField()
    line_no = models.IntegerField()
    reference = models.CharField(max_length=120, db_index=True)
    entry_type = models.CharField(max_length=20)
    payment_id = models.UUIDField(null=True, blank=True, db_index=True)
    currency = models.CharField(max_length=3)
    account_ref = models.CharField(max_length=120)
    ledger_account_id = models.UUIDField()
    customer_id = models.UUIDField(null=True, blank=True, db_index=True)
    direction = models.CharField(max_length=6)
    amount = models.DecimalField(**MONEY)
    balance_after = models.DecimalField(**MONEY, null=True, blank=True)
    reverses_reference = models.CharField(max_length=120, null=True, blank=True)
    posted_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "ledger_line_facts"
        constraints = [models.UniqueConstraint(fields=["entry_id", "line_no"], name="uq_ledger_line_entry_line")]
        indexes = [models.Index(fields=["account_ref", "posted_at"], name="ix_ledger_line_account_time")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.reference}#{self.line_no}"


class FraudFact(models.Model):
    """Fraud assessment + review per payment (fraud.checked / fraud.reviewed)."""

    payment_id = models.UUIDField(primary_key=True)
    assessment_id = models.UUIDField(null=True, blank=True)
    alert_id = models.UUIDField(null=True, blank=True, db_index=True)
    saga_id = models.UUIDField(null=True, blank=True)
    risk_score = models.IntegerField(null=True, blank=True)
    risk_level = models.CharField(max_length=10, null=True, blank=True, db_index=True)
    decision = models.CharField(max_length=10, null=True, blank=True)
    # model score, not money / para değil, model skoru
    anomaly_score = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    model_version = models.CharField(max_length=64, null=True, blank=True)
    rule_hits = models.JSONField(default=list)
    checked_at = models.DateTimeField(null=True, blank=True, db_index=True)
    review_decision = models.CharField(max_length=10, null=True, blank=True)
    reviewer_id = models.UUIDField(null=True, blank=True)
    review_notes = models.TextField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fraud_facts"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.payment_id} {self.risk_level}"

    @property
    def alert_status(self) -> str | None:
        """OPEN | APPROVED | REJECTED | AUTO_APPROVED | AUTO_REJECTED (docs/api.md §6)."""
        if self.review_decision:
            return "APPROVED" if self.review_decision == "APPROVE" else "REJECTED"
        if self.decision == "REVIEW":
            return "OPEN"
        if self.decision == "REJECT":
            return "AUTO_REJECTED"
        return "AUTO_APPROVED" if self.alert_id is not None else None


class SagaFact(models.Model):
    """Latest status per saga (saga.state_changed)."""

    saga_id = models.UUIDField(primary_key=True)
    payment_id = models.UUIDField(null=True, blank=True, db_index=True)
    saga_type = models.CharField(max_length=20, null=True, blank=True)
    status = models.CharField(max_length=20, default="RUNNING", db_index=True)
    step = models.CharField(max_length=40, null=True, blank=True)
    step_status = models.CharField(max_length=20, null=True, blank=True)
    service = models.CharField(max_length=60, null=True, blank=True)
    attempts = models.IntegerField(default=0)
    details = models.JSONField(default=dict)
    started_at = models.DateTimeField(null=True, blank=True)
    last_event_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "saga_facts"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.saga_id} {self.status}"


class DailySummary(models.Model):
    """Rollup table refreshed by Celery beat. / Celery beat ile yenilenen özet tablosu."""

    date = models.DateField()
    currency = models.CharField(max_length=3)
    payment_count = models.IntegerField(default=0)
    completed_count = models.IntegerField(default=0)
    failed_count = models.IntegerField(default=0)
    volume = models.DecimalField(**MONEY, default=Decimal("0"))
    avg_latency_ms = models.DecimalField(max_digits=16, decimal_places=1, null=True, blank=True)
    refreshed_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "daily_summaries"
        ordering = ["-date", "currency"]
        constraints = [models.UniqueConstraint(fields=["date", "currency"], name="uq_daily_summary_date_currency")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.date} {self.currency}"


# --------------------------------------------------------------------------------------------------
# Event-sourced account read model (ADR-0010) / Olay kaynaklı hesap okuma modeli
# --------------------------------------------------------------------------------------------------
class AccountEvent(models.Model):
    """Append-only account stream: the account-level facts derived from integration events.

    Yalnızca eklenen hesap akışı: entegrasyon olaylarından türetilen hesap düzeyindeki olgular.
    Unlike the event log (14-day retention) this store is permanent; ``seq`` is gapless per account.
    Olay günlüğünün aksine (14 gün) bu depo kalıcıdır; ``seq`` hesap başına boşluksuzdur.
    """

    class Kind(models.TextChoices):
        OPENED = "OPENED"  # account.created
        STATUS = "STATUS"  # account.status_changed
        RESERVED = "RESERVED"  # funds.reserved: available → reserved
        RELEASED = "RELEASED"  # funds.released: reserved → available
        DEBITED = "DEBITED"  # funds.captured (source): the reservation leaves the account
        CREDITED = "CREDITED"  # funds.captured (destination) or funds.credited: available grows
        # Operator correction for history that no event source holds any more (never automatic, with a reason).
        # Hiçbir olay kaynağında kalmamış geçmiş için operatör düzeltmesi (asla otomatik, her zaman gerekçeli).
        ADJUSTED = "ADJUSTED"

    id = models.BigAutoField(primary_key=True)
    account_id = models.UUIDField()
    seq = models.PositiveIntegerField()
    kind = models.CharField(max_length=16, choices=Kind.choices)
    amount = models.DecimalField(**MONEY, default=Decimal("0"))
    reserved_amount = models.DecimalField(**MONEY, default=Decimal("0"))  # ADJUSTED only: reserved delta
    currency = models.CharField(max_length=3, null=True, blank=True)
    status = models.CharField(max_length=16, null=True, blank=True)
    reason = models.TextField(null=True, blank=True)  # ADJUSTED only
    source_event_id = models.UUIDField()
    source_event_type = models.CharField(max_length=100)
    # Business identity of the fact: ``op:<operation_id>`` for funds movements – a re-sent saga command makes the
    # account service re-emit its reply with a NEW event id but the same operation – ``opened`` for the account
    # opening, ``event:<id>`` for status changes.
    # Olgunun iş kimliği: fon hareketleri için ``op:<operation_id>`` (yeniden gönderilen komut, yanıtı YENİ bir
    # event id ile ama aynı operasyonla tekrar yayımlatır), açılış için ``opened``, durum için ``event:<id>``.
    dedupe_key = models.CharField(max_length=160)
    payment_id = models.UUIDField(null=True, blank=True)
    occurred_at = models.DateTimeField()
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "account_events"
        ordering = ["account_id", "seq"]
        constraints = [
            models.UniqueConstraint(fields=["account_id", "seq"], name="uq_account_event_seq"),
            # One business operation yields at most one fact of a kind per account (idempotent append).
            # Bir iş operasyonu hesap başına bir türden en fazla bir olgu üretir (idempotent ekleme).
            models.UniqueConstraint(fields=["account_id", "kind", "dedupe_key"], name="uq_account_event_identity"),
        ]
        indexes = [models.Index(fields=["account_id", "occurred_at"], name="ix_account_event_time")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.account_id}#{self.seq} {self.kind} {self.amount}"


class AccountStreamHead(models.Model):
    """Last ``seq`` per account; locked while appending so concurrent workers never reuse a number.

    Hesap başına son ``seq``; ekleme sırasında kilitlenir, eşzamanlı worker'lar aynı numarayı kullanamaz."""

    account_id = models.UUIDField(primary_key=True)
    last_seq = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "account_stream_heads"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.account_id}@{self.last_seq}"


class AccountSnapshot(models.Model):
    """Folded state after ``seq`` events (every N events). / ``seq`` olaydan sonraki katlanmış durum (her N olayda)."""

    id = models.BigAutoField(primary_key=True)
    account_id = models.UUIDField()
    seq = models.PositiveIntegerField()
    state = models.JSONField()
    # Latest occurred_at among the events it contains: usable for "as of t" when t >= this.
    # İçerdiği olayların en geç zamanı: t >= bu ise "t anındaki durum" için kullanılabilir.
    max_occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "account_snapshots"
        ordering = ["account_id", "-seq"]
        constraints = [models.UniqueConstraint(fields=["account_id", "seq"], name="uq_account_snapshot_seq")]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.account_id} snapshot@{self.seq}"
