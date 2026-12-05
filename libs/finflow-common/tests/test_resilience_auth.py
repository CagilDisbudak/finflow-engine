import uuid

import pytest

from finflow_common.auth.testing import generate_test_keypair, make_token
from finflow_common.auth.tokens import TokenVerifier, bearer_token
from finflow_common.errors import ApiError
from finflow_common.events.schemas import Role
from finflow_common.masking import mask_mapping
from finflow_common.resilience import CircuitBreaker, CircuitOpenError, CircuitState, retry


def test_circuit_breaker_transitions():
    now = [0.0]
    cb = CircuitBreaker("x", failure_threshold=2, recovery_timeout=10, clock=lambda: now[0])
    for _ in range(2):
        with pytest.raises(ValueError):
            cb.call(lambda: (_ for _ in ()).throw(ValueError()))
    assert cb.state is CircuitState.OPEN
    with pytest.raises(CircuitOpenError):
        cb.call(lambda: 1)
    now[0] = 11
    assert cb.state is CircuitState.HALF_OPEN
    assert cb.call(lambda: 42) == 42
    assert cb.state is CircuitState.CLOSED


def test_retry_eventually_succeeds():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError()
        return "ok"

    assert retry(flaky, attempts=3, sleep=lambda _: None) == "ok"


def test_token_verification():
    _, public = generate_test_keypair()
    verifier = TokenVerifier(public_key=public)
    uid = uuid.uuid4()
    principal = verifier.verify(make_token(uid, Role.FRAUD_ANALYST))
    assert principal.user_id == uid and principal.role is Role.FRAUD_ANALYST
    assert principal.can_access_customer(uuid.uuid4(), Role.FRAUD_ANALYST)
    with pytest.raises(ApiError) as exc:
        verifier.verify(make_token(uid, ttl=-60))
    assert exc.value.code == "TOKEN_EXPIRED"
    with pytest.raises(ApiError):
        verifier.verify(make_token(uid, token_type="refresh"))
    with pytest.raises(ApiError):
        bearer_token("Basic abc")


def test_customer_object_level_rule():
    _, public = generate_test_keypair()
    uid = uuid.uuid4()
    p = TokenVerifier(public_key=public).verify(make_token(uid))
    assert p.can_access_customer(uid)
    assert not p.can_access_customer(uuid.uuid4())


def test_masking():
    masked = mask_mapping({"password": "x", "account_number": "FF001234567890", "email": "alice@example.com",
                           "nested": [{"token": "t"}]})
    assert masked["password"] == "***"
    assert masked["account_number"].endswith("7890") and masked["account_number"].startswith("*")
    assert masked["email"] == "al***@example.com"
    assert masked["nested"][0]["token"] == "***"
