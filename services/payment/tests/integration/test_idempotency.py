"""Idempotency (FR-IDEM): replay, fingerprint mismatch, missing key, scoping, retention, Redis cache.

Idempotency testleri: tekrar, parmak izi uyuşmazlığı, eksik anahtar, kapsam, saklama süresi, Redis önbelleği.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from payment_service.api.schemas import TransferRequest
from payment_service.db import SessionLocal
from payment_service.domain.idempotency import request_fingerprint
from payment_service.models import IdempotencyKey, Payment
from payment_service.services.idempotency import IdempotencyService, RedisResponseCache
from payment_service.tasks import purge_expired_idempotency_keys
from tests.conftest import TEST_REDIS_URL
from tests.integration.support import FakeOrchestrator, headers, new_key, outbox_events, seed_account


def transfer(src, dst, amount="100.00", **extra):
    return {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": amount, "currency": "USD", **extra}


def payment_count() -> int:
    with SessionLocal() as session:
        return session.execute(select(func.count()).select_from(Payment)).scalar_one()


def key_rows() -> list[IdempotencyKey]:
    with SessionLocal() as session:
        return list(session.execute(select(IdempotencyKey).order_by(IdempotencyKey.id)).scalars())


def test_replay_returns_the_same_payment_and_header(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                        headers=headers(src.customer_id, key=key))
    second = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                         headers=headers(src.customer_id, key=key))
    assert first.status_code == second.status_code == 202
    assert second.headers["Idempotent-Replayed"] == "true" and "Idempotent-Replayed" not in first.headers
    assert second.json() == first.json()
    assert payment_count() == 1 and len(outbox_events("payment.requested")) == 1
    [row] = key_rows()
    assert row.client_id == src.customer_id and row.operation == "transfer.create" and row.key == key
    assert row.response_status == 202 and str(row.resource_id) == first.json()["id"]
    expected = request_fingerprint("POST", "/api/v1/payments/transfers",
                                   TransferRequest.model_validate(transfer(src, dst)).model_dump(mode="json"))
    assert row.request_fingerprint == expected  # full route template + normalised body
    assert timedelta(hours=23, minutes=59) < row.expires_at - row.created_at <= timedelta(hours=24, seconds=1)


def test_semantically_equal_payload_replays(client: TestClient) -> None:
    """Fingerprints use the normalised body: "100.0" == "100.00", "usd" == "USD". / Normalleştirilmiş gövde."""
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst, "100.0"),
                        headers=headers(src.customer_id, key=key))
    again = client.post("/api/v1/payments/transfers", json={**transfer(src, dst, "100.00"), "currency": "usd"},
                        headers=headers(src.customer_id, key=key))
    assert again.headers.get("Idempotent-Replayed") == "true" and again.json()["id"] == first.json()["id"]


def test_same_key_different_payload_is_409(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    key = new_key()
    assert client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                       headers=headers(src.customer_id, key=key)).status_code == 202
    for changed in (transfer(src, dst, "100.01"), transfer(src, dst, description="other")):
        resp = client.post("/api/v1/payments/transfers", json=changed, headers=headers(src.customer_id, key=key))
        assert resp.status_code == 409 and resp.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert payment_count() == 1


@pytest.mark.parametrize("path", ["/api/v1/payments/transfers", "/api/v1/payments/deposits",
                                  "/api/v1/payments/withdrawals"])
def test_missing_key_is_428_even_with_an_invalid_body(client: TestClient, path: str) -> None:
    user = uuid.uuid4()
    resp = client.post(path, json={"amount": 12.5}, headers=headers(user))
    assert resp.status_code == 428 and resp.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_missing_key_on_refund_and_reverse(client: TestClient) -> None:
    pid = uuid.uuid4()
    resp = client.post(f"/api/v1/payments/{pid}/refund", json={"amount": "1.00"}, headers=headers(uuid.uuid4()))
    assert resp.status_code == 428
    resp = client.post(f"/api/v1/payments/{pid}/reverse", json={"reason": "x"},
                       headers=headers(uuid.uuid4(), "OPERATOR"))
    assert resp.status_code == 428


@pytest.mark.parametrize("key", ["short", "x" * 129, "bad key with spaces"])
def test_malformed_key_is_400(client: TestClient, key: str) -> None:
    src, dst = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers", json=transfer(src, dst), headers=headers(src.customer_id, key=key))
    assert resp.status_code == 400 and resp.json()["error"]["details"] == {"header": "Idempotency-Key"}


def test_keys_are_scoped_per_user_and_operation(client: TestClient) -> None:
    alice = seed_account()
    bob = seed_account()
    key = new_key()
    a = client.post("/api/v1/payments/transfers", json=transfer(alice, bob),
                    headers=headers(alice.customer_id, key=key))
    b = client.post("/api/v1/payments/transfers", json=transfer(bob, alice), headers=headers(bob.customer_id, key=key))
    assert a.status_code == b.status_code == 202 and a.json()["id"] != b.json()["id"]
    assert "Idempotent-Replayed" not in b.headers
    money = {"account_id": str(alice.account_id), "amount": "5.00", "currency": "USD"}
    dep = client.post("/api/v1/payments/deposits", json=money, headers=headers(alice.customer_id, key=key))
    wd = client.post("/api/v1/payments/withdrawals", json=money, headers=headers(alice.customer_id, key=key))
    assert dep.status_code == wd.status_code == 202
    assert dep.json()["payment_type"] == "DEPOSIT" and wd.json()["payment_type"] == "WITHDRAWAL"
    assert payment_count() == 4
    assert sorted(r.operation for r in key_rows()) == ["deposit.create", "transfer.create", "transfer.create",
                                                       "withdrawal.create"]


def test_failed_request_does_not_consume_the_key(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    key = new_key()
    bad = client.post("/api/v1/payments/transfers", json={**transfer(src, dst), "currency": "EUR"},
                      headers=headers(src.customer_id, key=key))
    assert bad.status_code == 422 and key_rows() == []
    good = client.post("/api/v1/payments/transfers", json=transfer(src, dst), headers=headers(src.customer_id, key=key))
    assert good.status_code == 202 and "Idempotent-Replayed" not in good.headers


def test_replay_returns_stored_response_even_after_status_changes(client: TestClient,
                                                                  orchestrator: FakeOrchestrator) -> None:
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                        headers=headers(src.customer_id, key=key))
    orchestrator.complete(first.json()["id"])
    replay = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                         headers=headers(src.customer_id, key=key))
    assert replay.json()["status"] == "CREATED" and replay.json() == first.json()
    current = client.get(f"/api/v1/payments/{first.json()['id']}", headers=headers(src.customer_id))
    assert current.json()["status"] == "COMPLETED"


def test_expired_key_is_rearmed_for_a_new_request(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                        headers=headers(src.customer_id, key=key))
    with SessionLocal.begin() as session:
        session.execute(update(IdempotencyKey).values(expires_at=func.now() - timedelta(seconds=1)))
    second = client.post("/api/v1/payments/transfers", json=transfer(src, dst, "7.00"),
                         headers=headers(src.customer_id, key=key))
    assert second.status_code == 202 and "Idempotent-Replayed" not in second.headers
    assert second.json()["id"] != first.json()["id"]
    [row] = key_rows()
    assert str(row.resource_id) == second.json()["id"] and row.expires_at > row.created_at


def test_purge_deletes_only_expired_keys(client: TestClient) -> None:
    src, dst = seed_account(), seed_account()
    keys = [new_key() for _ in range(5)]
    for i, key in enumerate(keys):
        client.post("/api/v1/payments/transfers", json=transfer(src, dst, f"{i + 1}.00"),
                    headers=headers(src.customer_id, key=key))
    with SessionLocal.begin() as session:
        session.execute(update(IdempotencyKey).where(IdempotencyKey.key.in_(keys[:3]))
                        .values(expires_at=func.now() - timedelta(minutes=1)))
    assert IdempotencyService(SessionLocal).purge_expired(batch_size=2) == 3  # two batches
    assert sorted(r.key for r in key_rows()) == sorted(keys[3:])
    with SessionLocal.begin() as session:
        session.execute(update(IdempotencyKey).values(expires_at=func.now() - timedelta(minutes=1)))
    assert purge_expired_idempotency_keys.apply().get() == 2
    assert key_rows() == []


# ------------------------------------------------------------------ Redis cache (optimisation only)


@pytest.fixture
def redis_cache():
    prefix = f"test-payment-idem:{uuid.uuid4().hex}"
    client = redis.Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        client.ping()
    except redis.RedisError as exc:  # pragma: no cover - environment without Redis
        pytest.skip(f"Redis not available: {exc}")
    yield RedisResponseCache(TEST_REDIS_URL, prefix=prefix), client, prefix
    for k in client.scan_iter(f"{prefix}:*"):
        client.delete(k)
    client.close()


def test_redis_cache_replays_committed_responses(app_factory, redis_cache) -> None:
    cache, raw, prefix = redis_cache
    client = TestClient(app_factory(cache=cache))
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                        headers=headers(src.customer_id, key=key))
    cached_key = f"{prefix}:{src.customer_id}:transfer.create:{key}"
    assert raw.exists(cached_key) and 0 < raw.ttl(cached_key) <= 3600
    # Remove the DB row: a replay can now only come from Redis. / Tekrar artık yalnızca Redis'ten gelebilir.
    with SessionLocal.begin() as session:
        session.execute(IdempotencyKey.__table__.delete())
    replay = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                         headers=headers(src.customer_id, key=key))
    assert replay.headers["Idempotent-Replayed"] == "true" and replay.json() == first.json()
    mismatch = client.post("/api/v1/payments/transfers", json=transfer(src, dst, "1.00"),
                           headers=headers(src.customer_id, key=key))
    assert mismatch.status_code == 409


def test_db_replay_warms_the_cache(app_factory, redis_cache) -> None:
    cache, raw, prefix = redis_cache
    src, dst = seed_account(), seed_account()
    key = new_key()
    TestClient(app_factory()).post("/api/v1/payments/transfers", json=transfer(src, dst),
                                   headers=headers(src.customer_id, key=key))
    client = TestClient(app_factory(cache=cache))
    replay = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                         headers=headers(src.customer_id, key=key))
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert raw.exists(f"{prefix}:{src.customer_id}:transfer.create:{key}")


class BrokenRedis:
    def get(self, *_: object) -> None:
        raise redis.ConnectionError("down")

    def set(self, *_: object, **__: object) -> None:
        raise redis.ConnectionError("down")


def test_cache_failures_degrade_to_the_database(app_factory) -> None:
    client = TestClient(app_factory(cache=RedisResponseCache(client=BrokenRedis())))
    src, dst = seed_account(), seed_account()
    key = new_key()
    first = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                        headers=headers(src.customer_id, key=key))
    replay = client.post("/api/v1/payments/transfers", json=transfer(src, dst),
                         headers=headers(src.customer_id, key=key))
    assert first.status_code == 202 and replay.headers["Idempotent-Replayed"] == "true"
    assert payment_count() == 1
