"""Flow-table helpers (pure). / Akış tablosu yardımcıları (saf)."""

from __future__ import annotations

import uuid

import pytest
from finflow_common.events.schemas import PaymentType, SagaStep, SagaType

from orchestrator_service.domain.flows import (
    DEPOSIT_FLOW,
    REVERSAL_OF_TRANSFER,
    REVERSAL_OF_WITHDRAWAL,
    TRANSFER_FLOW,
    flow_for,
    service_of,
)
from orchestrator_service.services.saga_service import _uuid


def test_flow_selection_per_saga_and_payment_type():
    assert flow_for(SagaType.TRANSFER, PaymentType.REFUND) is TRANSFER_FLOW
    assert flow_for(SagaType.DEPOSIT, PaymentType.DEPOSIT) is DEPOSIT_FLOW
    assert flow_for(SagaType.REVERSAL, PaymentType.WALLET_TRANSFER) is REVERSAL_OF_TRANSFER
    assert flow_for("REVERSAL", "WITHDRAWAL") is REVERSAL_OF_WITHDRAWAL


def test_cancellation_boundaries():
    assert TRANSFER_FLOW.cancellable_at(SagaStep.RESERVE_FUNDS)
    assert TRANSFER_FLOW.cancellable_at(SagaStep.AWAITING_REVIEW)
    assert not TRANSFER_FLOW.cancellable_at(SagaStep.POST_LEDGER)
    assert not TRANSFER_FLOW.cancellable_at(SagaStep.RELEASE_FUNDS)  # compensation step
    assert TRANSFER_FLOW.cancellable_before(SagaStep.POST_LEDGER)
    assert not TRANSFER_FLOW.cancellable_before(SagaStep.CAPTURE_FUNDS)
    assert not REVERSAL_OF_TRANSFER.cancellable_at(SagaStep.RESERVE_FUNDS)
    assert not REVERSAL_OF_TRANSFER.cancellable_before(SagaStep.RESERVE_FUNDS)
    with pytest.raises(KeyError):
        DEPOSIT_FLOW.index(SagaStep.RESERVE_FUNDS)
    assert DEPOSIT_FLOW.next_after(SagaStep.CREDIT_FUNDS) is None


def test_service_names_and_uuid_parsing():
    assert service_of("account.capture_funds") == "account-service"
    assert service_of("ledger.post_reversal") == "ledger-service"
    assert service_of("payment.transition_status") is None
    value = uuid.uuid4()
    assert _uuid(value) is value and _uuid(str(value)) == value
    assert _uuid(None) is None and _uuid("") is None and _uuid("not-a-uuid") is None
