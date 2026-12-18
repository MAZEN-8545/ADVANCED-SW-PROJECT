"""HTTP contract for support reconciliation reports and review (US-31, US-36)."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import Principal
from app.payment_processing.models import Payment
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.reconciliation import ReconciliationService
from app.reconciliation.models import ReconciliationDifference, SettlementRecord
from app.shared.audit import AuditEntry
from app.shared.db import get_session

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
TODAY = NOW.date()
HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


class FakeAuth:
    def __init__(self):
        self.principals: dict[str, Principal] = {}

    def authenticate(self, token: str) -> Principal | None:
        return self.principals.get(token)


class Clock:
    def __call__(self):
        return NOW


class Wallet:
    def __init__(self):
        self.captures = []
        self.releases = []

    def lock_payer(self, _session, _payer):
        pass

    def capture(self, _session, payer, reference, total):
        self.captures.append((payer, reference, total))

    def release(self, _session, payer, reference, total):
        self.releases.append((payer, reference, total))


class Fees:
    def settle(self, *_args):
        pass


def _payment(session, *, status=PaymentStatus.FAILED, biller_reference="B-1"):
    reference = uuid4()
    session.add(
        Payment(
            reference=reference,
            payer_id=uuid4(),
            inquiry_reference=uuid4(),
            idempotency_key=str(reference),
            biller_code="ELECTROCO",
            biller_reference=biller_reference,
            amount=Decimal("100.00"),
            fee=Decimal("2.50"),
            commission=Decimal("0.00"),
            status=status,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    session.flush()
    return reference


@pytest.fixture()
def api_env(engine, sessions):
    auth = FakeAuth()
    wallet = Wallet()
    payment_service = PaymentService(
        sessions,
        SimpleNamespace(wallet=wallet, fees=Fees()),
        PaymentRules.load(),
        clock=Clock(),
    )
    reconciliation_service = ReconciliationService(payment_service, clock=Clock())
    application = create_app(
        auth=auth,
        reconciliation_service=reconciliation_service,
    )

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application) as client:
        yield client, sessions, auth, wallet
    application.dependency_overrides.clear()


def _auth(auth, *, role="support"):
    token = f"{role}-{uuid4().hex}"
    auth.principals[token] = Principal(uuid4(), role)
    return {"Authorization": f"Bearer {token}"}


def _run_body(**overrides):
    body = {
        "biller_code": "ELECTROCO",
        "settlement_date": TODAY.isoformat(),
        "file_name": "electroco.csv",
        "csv_text": f"{HEADER}\n",
    }
    body.update(overrides)
    return body


def test_support_runs_report_and_sees_each_difference_field(api_env):
    client, sessions, auth, _wallet = api_env
    with sessions() as session:
        reference = _payment(session)
        session.commit()

    response = client.post(
        "/api/support/reconciliation/reports",
        headers=_auth(auth),
        json=_run_body(
            csv_text=(
                f"{HEADER}\n"
                f"B-1,{reference},100.00,SUCCESS,2026-12-18T09:00:00Z\n"
            )
        ),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["biller_code"] == "ELECTROCO"
    assert body["settlement_date"] == "2026-12-18"
    assert body["source_file_name"] == "electroco.csv"
    assert len(body["differences"]) == 1
    difference = body["differences"][0]
    assert difference["type"] == "STATUS_MISMATCH"
    assert difference["payment_reference"] == str(reference)
    assert difference["paylink_reference"] == str(reference)
    assert difference["our_status"] == "Failed"
    assert difference["biller_status"] == "SUCCESS"
    assert difference["our_amount"] == "100.00"
    assert difference["settlement_amount"] == "100.00"
    assert difference["status"] == "OPEN"

    report_id = body["id"]
    fetched = client.get(
        f"/api/support/reconciliation/reports/{report_id}", headers=_auth(auth)
    )
    assert fetched.status_code == 200
    assert fetched.json() == body
    listed = client.get("/api/support/reconciliation/reports", headers=_auth(auth))
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [report_id]

    with sessions() as session:
        assert session.get(Payment, reference).status == PaymentStatus.FAILED
        record = session.scalar(select(SettlementRecord))
        assert record.matched_payment_id == reference


def test_support_reviews_difference_and_payment_state_is_unchanged(api_env):
    client, sessions, auth, _wallet = api_env
    with sessions() as session:
        reference = _payment(session)
        session.commit()
    created = client.post(
        "/api/support/reconciliation/reports",
        headers=_auth(auth),
        json=_run_body(
            csv_text=(
                f"{HEADER}\n"
                f"B-1,{reference},100.00,SUCCESS,2026-12-18T09:00:00Z\n"
            )
        ),
    )
    difference_id = created.json()["differences"][0]["id"]

    response = client.post(
        f"/api/support/reconciliation/differences/{difference_id}/review",
        headers=_auth(auth),
        json={"note": "  checked with biller  "},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "REVIEWED"
    assert body["review_note"] == "checked with biller"
    assert body["reviewed_by"] is not None
    assert body["reviewed_at"] is not None

    fetched = client.get(
        f"/api/support/reconciliation/differences/{difference_id}",
        headers=_auth(auth),
    )
    assert fetched.status_code == 200
    assert fetched.json()["review_note"] == "checked with biller"
    with sessions() as session:
        assert session.get(Payment, reference).status == PaymentStatus.FAILED
        difference = session.get(ReconciliationDifference, UUID(body["id"]))
        assert difference.status.value == "REVIEWED"
        audit = session.scalar(
            select(AuditEntry).where(AuditEntry.action == "RECONCILIATION_DIFFERENCE_REVIEWED")
        )
        assert audit is not None
        assert audit.details["note"] == "checked with biller"

    duplicate = client.post(
        f"/api/support/reconciliation/differences/{difference_id}/review",
        headers=_auth(auth),
        json={"note": "again"},
    )
    assert duplicate.status_code == 409


def test_reconciliation_routes_require_support_auth_and_validate_inputs(api_env):
    client, _sessions, auth, _wallet = api_env
    assert (
        client.post("/api/support/reconciliation/reports", json=_run_body()).status_code
        == 401
    )
    assert (
        client.post(
            "/api/support/reconciliation/reports",
            headers=_auth(auth, role="customer"),
            json=_run_body(),
        ).status_code
        == 403
    )
    bad_csv = client.post(
        "/api/support/reconciliation/reports",
        headers=_auth(auth),
        json=_run_body(csv_text="wrong,header\n"),
    )
    assert bad_csv.status_code == 422
    bad_biller = client.post(
        "/api/support/reconciliation/reports",
        headers=_auth(auth),
        json=_run_body(biller_code="UNKNOWN"),
    )
    assert bad_biller.status_code == 422
    missing = client.get(
        f"/api/support/reconciliation/reports/{uuid4()}", headers=_auth(auth)
    )
    assert missing.status_code == 404
    missing_difference = client.post(
        f"/api/support/reconciliation/differences/{uuid4()}/review",
        headers=_auth(auth),
        json={"note": "checked"},
    )
    assert missing_difference.status_code == 404
    missing_note = client.post(
        f"/api/support/reconciliation/differences/{uuid4()}/review",
        headers=_auth(auth),
        json={},
    )
    assert missing_note.status_code == 422


def test_support_api_uses_csv_alias_and_unknown_auto_completion(api_env):
    client, sessions, auth, wallet = api_env
    with sessions() as session:
        reference = _payment(session, status=PaymentStatus.UNKNOWN)
        session.commit()
    response = client.post(
        "/api/support/reconciliation/reports",
        headers=_auth(auth),
        json={
            "biller_code": "ELECTROCO",
            "settlement_date": TODAY.isoformat(),
            "file_name": "electroco.csv",
            "csv": (
                f"{HEADER}\n"
                f"B-1,{reference},100.00,SUCCESS,2026-12-18T09:00:00Z\n"
            ),
        },
    )
    assert response.status_code == 201
    assert response.json()["differences"] == []
    with sessions() as session:
        assert session.get(Payment, reference).status == PaymentStatus.COMPLETED
    assert len(wallet.captures) == 1
