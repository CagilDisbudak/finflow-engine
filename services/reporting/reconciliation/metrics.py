"""Prometheus collector exposing reconciliation state from the database (alerting source).

Veritabanından mutabakat durumunu sunan Prometheus toplayıcısı (uyarı kaynağı).
Computed at scrape time so that runs executed by the Celery worker are visible on the API's ``/metrics``.
Celery işçisinde çalışan mutabakatlar da API ``/metrics`` uç noktasında görünsün diye kazıma anında hesaplanır.
"""

from __future__ import annotations

from collections.abc import Iterator

from prometheus_client.core import REGISTRY, GaugeMetricFamily

from finflow_common.logging import get_logger

log = get_logger(__name__)

_registered = False

SEVERITIES = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
STATUSES = ("BALANCED", "DISCREPANCIES", "ERROR", "RUNNING")


def _families() -> tuple[GaugeMetricFamily, GaugeMetricFamily, GaugeMetricFamily]:
    open_d = GaugeMetricFamily(
        "finflow_reconciliation_open_discrepancies", "Open reconciliation discrepancies", labels=["severity"]
    )
    last_status = GaugeMetricFamily(
        "finflow_reconciliation_last_status", "1 for the status of the latest reconciliation report", labels=["status"]
    )
    last_run = GaugeMetricFamily(
        "finflow_reconciliation_last_run_timestamp_seconds", "Start time of the latest reconciliation report"
    )
    return open_d, last_status, last_run


class ReconciliationCollector:
    def describe(self) -> Iterator[GaugeMetricFamily]:
        # No DB access here (called at registration time). / Kayıt anında çağrılır, DB erişimi yok.
        yield from _families()

    def collect(self) -> Iterator[GaugeMetricFamily]:
        open_d, last_status, last_run = _families()
        try:
            from django.db import close_old_connections, connection
            from django.db.models import Count

            if not connection.in_atomic_block:  # metrics thread of the worker: drop stale connections
                close_old_connections()

            from reconciliation.models import Discrepancy, ReconciliationReport

            counts = dict(
                Discrepancy.objects.filter(status=Discrepancy.Status.OPEN)
                .values_list("severity")
                .annotate(n=Count("id"))
                .values_list("severity", "n")
            )
            for sev in SEVERITIES:
                open_d.add_metric([sev], float(counts.get(sev, 0)))
            latest = ReconciliationReport.objects.order_by("-started_at").first()
            for st in STATUSES:
                last_status.add_metric([st], 1.0 if latest is not None and latest.status == st else 0.0)
            if latest is not None:
                last_run.add_metric([], latest.started_at.timestamp())
        except Exception as exc:  # noqa: BLE001 - metrics must never break scraping
            log.warning("reconciliation_metrics_unavailable", error=str(exc))
            return
        yield open_d
        yield last_status
        yield last_run


def register_collector() -> None:
    global _registered
    if _registered:
        return
    REGISTRY.register(ReconciliationCollector())
    _registered = True
