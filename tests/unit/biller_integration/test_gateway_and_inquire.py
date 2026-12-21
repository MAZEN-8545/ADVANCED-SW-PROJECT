import asyncio
from decimal import Decimal

import httpx
import pytest

from app.biller_integration import gateway as gateway_module
from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.base import (
    BillerAdapter,
    BillerInquiry,
    BillerRequest,
    BillerResult,
    BillerStatus,
)
from app.biller_integration.callbacks import sign_callback
from app.biller_integration.gateway import BillerGateway
from app.payment_processing.contracts import PayableService
from mock_billers.aquaco import main as aquaco_main
from mock_billers.electroco import main as electroco_main
from mock_billers.topupnet.main import create_app as create_topupnet_app


def payable(biller_code="ELECTROCO", customer_identifier="12345678"):
    return PayableService(
        service_id=f"{biller_code}-SERVICE",
        biller_code=biller_code,
        customer_identifier=customer_identifier,
    )


@pytest.mark.asyncio
async def test_gateway_dispatches_pay_and_inquire(monkeypatch):
    calls = []
    expected_result = BillerResult("REF-1", BillerStatus.SUCCESS, "BILLER-1")
    expected_amount = Decimal("350.00")

    class FakeAdapter:
        async def pay(self, biller_code_request):
            calls.append(("pay", biller_code_request))
            return expected_result

        async def inquire(self, service):
            calls.append(("inquire", service))
            return expected_amount

    config = {"billers": {"ELECTROCO": {"base_url": "http://electroco.test"}}}
    seen = {}

    def fake_get_adapter(biller_code, passed_config):
        seen["args"] = (biller_code, passed_config)
        return FakeAdapter()

    monkeypatch.setattr(gateway_module, "get_adapter", fake_get_adapter)
    gateway = BillerGateway(config)
    request = BillerRequest("REF-1", "12345678", Decimal("350.00"))
    service = payable()

    assert await gateway.pay("ELECTROCO", request) is expected_result
    assert seen["args"] == ("ELECTROCO", config)
    assert await gateway.inquire(service) == expected_amount
    assert calls == [("pay", request), ("inquire", service)]


@pytest.mark.asyncio
async def test_gateway_inquire_preserves_customer_details(monkeypatch):
    expected = BillerInquiry(Decimal("123.45"), "Mona Hassan", "EGP")

    class FakeAdapter:
        async def inquire(self, service):
            return expected

    monkeypatch.setattr(gateway_module, "get_adapter", lambda *_args: FakeAdapter())
    gateway = BillerGateway({"billers": {"ELECTROCO": {"base_url": "http://x"}}})

    assert await gateway.inquire(payable()) is expected


@pytest.mark.asyncio
async def test_electroco_inquire_success_returns_customer_details_and_amount():
    app = electroco_main.create_app()
    adapter = ElectroCoAdapter(
        "http://test",
        transport=httpx.ASGITransport(app=app),
    )

    result = await adapter.inquire(payable())

    assert isinstance(result, BillerInquiry)
    assert result.amount == Decimal("350.00")
    assert result.customer_name == "Test Customer"
    assert result.currency == "EGP"


