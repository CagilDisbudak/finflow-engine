"""Kafka command handlers: inbox, reply envelopes, idempotency of every command, DLQ / retry routing.

Kafka komut işleyicileri: inbox, yanıt zarfları, her komutun idempotency'si, DLQ / retry yönlendirmesi.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from account_helpers import (
    capture_cmd,
    create_account,
    credit_cmd,
    envelope,
    fake_chaos,
    outbox_envelopes,
    refresh,
    release_cmd,
    reserve_cmd,
    validate_cmd,
)
from finflow_common.events.schemas import PaymentType
from finflow_common.messaging import NonRetryableError, RetryableError
from finflow_common.messaging.consumer import MessageContext, MessageProcessor, Outcome
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import ProcessedEvent

from accounts.consumers import CONSUMER, build_handlers
from accounts.models import BalanceMovement, FundsReservation

pytestmark = pytest.mark.django_db

CTX = MessageContext(topic="account.commands", original_topic="account.commands")
D = Decimal


@pytest.fixture()
def handlers() -> dict:
    return build_handlers(chaos=None)


def run(handlers: dict, env) -> None:  # noqa: ANN001
    handlers[env.event_type](env, CTX)


def test_reply_envelope_carries_saga_fields_causation_correlation_and_key(handlers: dict) -> None:
    account = create_account(available="100")
    cmd = reserve_cmd(account, "10.00")
    env = envelope("account.reserve_funds", cmd, correlation_id="corr-abc-12345")
    run(handlers, env)

    [reply] = outbox_envelopes("funds.reserved")
    assert reply.producer == "account-service"
    assert reply.key == str(cmd.payment_id)
    assert reply.causation_id == str(env.event_id)
    assert reply.correlation_id == "corr-abc-12345"
    assert reply.payload["saga_id"] == str(cmd.saga_id)
    assert reply.payload["payment_id"] == str(cmd.payment_id)
    assert reply.payload["step"] == "RESERVE_FUNDS"
    assert reply.payload["amount"] == "10.00" and reply.payload["available_balance_after"] == "90.00"
    assert ProcessedEvent.objects.filter(consumer=CONSUMER, event_id=env.event_id).exists()


def _commands(source, dest):  # noqa: ANN001, ANN202
    """(name, setup, command factory) for every command type."""
    return [
        ("validate", None, lambda: validate_cmd(PaymentType.TRANSFER, source.customer_id, source=source,
                                                destination=dest)),
        ("reserve", None, lambda: reserve_cmd(source, "100.00", operation_id="op-1")),
        ("release", "reserve", lambda: release_cmd("op-1")),
        ("capture", "reserve", lambda: capture_cmd("op-1", dest)),
        ("credit", None, lambda: credit_cmd(dest, "7.00", operation_id="dep-1")),
    ]


EVENT_TYPES = {
    "validate": ("account.validate_payment", "account.validated"),
    "reserve": ("account.reserve_funds", "funds.reserved"),
    "release": ("account.release_funds", "funds.released"),
    "capture": ("account.capture_funds", "funds.captured"),
    "credit": ("account.credit_funds", "funds.credited"),
}


def _state(source, dest) -> tuple:  # noqa: ANN001
    s, d = refresh(source), refresh(dest)
    return (s.available_balance, s.reserved_balance, d.available_balance, d.reserved_balance,
            BalanceMovement.objects.count(), FundsReservation.objects.count())


@pytest.mark.parametrize("name", list(EVENT_TYPES))
def test_same_event_delivered_twice_is_applied_once(handlers: dict, name: str) -> None:
    source, dest = create_account(available="1000"), create_account()
    spec = {n: (setup, factory) for n, setup, factory in _commands(source, dest)}
    setup, factory = spec[name]
    if setup:
        run(handlers, envelope(EVENT_TYPES[setup][0], spec[setup][1]()))
    command_type, reply_type = EVENT_TYPES[name]
    env = envelope(command_type, factory())

    run(handlers, env)
    after_first = _state(source, dest)
    replies_first = len(outbox_envelopes(reply_type))
    run(handlers, env)  # broker redelivery: identical envelope / aynı zarf tekrar teslim edildi

    assert _state(source, dest) == after_first
    assert len(outbox_envelopes(reply_type)) == replies_first == 1
    assert ProcessedEvent.objects.filter(event_id=env.event_id).count() == 1


@pytest.mark.parametrize("name", list(EVENT_TYPES))
def test_re_sent_command_with_new_event_id_re_emits_original_outcome(handlers: dict, name: str) -> None:
    source, dest = create_account(available="1000"), create_account()
    spec = {n: (setup, factory) for n, setup, factory in _commands(source, dest)}
    setup, factory = spec[name]
    if setup:
        run(handlers, envelope(EVENT_TYPES[setup][0], spec[setup][1]()))
    command_type, reply_type = EVENT_TYPES[name]
    cmd = factory()
    first_env, second_env = envelope(command_type, cmd), envelope(command_type, cmd)
    assert first_env.event_id != second_env.event_id

    run(handlers, first_env)
    after_first = _state(source, dest)
    run(handlers, second_env)  # orchestrator timeout → identical payload, new event_id

    assert _state(source, dest) == after_first  # no second money movement / ikinci para hareketi yok
    first_reply, second_reply = outbox_envelopes(reply_type)
    assert second_reply.event_id != first_reply.event_id
    assert first_reply.causation_id == str(first_env.event_id)
    assert second_reply.causation_id == str(second_env.event_id)
    assert second_reply.payload == first_reply.payload


def test_money_flow_end_to_end_through_handlers(handlers: dict) -> None:
    source, dest = create_account(available="1000"), create_account(available="0")
    run(handlers, envelope("account.reserve_funds", reserve_cmd(source, "250.00", operation_id="pay-1")))
    run(handlers, envelope("account.capture_funds", capture_cmd("pay-1", dest)))
    run(handlers, envelope("account.credit_funds", credit_cmd(source, "10.00", operation_id="dep-9")))
    assert (refresh(source).available_balance, refresh(source).reserved_balance) == (D("760"), D("0"))
    assert refresh(dest).available_balance == D("250")
    assert [e.event_type for e in outbox_envelopes()] == ["funds.reserved", "funds.captured", "funds.credited"]


def test_failure_replies_are_written_to_the_outbox(handlers: dict) -> None:
    account = create_account(available="5")
    run(handlers, envelope("account.reserve_funds", reserve_cmd(account, "100.00")))
    [reply] = outbox_envelopes("funds.reservation_failed")
    assert reply.payload["reason_code"] == "INSUFFICIENT_FUNDS"


def test_capture_handler_uses_injected_chaos() -> None:
    source, dest = create_account(available="100"), create_account()
    chaotic = build_handlers(chaos=fake_chaos(fail_capture="1"))
    run(chaotic, envelope("account.reserve_funds", reserve_cmd(source, "10.00", operation_id="op-c")))
    run(chaotic, envelope("account.capture_funds", capture_cmd("op-c", dest)))
    [reply] = outbox_envelopes("funds.capture_failed")
    assert reply.payload["reason_code"] == "SIMULATED_CAPTURE_FAILURE"


@pytest.mark.parametrize("fault", ["unavailable", "fail_processing"])
def test_chaos_unavailable_raises_retryable_error_without_side_effects(fault: str) -> None:
    account = create_account(available="100")
    chaotic = build_handlers(chaos=fake_chaos(**{fault: "1"}))
    env = envelope("account.reserve_funds", reserve_cmd(account, "10.00"))
    with pytest.raises(RetryableError):
        run(chaotic, env)
    assert not ProcessedEvent.objects.exists() and not outbox_envelopes()


def test_invalid_payload_is_non_retryable(handlers: dict) -> None:
    account = create_account(available="100")
    good = envelope("account.reserve_funds", reserve_cmd(account, "10.00"))
    bad = good.model_copy(update={"payload": {**good.payload, "amount": 10.5}})  # JSON number → rejected
    with pytest.raises(NonRetryableError):
        run(handlers, bad)
    assert not ProcessedEvent.objects.exists()


def test_processor_routes_invalid_commands_to_dlq_and_handles_valid_ones() -> None:
    account = create_account(available="100")
    producer = InMemoryProducer()
    processor = MessageProcessor(service="account-service", group_id="account-service",
                                 handlers=build_handlers(), producer=producer)
    good = envelope("account.reserve_funds", reserve_cmd(account, "10.00"))
    bad = good.model_copy(update={"event_id": uuid.uuid4(), "payload": {"operation_id": "x"}})

    assert processor.process("account.commands", good.key, good.to_bytes()) == Outcome.PROCESSED
    assert processor.process("account.commands", bad.key, bad.to_bytes()) == Outcome.DEAD_LETTERED
    assert [m.topic for m in producer.messages] == ["dlq.account-service"]
    assert len(outbox_envelopes("funds.reserved")) == 1


def test_processor_retries_transient_failures_and_ignores_unknown_events() -> None:
    account = create_account(available="100")
    producer = InMemoryProducer()
    processor = MessageProcessor(service="account-service", group_id="account-service",
                                 handlers=build_handlers(chaos=fake_chaos(unavailable="1")), producer=producer)
    env = envelope("account.reserve_funds", reserve_cmd(account, "10.00"))
    assert processor.process("account.commands", env.key, env.to_bytes()) == Outcome.RETRIED
    assert producer.messages[0].topic == "retry.account-service"
    other = env.model_copy(update={"event_type": "ledger.post_entry"})
    assert processor.process("account.commands", env.key, other.to_bytes()) == Outcome.IGNORED
