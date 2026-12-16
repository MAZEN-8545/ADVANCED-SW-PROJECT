"""Shared builders for Catalog API tests (never imported by application code)."""

from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)
from app.payment_processing.contracts import Principal


def login(auth, *, role: str = "admin", account_id: UUID | None = None) -> str:
    token = f"token-{uuid4().hex}"
    auth.principals[token] = Principal(account_id=account_id or uuid4(), role=role)
    return token


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def seed_biller(
    session: Session,
    *,
    code: str = "ELECTROCO",
    name: str = "ElectroCo",
    category: BillerCategory = BillerCategory.ELECTRICITY,
    integration_style: IntegrationStyle | None = IntegrationStyle.REST_SYNC,
    active: bool = True,
) -> Biller:
    biller = Biller(
        code=code,
        name=name,
        category=category,
        integration_style=integration_style,
        active=active,
    )
    session.add(biller)
    session.flush()
    return biller


def seed_service(
    session: Session,
    biller: Biller,
    *,
    public_id: str = "electroco-prepaid",
    name: str = "Prepaid electricity",
    identifier_field: str = "meter_number",
    min_amount: Decimal = Decimal("5.00"),
    max_amount: Decimal = Decimal("10000.00"),
    customer_sets_amount: bool = False,
    active: bool = True,
) -> BillerService:
    service = BillerService(
        biller_id=biller.id,
        public_id=public_id,
        name=name,
        identifier_field=identifier_field,
        min_amount=min_amount,
        max_amount=max_amount,
        customer_sets_amount=customer_sets_amount,
        active=active,
    )
    session.add(service)
    session.flush()
    return service


def seed_field(
    session: Session,
    service: BillerService,
    *,
    name: str = "meter_number",
    label: str = "Meter number",
    display_order: int = 1,
    is_required: bool = True,
    validation_pattern: str | None = r"^[0-9]{8}$",
) -> ServiceInputField:
    field = ServiceInputField(
        service_id=service.id,
        name=name,
        label=label,
        display_order=display_order,
        is_required=is_required,
        validation_pattern=validation_pattern,
    )
    session.add(field)
    session.flush()
    return field


def seed_catalog(
    session: Session,
    *,
    biller_active: bool = True,
    service_active: bool = True,
) -> dict[str, object]:
    biller = seed_biller(session, active=biller_active)
    service = seed_service(session, biller, active=service_active)
    field = seed_field(session, service)
    session.commit()
    return {
        "biller": biller,
        "service": service,
        "field": field,
        "biller_code": biller.code,
        "service_public_id": service.public_id,
        "field_id": field.id,
    }


def biller_payload(**overrides) -> dict[str, object]:
    payload = {
        "code": "ELECTROCO",
        "name": "ElectroCo",
        "category": "ELECTRICITY",
        "integration_style": "REST_SYNC",
    }
    payload.update(overrides)
    return payload


def service_payload(**overrides) -> dict[str, object]:
    payload = {
        "public_id": "electroco-prepaid",
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "min_amount": "5.00",
        "max_amount": "10000.00",
        "customer_sets_amount": False,
    }
    payload.update(overrides)
    return payload


def field_payload(**overrides) -> dict[str, object]:
    payload = {
        "name": "meter_number",
        "label": "Meter number",
        "display_order": 1,
        "is_required": True,
        "validation_pattern": r"^[0-9]{8}$",
    }
    payload.update(overrides)
    return payload