@pytest.mark.asyncio
async def test_electroco_inquire_unknown_meter_returns_failed():
    app = electroco_main.create_app()
    adapter = ElectroCoAdapter(
        "http://test",
        transport=httpx.ASGITransport(app=app),
    )

    result = await adapter.inquire(payable(customer_identifier="99999999"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "METER_NOT_FOUND"


@pytest.mark.asyncio
async def test_aquaco_inquire_success_returns_customer_details_and_amount():
    app = aquaco_main.create_app(normal_delay=0)
    adapter = AquaCoAdapter(
        "http://test",
        transport=httpx.ASGITransport(app=app),
    )

    result = await adapter.inquire(payable("AQUACO", "87654321"))

    assert isinstance(result, BillerInquiry)
    assert result.amount == Decimal("240.00")
    assert result.customer_name == "Test Customer"
    assert result.currency == "EGP"


@pytest.mark.asyncio
async def test_topupnet_inquire_returns_unsupported():
    adapter = TopUpNetAdapter("http://test")

    result = await adapter.inquire(payable("TOPUPNET", "01000000001"))

    assert result.status == BillerStatus.UNSUPPORTED
    assert result.reason


@pytest.mark.asyncio
async def test_inquire_timeout_returns_unknown_result():
    class SlowInquiryAdapter(BillerAdapter):
        async def _pay(self, request):
            raise NotImplementedError

        async def _inquire(self, service):
            await asyncio.sleep(1)

    result = await SlowInquiryAdapter(timeout_s=0.01).inquire(payable())

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"
    assert result.payment_ref == "ELECTROCO-SERVICE"


@pytest.mark.asyncio
async def test_inquire_unexpected_error_returns_unknown_result():
    class BrokenInquiryAdapter(BillerAdapter):
        async def _pay(self, request):
            raise NotImplementedError

        async def _inquire(self, service):
            raise KeyError("missing bill amount")

    result = await BrokenInquiryAdapter().inquire(payable())

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "unexpected adapter error"


@pytest.mark.asyncio
async def test_query_status_resends_same_payment_ref_through_pay(monkeypatch):
    class SpyAdapter:
        def __init__(self):
            self.requests = []

        async def pay(self, biller_code_request):
            self.requests.append(biller_code_request)
            return BillerResult(
                biller_code_request.payment_ref,
                BillerStatus.SUCCESS,
                "BILLER-ORIGINAL",
            )

    adapter = SpyAdapter()
    config = {"billers": {"ELECTROCO": {"base_url": "http://electroco.test"}}}
    monkeypatch.setattr(gateway_module, "get_adapter", lambda *_args: adapter)
    gateway = BillerGateway(config)

    result = await gateway.query_status("ELECTROCO", "PAY-REF-1")

    assert result.status == BillerStatus.SUCCESS
    assert result.biller_ref == "BILLER-ORIGINAL"
    assert len(adapter.requests) == 1
    assert adapter.requests[0].payment_ref == "PAY-REF-1"


@pytest.mark.asyncio
async def test_topupnet_query_status_returns_pending_from_original_acceptance(monkeypatch):
    app = create_topupnet_app(callback_delay=0, slow_delay=0)
    adapter = TopUpNetAdapter(
        "http://test",
        transport=httpx.ASGITransport(app=app),
        callback_url="http://paylink.test/api/callbacks/topupnet",
    )
    original = await adapter.pay(
        BillerRequest(
            "PL-T-QUERY-1",
            "01000000001",
            Decimal("100.00"),
            "http://paylink.test/api/callbacks/topupnet",
        )
    )
    assert original.status == BillerStatus.PENDING

    gateway = BillerGateway({"billers": {"TOPUPNET": {"base_url": "http://test"}}})
    monkeypatch.setattr(gateway_module, "get_adapter", lambda *_args: adapter)

    result = await gateway.query_status("TOPUPNET", "PL-T-QUERY-1")

    assert result.status == BillerStatus.PENDING
    assert result.biller_ref == original.biller_ref


@pytest.mark.asyncio
async def test_verify_callback_accepts_valid_signature():
    secret = "topupnet-shared-secret"
    gateway = BillerGateway(
        {
            "billers": {
                "TOPUPNET": {
                    "base_url": "http://topupnet.test",
                    "callback_secret": secret,
                }
            }
        },
        environ={},
    )
    body = b'{"status":"SUCCESS","paylink_reference":"ref-1"}'
    headers = {"X-Callback-Signature": sign_callback(secret, body)}

    assert await gateway.verify_callback("TOPUPNET", headers, body) is True


@pytest.mark.asyncio
async def test_verify_callback_header_is_case_insensitive():
    secret = "topupnet-shared-secret"
    gateway = BillerGateway(
        {"billers": {"TOPUPNET": {"base_url": "http://x", "callback_secret": secret}}},
        environ={},
    )
    body = b'{"status":"SUCCESS"}'
    headers = {"x-callback-signature": sign_callback(secret, body)}

    assert await gateway.verify_callback("topupnet", headers, body) is True


@pytest.mark.asyncio
async def test_verify_callback_rejects_missing_header():
    secret = "topupnet-shared-secret"
    gateway = BillerGateway(
        {"billers": {"TOPUPNET": {"base_url": "http://x", "callback_secret": secret}}},
        environ={},
    )

    assert await gateway.verify_callback("TOPUPNET", {}, b"{}") is False


@pytest.mark.asyncio
async def test_verify_callback_rejects_wrong_signature_and_tampered_body():
    secret = "topupnet-shared-secret"
    gateway = BillerGateway(
        {"billers": {"TOPUPNET": {"base_url": "http://x", "callback_secret": secret}}},
        environ={},
    )
    body = b'{"status":"SUCCESS"}'
    wrong = {"X-Callback-Signature": sign_callback("other-secret", body)}
    valid_headers = {"X-Callback-Signature": sign_callback(secret, body)}

    assert await gateway.verify_callback("TOPUPNET", wrong, body) is False
    assert await gateway.verify_callback("TOPUPNET", valid_headers, body + b" ") is False


@pytest.mark.asyncio
async def test_verify_callback_rejects_missing_secret(monkeypatch):
    monkeypatch.delenv("TOPUPNET_CALLBACK_SECRET", raising=False)
    gateway = BillerGateway({"billers": {"TOPUPNET": {"base_url": "http://x"}}}, environ={})
    body = b"{}"
    headers = {"X-Callback-Signature": "abc"}

    assert await gateway.verify_callback("TOPUPNET", headers, body) is False


@pytest.mark.asyncio
async def test_verify_callback_reads_secret_from_environment(monkeypatch):
    secret = "environment-shared-secret"
    monkeypatch.setenv("TOPUPNET_CALLBACK_SECRET", secret)
    gateway = BillerGateway({"billers": {"TOPUPNET": {"base_url": "http://x"}}})
    body = b'{"status":"SUCCESS"}'
    headers = {"X-Callback-Signature": sign_callback(secret, body)}

    assert await gateway.verify_callback("TOPUPNET", headers, body) is True


@pytest.mark.asyncio
async def test_verify_callback_missing_secret_does_not_log_secret_values(caplog):
    secret = "do-not-log-this-secret"
    gateway = BillerGateway(
        {"billers": {"TOPUPNET": {"base_url": "http://x", "callback_secret": secret}}},
        environ={},
    )
    headers = {"X-Callback-Signature": "bad-signature-value"}
    with caplog.at_level("DEBUG"):
        assert await gateway.verify_callback("TOPUPNET", headers, b"{}") is False
    assert secret not in caplog.text
    assert "bad-signature-value" not in caplog.text
