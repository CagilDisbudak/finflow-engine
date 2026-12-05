import httpx
import pytest

from finflow_common.errors import ApiError
from finflow_common.internal import InternalClient


def _client(handler, **kw):
    return InternalClient("http://svc", "tok", name="svc", transport=httpx.MockTransport(handler), **kw)


def test_success_sends_internal_token():
    seen = {}

    def h(req):
        seen["token"] = req.headers["X-Internal-Token"]
        return httpx.Response(200, json={"ok": True})

    assert _client(h).get("/internal/v1/x") == {"ok": True}
    assert seen["token"] == "tok"


def test_404_is_not_an_outage():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(404, json={"error": {}})

    c = _client(h)
    for _ in range(10):
        with pytest.raises(ApiError) as exc:
            c.get("/x")
        assert exc.value.code == "NOT_FOUND"
    assert len(calls) == 10  # no retries
    assert c.breaker.state == "CLOSED"


def test_5xx_retried_then_circuit_opens():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(503)

    c = _client(h, attempts=2)
    for _ in range(5):
        with pytest.raises(ApiError) as exc:
            c.get("/x")
        assert exc.value.code == "SERVICE_UNAVAILABLE"
    assert len(calls) == 10
    with pytest.raises(ApiError) as exc:
        c.get("/x")
    assert exc.value.code == "CIRCUIT_OPEN"
