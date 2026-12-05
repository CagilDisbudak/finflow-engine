"""Timeouts, re-sends, STUCK and operator retry (pure) + backoff policy. / Zaman aşımı ve yeniden gönderim."""

from __future__ import annotations

import pytest
from finflow_common.events.schemas import PaymentType, SagaStatus

from orchestrator_service.domain import engine, retry_delay
from orchestrator_service.domain.model import StepStatus
from tests.support.builders import NOW, fire, start


def _at_reserve():
    s0 = start(PaymentType.TRANSFER).new_state
    return fire(fire(s0, "account.validated").new_state, "fraud.checked").new_state


def test_timeout_resends_identical_command_and_counts_the_attempt():
    s = _at_reserve()
    d = engine.on_timeout(s, max_attempts=8, now=NOW)
    assert d.accepted and d.new_state.attempts == 1 and d.new_state.status == SagaStatus.RUNNING
    cmd = d.tracked_command
    assert cmd.event_type == "account.reserve_funds" and cmd.payload == s.last_command.payload
    row = d.step_log[0]
    assert (row.step, row.status, row.command) == ("RESERVE_FUNDS", StepStatus.RETRIED, True)
    assert row.details["attempt"] == 1
    assert d.emitted("saga.state_changed")[0]["attempts"] == 1


def test_timeout_after_max_attempts_marks_stuck_and_never_fails_the_payment():
    s = _at_reserve().evolve(attempts=8)
    d = engine.on_timeout(s, max_attempts=8, now=NOW)
    st = d.new_state
    assert st.status == SagaStatus.STUCK and st.context.stuck_from == SagaStatus.RUNNING
    assert st.failure_code == "MAX_ATTEMPTS_EXCEEDED" and d.tracked_command is None
    assert not d.emitted("payment.transition_status")  # a timeout never implies failure
    assert d.emitted("saga.state_changed")[0]["status"] == "STUCK"


def test_timeout_is_a_no_op_for_parked_terminal_and_stuck_sagas():
    s0 = start(PaymentType.TRANSFER).new_state
    parked = fire(fire(s0, "account.validated").new_state, "fraud.checked", decision="REVIEW").new_state
    failed = fire(s0, "account.validation_failed").new_state
    stuck = engine.on_timeout(_at_reserve().evolve(attempts=8), max_attempts=8, now=NOW).new_state
    for state in (parked, failed, stuck):
        d = engine.on_timeout(state, max_attempts=8, now=NOW)
        assert not d.accepted and d.commands_to_emit == () and d.new_state == state


def test_compensating_timeout_keeps_original_failure_on_stuck():
    s = _at_reserve()
    compensating = fire(fire(s, "funds.reserved").new_state, "ledger.posting_failed").new_state
    stuck = engine.on_timeout(compensating.evolve(attempts=8), max_attempts=8, now=NOW).new_state
    assert stuck.failure_code == "LEDGER_REJECTED" and stuck.context.stuck_from == SagaStatus.COMPENSATING
    resumed = engine.retry_stuck(stuck, now=NOW).new_state
    assert resumed.status == SagaStatus.COMPENSATING and resumed.failure_code == "LEDGER_REJECTED"


def test_operator_retry_resets_budget_and_resends():
    stuck = engine.on_timeout(_at_reserve().evolve(attempts=8), max_attempts=8, now=NOW).new_state
    d = engine.retry_stuck(stuck, now=NOW)
    assert d.new_state.status == SagaStatus.RUNNING and d.new_state.attempts == 0
    assert d.new_state.failure_code is None and d.tracked_command.payload == stuck.last_command.payload
    assert d.step_log[0].details["manual"] is True


@pytest.mark.parametrize(("attempt", "expected"), [(0, 15), (1, 30), (2, 60), (3, 120), (4, 120), (50, 120)])
def test_backoff_doubles_from_step_timeout_up_to_cap(attempt, expected):
    assert retry_delay(attempt, base=15, cap=120) == expected


def test_backoff_jitter_is_bounded():
    assert retry_delay(1, base=15, cap=120, jitter_ratio=0.1, jitter_draw=0.0) == 30
    assert retry_delay(1, base=15, cap=120, jitter_ratio=0.1, jitter_draw=0.999) == pytest.approx(32.997)
    assert retry_delay(3, base=15, cap=120, jitter_ratio=0.1, jitter_draw=5) == pytest.approx(132)
    with pytest.raises(ValueError, match="attempt"):
        retry_delay(-1, base=15, cap=120)
