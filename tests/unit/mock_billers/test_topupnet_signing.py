import asyncio
import hashlib
import hmac
import json

import httpx
import pytest

from mock_billers.topupnet import main

SECRET = "topupnet-mock-callback-secret"


@pytest.mark.asyncio
async def test_send_callback_signs_exact_raw_bytes_and_uses_content(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, *, content=None, headers=None, json=None):
            captured.update(url=url, content=content, headers=headers, json=json)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeClient)
    body = {
        "paylink_reference": "ref-1",
        "biller_reference": "TOP-8001",
        "status": "SUCCESS",
    }

    await main.send_callback("http://paylink.test/callback", body, SECRET)

    expected_body = json.dumps(body, separators=(",", ":")).encode("utf-8")
    expected_signature = hmac.new(
        SECRET.encode("utf-8"),
        expected_body,
        hashlib.sha256,
    ).hexdigest()
    assert captured["json"] is None
    assert captured["content"] == expected_body
    assert captured["headers"]["X-Callback-Signature"] == expected_signature


@pytest.mark.asyncio
async def test_create_app_uses_callback_secret_for_default_sender(monkeypatch):
    calls = []

    async def fake_send_callback(url, body, secret=None):
        calls.append((url, body.copy(), secret))

    monkeypatch.setattr(main, "send_callback", fake_send_callback)
    app = main.create_app(callback_delay=0, slow_delay=0, callback_secret=SECRET)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/recharges",
            json={
                "paylink_reference": "PL-T-SIGN-1",
                "phone_number": "01000000001",
                "amount": "100.00",
                "currency": "EGP",
                "callback_url": "http://paylink.test/api/callbacks/topupnet",
            },
        )
        await asyncio.sleep(0.02)

    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0][2] == SECRET
    assert calls[0][1]["status"] == "SUCCESS"
