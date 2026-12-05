"""Exhaustive state machine tests: every (payment type, from, to) triple against the ARCHITECTURE §5 diagram.

Kapsamlı durum makinesi testleri: her (tip, kaynak, hedef) üçlüsü ARCHITECTURE §5 diyagramına göre.
The oracle below is typed independently from the implementation's table.
Aşağıdaki kâhin tablo, uygulamadaki tablodan bağımsız olarak yazılmıştır.
"""

from __future__ import annotations

import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finflow_common.events.schemas import PaymentStatus, PaymentType
from payment_service.domain import state_machine as sm

S = PaymentStatus
ALL_STATUSES = list(PaymentStatus)
ALL_TYPES = list(PaymentType)

# Edges of the mermaid stateDiagram in ARCHITECTURE.md §5. / ARCHITECTURE.md §5 diyagramının kenarları.
DIAGRAM_EDGES = {
    ("CREATED", "VALIDATING"), ("CREATED", "CANCELLED"),
    ("VALIDATING", "FRAUD_CHECK"), ("VALIDATING", "FAILED"), ("VALIDATING", "CANCELLED"),
    ("FRAUD_CHECK", "FUNDS_RESERVED"), ("FRAUD_CHECK", "FAILED"), ("FRAUD_CHECK", "CANCELLED"),
    ("FUNDS_RESERVED", "PROCESSING"), ("FUNDS_RESERVED", "FAILED"), ("FUNDS_RESERVED", "CANCELLED"),
    ("PROCESSING", "COMPLETED"), ("PROCESSING", "FAILED"),
    ("COMPLETED", "REVERSING"),
    ("REVERSING", "REVERSED"), ("REVERSING", "COMPLETED"),
}
DEPOSIT_ONLY_EDGES = {("FRAUD_CHECK", "PROCESSING")}

EXPECTED_EVENT = {
    ("VALIDATING", "FRAUD_CHECK"): "payment.validated",
    ("VALIDATING", "FAILED"): "payment.rejected",
    ("FRAUD_CHECK", "FAILED"): "payment.rejected",
    ("FUNDS_RESERVED", "FAILED"): "payment.failed",
    ("PROCESSING", "FAILED"): "payment.failed",
    ("PROCESSING", "COMPLETED"): "payment.completed",
    ("REVERSING", "COMPLETED"): "payment.completed",
    ("CREATED", "CANCELLED"): "payment.cancelled",
    ("VALIDATING", "CANCELLED"): "payment.cancelled",
    ("FRAUD_CHECK", "CANCELLED"): "payment.cancelled",
    ("FUNDS_RESERVED", "CANCELLED"): "payment.cancelled",
    ("REVERSING", "REVERSED"): "payment.reversed",
}


def expected_allowed(payment_type: PaymentType, src: PaymentStatus, dst: PaymentStatus) -> bool:
    edge = (src.value, dst.value)
    return edge in DIAGRAM_EDGES or (payment_type is PaymentType.DEPOSIT and edge in DEPOSIT_ONLY_EDGES)


TRIPLES = [(t, a, b) for t, a, b in itertools.product(ALL_TYPES, ALL_STATUSES, ALL_STATUSES) if a is not b]


@pytest.mark.parametrize(("payment_type", "src", "dst"), TRIPLES,
                         ids=[f"{t.value}:{a.value}->{b.value}" for t, a, b in TRIPLES])
def test_every_transition_matches_the_diagram(payment_type: PaymentType, src: PaymentStatus,
                                              dst: PaymentStatus) -> None:
    allowed = expected_allowed(payment_type, src, dst)
    assert sm.can_transition(payment_type, src, dst) is allowed
    if allowed:
        plan = sm.plan_transition(payment_type, src, dst)
        assert plan.noop is False
        assert (plan.from_status, plan.to_status, plan.payment_type) == (src, dst, payment_type)
        specific = EXPECTED_EVENT.get((src.value, dst.value))
        assert plan.events == (("payment.status_changed", specific) if specific else ("payment.status_changed",))
    else:
        with pytest.raises(sm.InvalidTransition) as info:
            sm.plan_transition(payment_type, src, dst)
        assert info.value.from_status is src and info.value.to_status is dst
        assert info.value.payment_type is payment_type


