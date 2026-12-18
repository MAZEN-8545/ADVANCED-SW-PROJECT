"""Idempotent demo Biller Catalog data for the local Docker Compose stack.

The seeded billers, services and identifier fields match the three mock billers in
``docker-compose.yml`` and ``config/billers.yaml`` so a clean checkout can inquire
and pay immediately. Production data is managed by admins through the Catalog API;
this module only creates missing demo rows and never edits existing configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.biller_catalog.errors import BillerNotFoundError, ServiceNotFoundError
from app.biller_catalog.models import (
    BillerCategory,
    IntegrationStyle,
    ServiceInputField,
)
from app.biller_catalog.service import CatalogService


@dataclass(frozen=True)
class DemoField:
    name: str
    label: str
    display_order: int
    validation_pattern: str | None = None


@dataclass(frozen=True)
class DemoService:
    public_id: str
    name: str
    identifier_field: str
    min_amount: Decimal
    max_amount: Decimal
    customer_sets_amount: bool
    field: DemoField


@dataclass(frozen=True)
class DemoBiller:
    code: str
    name: str
    category: BillerCategory
    integration_style: IntegrationStyle
    service: DemoService


DEMO_BILLERS: tuple[DemoBiller, ...] = (
    DemoBiller(
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
        integration_style=IntegrationStyle.REST_SYNC,
        service=DemoService(
            public_id="electroco-prepaid",
            name="ElectroCo Prepaid Electricity",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            customer_sets_amount=False,
            field=DemoField(
                name="meter_number",
                label="Meter number",
                display_order=1,
                validation_pattern=r"^\d{8}$",
            ),
        ),
    ),
    DemoBiller(
        code="AQUACO",
        name="AquaCo",
        category=BillerCategory.WATER,
        integration_style=IntegrationStyle.SOAP_XML,
        service=DemoService(
            public_id="aquaco-water",
            name="AquaCo Water Bill",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            customer_sets_amount=False,
            field=DemoField(
                name="meter_number",
                label="Water meter number",
                display_order=1,
                validation_pattern=r"^\d{8}$",
            ),
        ),
    ),
    DemoBiller(
        code="TOPUPNET",
        name="TopUpNet",
        category=BillerCategory.MOBILE,
        integration_style=IntegrationStyle.REST_ASYNC_CALLBACK,
        service=DemoService(
            public_id="topupnet-mobile",
            name="TopUpNet Mobile Recharge",
            identifier_field="phone_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            customer_sets_amount=True,
            field=DemoField(
                name="phone_number",
                label="Mobile phone number",
                display_order=1,
                validation_pattern=r"^01\d{9}$",
            ),
        ),
    ),
)


def seed_demo_catalog(session: Session) -> None:
    """Create any missing demo billers, services and required input fields.

    Uses ``CatalogService`` validation and caller-owned transactions without committing.
    Running this function repeatedly leaves the catalog unchanged after the first run.
    """
    catalog = CatalogService(session)
    for demo in DEMO_BILLERS:
        try:
            biller_id = catalog.biller_id_by_code(demo.code)
        except BillerNotFoundError:
            biller = catalog.create_biller(
                code=demo.code,
                name=demo.name,
                category=demo.category,
                integration_style=demo.integration_style,
            )
            biller_id = biller.id

        spec = demo.service
        try:
            service_id = catalog.service_id_by_public_id(spec.public_id)
        except ServiceNotFoundError:
            service = catalog.create_service(
                biller_id,
                public_id=spec.public_id,
                name=spec.name,
                identifier_field=spec.identifier_field,
                min_amount=spec.min_amount,
                max_amount=spec.max_amount,
                customer_sets_amount=spec.customer_sets_amount,
            )
            service_id = service.id

        existing_field = session.scalar(
            select(ServiceInputField.id).where(
                ServiceInputField.service_id == service_id,
                ServiceInputField.name == spec.field.name,
            )
        )
        if existing_field is None:
            catalog.add_input_field(
                service_id,
                name=spec.field.name,
                label=spec.field.label,
                display_order=spec.field.display_order,
                validation_pattern=spec.field.validation_pattern,
            )
