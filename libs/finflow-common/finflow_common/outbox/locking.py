"""Single active outbox relay per service (keeps per-key publish order with several worker replicas).

Servis başına tek aktif outbox relay (birden çok worker kopyasında anahtar bazlı yayın sırasını korur).

``FOR UPDATE SKIP LOCKED`` alone lets two relays publish *different* batches at the same time, so a later event of
one payment could reach Kafka before an earlier one. Every batch therefore first takes a transaction-scoped
PostgreSQL advisory lock derived from the service name; a relay that does not get it simply skips the round.
Batches are thus published strictly one after another, in ``id`` order, while any replica can take over at once
if the active one stops. / Her parti önce servis adından türetilen işlem kapsamlı bir advisory lock alır;
alamayan relay o turu atlar. Böylece partiler sırayla yayımlanır, aktif kopya durursa diğeri hemen devralır.
"""

from __future__ import annotations

import hashlib


def relay_lock_key(service: str) -> int:
    """Stable signed 64-bit advisory-lock key for ``service``. / Servis için kararlı 64 bit kilit anahtarı."""
    digest = hashlib.sha256(f"finflow-outbox-relay:{service}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)
