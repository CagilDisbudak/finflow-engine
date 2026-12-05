"""Reconciliation reports and discrepancies. / Mutabakat raporları ve uyumsuzluklar.

Reconciliation only *reports* problems – it never modifies financial data in any service.
Mutabakat yalnızca sorunları *raporlar* – hiçbir servisteki finansal veriyi asla değiştirmez.
"""

from __future__ import annotations

import uuid

from django.db import models


class ReconciliationReport(models.Model):
    class Status(models.TextChoices):
        RUNNING = "RUNNING"
        BALANCED = "BALANCED"
        DISCREPANCIES = "DISCREPANCIES"
        ERROR = "ERROR"

    class Trigger(models.TextChoices):
        SCHEDULED = "SCHEDULED"
        MANUAL = "MANUAL"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING, db_index=True)
    trigger = models.CharField(max_length=16, choices=Trigger.choices, default=Trigger.SCHEDULED)
    triggered_by = models.UUIDField(null=True, blank=True)
    correlation_id = models.CharField(max_length=100, blank=True, default="")
    started_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.IntegerField(null=True, blank=True)
    discrepancy_count = models.IntegerField(default=0)
    checks = models.JSONField(default=dict)

    class Meta:
        db_table = "reconciliation_reports"
        ordering = ["-started_at"]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.id} {self.status}"


class Discrepancy(models.Model):
    class Severity(models.TextChoices):
        LOW = "LOW"
        MEDIUM = "MEDIUM"
        HIGH = "HIGH"
        CRITICAL = "CRITICAL"

    class Status(models.TextChoices):
        OPEN = "OPEN"
        ACKNOWLEDGED = "ACKNOWLEDGED"
        RESOLVED = "RESOLVED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(ReconciliationReport, on_delete=models.CASCADE, related_name="discrepancies")
    # "check" would shadow Model.check(); stored in column "check". / Model.check() ile çakışmaması için.
    check_name = models.CharField(max_length=40, db_column="check", db_index=True)
    severity = models.CharField(max_length=10, choices=Severity.choices, db_index=True)
    resource_type = models.CharField(max_length=40)
    resource_id = models.CharField(max_length=200, blank=True, default="")
    expected = models.TextField(null=True, blank=True)
    actual = models.TextField(null=True, blank=True)
    message = models.TextField()
    details = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    reviewer_id = models.UUIDField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "reconciliation_discrepancies"
        ordering = ["-created_at", "id"]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.check_name}:{self.severity}:{self.resource_id}"
