"""Scheduled reconciliation (Celery beat, every RECONCILIATION_INTERVAL_SECONDS). / Zamanlanmış mutabakat."""

from __future__ import annotations

from celery import shared_task

from reconciliation.clients import default_clients
from reconciliation.models import ReconciliationReport
from reconciliation.services import ReconciliationService


@shared_task(name="reconciliation.tasks.run_reconciliation")
def run_reconciliation() -> str:
    report = ReconciliationService(default_clients()).run(trigger=ReconciliationReport.Trigger.SCHEDULED)
    return str(report.id)
