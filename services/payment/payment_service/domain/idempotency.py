"""Idempotency primitives: key validation and request fingerprints (FR-IDEM).

Idempotency temel öğeleri: anahtar doğrulama ve istek parmak izi (FR-IDEM).

* Key format: 8–128 characters of ``[A-Za-z0-9_\\-:.]``. / Anahtar biçimi: 8–128 karakter.
* Fingerprint: SHA-256 of the canonical JSON ``{"method", "route", "body"}`` where ``route`` is the route
  *template* (e.g. ``/api/v1/payments/{payment_id}/refund``) and ``body`` the validated, normalised request
  body. Same logical request ⇒ same fingerprint; any material difference ⇒ ``409 IDEMPOTENCY_KEY_REUSED``.
  Parmak izi: yöntem, rota şablonu ve normalleştirilmiş gövdenin kanonik JSON'unun SHA-256 özeti.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-:.]{8,128}$")


class InvalidIdempotencyKey(ValueError):  # noqa: N818 - domain vocabulary
    """The header value does not match the allowed format. / Başlık değeri izin verilen biçimde değil."""


def validate_idempotency_key(value: str) -> str:
    """Return the key unchanged if valid, else raise :class:`InvalidIdempotencyKey`."""
    if not isinstance(value, str) or not KEY_PATTERN.fullmatch(value):
        raise InvalidIdempotencyKey("Idempotency-Key must be 8-128 characters of [A-Za-z0-9_-:.]")
    return value


def canonical_json(value: Any) -> str:
    """Deterministic JSON: sorted keys, no insignificant whitespace, UTF-8 preserved.

    Belirlenimci JSON: sıralı anahtarlar, gereksiz boşluk yok.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def request_fingerprint(method: str, route: str, body: Any) -> str:
    """SHA-256 hex digest (64 chars) identifying the request payload. / İsteği tanımlayan SHA-256 özeti."""
    document = {"method": method.upper(), "route": route, "body": body}
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()
