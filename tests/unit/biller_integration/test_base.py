import asyncio
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from app.biller_integration.base import (
    BillerAdapter,
    BillerRequest,
    BillerResult,
    BillerStatus,
)


@pytest.fixture
def request():
    return BillerRequest(
        payment_ref="PAY-001",
        customer_identifier="CUSTOMER-001",
        amount=Decimal("100.00"),
    )


@pytest.mark.asyncio
async def test_timeout_returns_unknown_with_reason(request):
    class SlowAdapter(BillerAdapter):
        async def _pay(self, request):
            await asyncio.sleep(1)

    result = await SlowAdapter(timeout_s=0.01).pay(request)

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"
    assert result.payment_ref == request.payment_ref


@pytest.mark.asyncio
async def test_adapter_key_error_returns_unknown(request):
    class BrokenAdapter(BillerAdapter):
        async def _pay(self, request):
            raise KeyError("missing response field")

    result = await BrokenAdapter().pay(request)

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "unexpected adapter error"


@pytest.mark.asyncio
async def test_success_result_passes_through_unchanged(request):
    expected = BillerResult(
        payment_ref=request.payment_ref,
        status=BillerStatus.SUCCESS,
        biller_ref="BILLER-001",
    )

    class SuccessfulAdapter(BillerAdapter):
        async def _pay(self, request):
            return expected

    result = await SuccessfulAdapter().pay(request)

    assert result is expected


def test_base_adapter_cannot_be_instantiated():
    with pytest.raises(TypeError):
        BillerAdapter()


def test_request_dataclass_is_frozen(request):
    with pytest.raises(FrozenInstanceError):
        request.amount = Decimal("200.00")