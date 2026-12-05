"""Shared API helpers: role sets, query-parameter parsing, report formats.

Ortak API yardımcıları: rol kümeleri, sorgu parametresi ayrıştırma, rapor biçimleri.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.exceptions import ValidationError

from finflow_common.events.schemas import Role

#: Every staff role (ARCHITECTURE §10.3 "Any account (read)"). / Tüm personel rolleri.
STAFF_ROLES: tuple[Role, ...] = (Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN)
#: Reconciliation reports read access. / Mutabakat raporu okuma yetkisi.
RECONCILIATION_READ_ROLES: tuple[Role, ...] = (Role.OPERATOR, Role.AUDITOR, Role.ADMIN)
#: Kafka event explorer. / Kafka olay gezgini.
EVENT_EXPLORER_ROLES: tuple[Role, ...] = (Role.OPERATOR, Role.AUDITOR, Role.ADMIN)

WINDOWS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}

BUCKETS: dict[str, int] = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "6h": 21600, "1d": 86400}
DEFAULT_BUCKET: dict[str, str] = {"1h": "5m", "24h": "1h", "7d": "6h", "30d": "1d"}

REPORT_FORMATS = ("json", "csv", "pdf")
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_window(value: str | None, default: str = "24h") -> tuple[str, timedelta]:
    key = (value or default).strip()
    if key not in WINDOWS:
        raise ValidationError({"window": [f"Must be one of {', '.join(WINDOWS)}"]})
    return key, WINDOWS[key]


def parse_bucket(value: str | None, window_key: str) -> tuple[str, int]:
    key = (value or DEFAULT_BUCKET[window_key]).strip()
    if key not in BUCKETS:
        raise ValidationError({"bucket": [f"Must be one of {', '.join(BUCKETS)}"]})
    return key, BUCKETS[key]


def parse_format(value: str | None) -> str:
    fmt = (value or "json").strip().lower()
    if fmt not in REPORT_FORMATS:
        raise ValidationError({"format": [f"Must be one of {', '.join(REPORT_FORMATS)}"]})
    return fmt


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_bound(value: str | None, field: str, *, end: bool = False) -> datetime | None:
    """Parse ``date_from``/``date_to`` (ISO date or datetime) into an aware datetime.

    ``date_from``/``date_to`` değerini (ISO tarih veya tarih-saat) zaman dilimli datetime'a çevirir.

    For ``end=True`` the result is an **exclusive** upper bound: a plain date means "up to the end of
    that day", a datetime means "up to and including that instant".
    ``end=True`` için sonuç **hariç tutulan** üst sınırdır.
    """
    if value in (None, ""):
        return None
    text = str(value).strip()
    # Date-only first: on Python ≥ 3.11 parse_datetime() would also accept "2026-12-05" (as midnight).
    # Önce yalnızca tarih: Python ≥ 3.11'de parse_datetime() "2026-12-05" değerini de gece yarısı olarak kabul eder.
    if _DATE_ONLY.match(text):
        try:
            d = parse_date(text)
        except ValueError:
            d = None
        if d is None:
            raise ValidationError({field: ["Enter a valid ISO-8601 date or datetime."]})
        start = datetime.combine(d, time.min, tzinfo=UTC)
        return start + timedelta(days=1) if end else start
    if "T" in text:
        text = text.replace(" ", "+")  # "+03:00" arrives as " 03:00" after URL decoding
    try:
        dt = parse_datetime(text)
    except ValueError:
        dt = None
    if dt is None:
        raise ValidationError({field: ["Enter a valid ISO-8601 date or datetime."]})
    dt = _as_aware(dt)
    return dt + timedelta(microseconds=1) if end else dt


def parse_day(value: str | None, field: str) -> date | None:
    if value in (None, ""):
        return None
    try:
        d = parse_date(str(value).strip()[:10])
    except ValueError:
        d = None
    if d is None:
        raise ValidationError({field: ["Enter a valid ISO-8601 date."]})
    return d


def parse_uuid_param(value: str | None, field: str) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise ValidationError({field: ["Must be a valid UUID."]}) from exc


def try_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value).strip())
    except (ValueError, AttributeError, TypeError):
        return None


def isoformat(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return _as_aware(dt).astimezone(UTC).isoformat().replace("+00:00", "Z")