@pytest.mark.parametrize("payment_type", ALL_TYPES)
@pytest.mark.parametrize("status", ALL_STATUSES)
def test_same_status_is_an_idempotent_noop(payment_type: PaymentType, status: PaymentStatus) -> None:
    plan = sm.plan_transition(payment_type, status, status)
    assert plan.noop is True
    assert plan.events == ()


def test_deposit_only_shortcut() -> None:
    assert sm.can_transition(PaymentType.DEPOSIT, S.FRAUD_CHECK, S.PROCESSING)
    for other in set(ALL_TYPES) - {PaymentType.DEPOSIT}:
        assert not sm.can_transition(other, S.FRAUD_CHECK, S.PROCESSING)


@pytest.mark.parametrize("status", [S.FAILED, S.CANCELLED, S.REVERSED])
def test_terminal_statuses_have_no_exit(status: PaymentStatus) -> None:
    assert sm.is_terminal(status)
    for payment_type in ALL_TYPES:
        assert sm.allowed_targets(payment_type, status) == frozenset()


def test_non_terminal_statuses() -> None:
    for status in set(ALL_STATUSES) - {S.FAILED, S.CANCELLED, S.REVERSED}:
        assert not sm.is_terminal(status)
        assert sm.allowed_targets(PaymentType.TRANSFER, status)


@pytest.mark.parametrize(("edge", "event"), sorted(EXPECTED_EVENT.items()))
def test_lifecycle_event_mapping(edge: tuple[str, str], event: str) -> None:
    assert sm.lifecycle_event_for(*edge) == event


@pytest.mark.parametrize("edge", [("CREATED", "VALIDATING"), ("FRAUD_CHECK", "FUNDS_RESERVED"),
                                  ("FUNDS_RESERVED", "PROCESSING"), ("FRAUD_CHECK", "PROCESSING"),
                                  ("COMPLETED", "REVERSING")])
def test_intermediate_transitions_only_emit_status_changed(edge: tuple[str, str]) -> None:
    assert sm.lifecycle_event_for(*edge) is None


def test_plan_properties_and_string_inputs() -> None:
    plan = sm.plan_transition("TRANSFER", "PROCESSING", "FAILED")
    assert plan.is_terminal and plan.events == ("payment.status_changed", "payment.failed")
    assert not sm.plan_transition("TRANSFER", "CREATED", "VALIDATING").is_terminal
    with pytest.raises(ValueError):
        sm.plan_transition("TRANSFER", "CREATED", "NOT_A_STATUS")


def test_cancellation_and_pending_sets() -> None:
    assert {S.VALIDATING, S.FRAUD_CHECK, S.FUNDS_RESERVED} == sm.CANCELLATION_REQUEST_STATUSES
    assert sm.PENDING_STATUSES.isdisjoint(sm.TERMINAL_STATUSES)
    assert S.COMPLETED not in sm.PENDING_STATUSES


@given(st.sampled_from(ALL_TYPES), st.lists(st.sampled_from(ALL_STATUSES), min_size=1, max_size=12))
def test_random_command_sequences_only_follow_diagram_edges(payment_type: PaymentType,
                                                            commands: list[PaymentStatus]) -> None:
    """Applying arbitrary commands (invalid ones rejected) only ever walks diagram edges from CREATED.

    Rastgele komut dizileri yalnızca diyagram kenarlarında ilerler.
    """
    current = S.CREATED
    for target in commands:
        try:
            plan = sm.plan_transition(payment_type, current, target)
        except sm.InvalidTransition:
            assert not expected_allowed(payment_type, current, target)
            continue
        if not plan.noop:
            assert expected_allowed(payment_type, current, target)
            current = target
    assert current in ALL_STATUSES
