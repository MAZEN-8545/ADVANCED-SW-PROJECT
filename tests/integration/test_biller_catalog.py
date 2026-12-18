"""PostgreSQL integration checks for the Biller Catalog (US-08, US-09, US-10).

SQLite unit tests cover catalog behavior. These tests run only against a dedicated
disposable PostgreSQL test database configured through ``PAYLINK_TEST_DATABASE_URL``
and isolate every scenario in a random schema.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
    InvalidServiceIdentifierFieldError,
    ServicePublicIdAlreadyExistsError,
)
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)
from app.biller_catalog.service import CatalogAudit, CatalogService
from app.shared.audit import AuditEntry
from app.shared.db import Base


@pytest.fixture
def catalog_postgres_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run Biller Catalog PostgreSQL tests")

    schema = f"catalog_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    tables = [
        Biller.__table__,
        BillerService.__table__,
        ServiceInputField.__table__,
        AuditEntry.__table__,
    ]
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine, tables=tables)
        yield sessions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _biller_kwargs(**overrides):
    values = {
        "code": "ELECTROCO",
        "name": "ElectroCo",
        "category": BillerCategory.ELECTRICITY,
        "integration_style": IntegrationStyle.REST_SYNC,
    }
    values.update(overrides)
    return values


def _service_kwargs(**overrides):
    values = {
        "public_id": "electroco-prepaid",
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "min_amount": Decimal("5.00"),
        "max_amount": Decimal("10000.00"),
    }
    values.update(overrides)
    return values


def test_migration_shape_uses_named_catalog_constraints_and_numeric_money(catalog_postgres_env):
    """ORM metadata mirrors migration 0007's named constraints and NUMERIC(14,2)."""
    sessions = catalog_postgres_env
    with sessions.begin() as session:
        service = CatalogService(session)
        biller = service.create_biller(**_biller_kwargs())
        service.create_service(
            biller.id,
            **_service_kwargs(min_amount=Decimal("5.50"), max_amount=Decimal("1234.56")),
        )

    with sessions() as session:
        columns = {
            row.column_name: (row.numeric_precision, row.numeric_scale)
            for row in session.execute(
                text(
                    """
                    SELECT column_name, numeric_precision, numeric_scale
                    FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'biller_services'
                      AND column_name IN ('min_amount', 'max_amount')
                    """
                )
            )
        }
        assert columns == {"min_amount": (14, 2), "max_amount": (14, 2)}

        constraint_names = set(
            session.scalars(
                text(
                    """
                    SELECT conname
                    FROM pg_constraint
                    WHERE connamespace = current_schema()::regnamespace
                    """
                )
            )
        )
        assert {
            "uq_billers_code",
            "uq_biller_services_public_id",
            "fk_biller_services_biller_id",
            "ck_biller_services_min_amount_positive",
            "ck_biller_services_max_amount_not_below_min",
            "uq_service_input_fields_service_id_name",
            "fk_service_input_fields_service_id",
            "ck_service_input_fields_display_order_non_negative",
        } <= constraint_names

        index_names = set(
            session.scalars(
                text(
                    """
                    SELECT indexname
                    FROM pg_indexes
                    WHERE schemaname = current_schema()
                      AND tablename = 'biller_services'
                    """
                )
            )
        )
        assert "ix_biller_services_biller_id" in index_names

        service = session.scalar(select(BillerService))
        assert service is not None
        assert service.min_amount == Decimal("5.50")
        assert service.max_amount == Decimal("1234.56")


def test_postgres_enforces_catalog_unique_and_check_constraints(catalog_postgres_env):
    sessions = catalog_postgres_env
    with sessions.begin() as session:
        service = CatalogService(session)
        biller = service.create_biller(**_biller_kwargs())
        offering = service.create_service(biller.id, **_service_kwargs())
        service.add_input_field(
            offering.id,
            name="meter_number",
            label="Meter number",
            display_order=1,
        )
        biller_id = biller.id
        service_id = offering.id

    duplicate_biller = Biller(**_biller_kwargs())
    with sessions() as session:
        session.add(duplicate_biller)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

    duplicate_service = BillerService(
        biller_id=biller_id,
        **_service_kwargs(name="Duplicate public id"),
    )
    with sessions() as session:
        session.add(duplicate_service)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

    for invalid_amounts in (
        {"min_amount": Decimal("0.00"), "max_amount": Decimal("100.00")},
        {"min_amount": Decimal("100.00"), "max_amount": Decimal("99.99")},
    ):
        invalid_service = BillerService(
            biller_id=biller_id,
            **_service_kwargs(
                public_id=f"invalid-{uuid4().hex}",
                **invalid_amounts,
            ),
        )
        with sessions() as session:
            session.add(invalid_service)
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()

    duplicate_field = ServiceInputField(
        service_id=service_id,
        name="meter_number",
        label="Meter again",
        display_order=2,
    )
    with sessions() as session:
        session.add(duplicate_field)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

    negative_order = ServiceInputField(
        service_id=service_id,
        name="nickname",
        label="Nickname",
        display_order=-1,
    )
    with sessions() as session:
        session.add(negative_order)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 1
        assert session.scalar(select(func.count()).select_from(BillerService)) == 1
        assert session.scalar(select(func.count()).select_from(ServiceInputField)) == 1


def test_service_public_id_is_unique_across_billers_on_postgres(catalog_postgres_env):
    sessions = catalog_postgres_env
    with sessions.begin() as session:
        service = CatalogService(session)
        first = service.create_biller(**_biller_kwargs())
        second = service.create_biller(
            **_biller_kwargs(
                code="AQUACO",
                name="AquaCo",
                category=BillerCategory.WATER,
            )
        )
        service.create_service(first.id, **_service_kwargs(public_id="shared-service"))

        with pytest.raises(ServicePublicIdAlreadyExistsError):
            service.create_service(
                second.id,
                **_service_kwargs(public_id="shared-service", name="Duplicate"),
            )

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(BillerService)) == 1


def test_identifier_field_invariant_and_resolution_round_trip_on_postgres(
    catalog_postgres_env,
):
    sessions = catalog_postgres_env
    with sessions.begin() as session:
        service = CatalogService(session)
        biller = service.create_biller(**_biller_kwargs())
        offering = service.create_service(biller.id, **_service_kwargs())

        assert service.list_active_billers()[0].services == ()
        with pytest.raises(InvalidServiceIdentifierFieldError):
            service.resolve_service("electroco-prepaid", {"meter_number": "12345"})

        meter_field = service.add_input_field(
            offering.id,
            name="meter_number",
            label="Meter number",
            display_order=1,
        )
        service.add_input_field(
            offering.id,
            name="nickname",
            label="Nickname",
            display_order=2,
            is_required=False,
        )

        listed = service.list_active_billers()
        assert [(view.public_id, view.identifier_field) for view in listed[0].services] == [
            ("electroco-prepaid", "meter_number")
        ]

        with pytest.raises(InvalidServiceIdentifierFieldError):
            service.remove_input_field(meter_field.id)
        with pytest.raises(InvalidServiceIdentifierFieldError):
            service.update_input_field(meter_field.id, name="account_number")
        with pytest.raises(InvalidServiceIdentifierFieldError):
            service.update_input_field(meter_field.id, is_required=False)
        with pytest.raises(InvalidServiceIdentifierFieldError):
            service.update_service(offering.id, identifier_field="account_number")

        account_field = service.add_input_field(
            offering.id,
            name="account_number",
            label="Account number",
            display_order=3,
        )
        service.update_service(offering.id, identifier_field="account_number")
        resolved = service.resolve_service(
            "electroco-prepaid",
            {
                "meter_number": "M-1",
                "account_number": " A-1 ",
            },
        )
        payable = service.resolve_payable(
            "electroco-prepaid",
            {
                "meter_number": "M-1",
                "account_number": " A-1 ",
            },
        )

        assert resolved.identifier_field == "account_number"
        assert resolved.customer_identifier == "A-1"
        assert payable.service_id == "electroco-prepaid"
        assert payable.biller_code == "ELECTROCO"
        assert payable.customer_identifier == "A-1"

        # The old identifier field becomes removable once it is no longer configured.
        service.remove_input_field(meter_field.id)
        assert account_field.id is not None

    with sessions() as session:
        stored_service = session.scalar(select(BillerService))
        assert stored_service is not None
        assert stored_service.identifier_field == "account_number"
        field_names = session.scalars(
            select(ServiceInputField.name).order_by(ServiceInputField.display_order)
        ).all()
        assert field_names == ["nickname", "account_number"]
        assert (
            CatalogService(session).list_active_billers()[0].services[0].identifier_field
            == "account_number"
        )


def test_concurrent_duplicate_biller_race_keeps_loser_session_usable(catalog_postgres_env):
    sessions = catalog_postgres_env
    winner_actor = uuid4()
    loser_actor = uuid4()
    loser_flush_started = Event()

    def before_flush(session, _flush_context, _instances):
        if session.info.get("race_loser"):
            loser_flush_started.set()

    event.listen(Session, "before_flush", before_flush)
    try:
        with sessions() as winner:
            CatalogService(winner).create_biller(
                **_biller_kwargs(),
                audit=CatalogAudit(actor_id=winner_actor, actor_role="admin"),
            )

            def loser_attempt():
                with sessions() as loser:
                    loser.info["race_loser"] = True
                    service = CatalogService(loser)
                    try:
                        service.create_biller(
                            **_biller_kwargs(),
                            audit=CatalogAudit(actor_id=loser_actor, actor_role="admin"),
                        )
                    except BillerCodeAlreadyExistsError:
                        replacement = service.create_biller(
                            **_biller_kwargs(
                                code="AQUACO",
                                name="AquaCo",
                                category=BillerCategory.WATER,
                            ),
                            audit=CatalogAudit(actor_id=loser_actor, actor_role="admin"),
                        )
                        loser.commit()
                        return "duplicate-recovered", str(replacement.id)
                    loser.commit()
                    return "unexpected-success", None

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(loser_attempt)
                assert loser_flush_started.wait(timeout=10)
                winner.commit()
                outcome = future.result(timeout=10)
    finally:
        event.remove(Session, "before_flush", before_flush)

    assert outcome[0] == "duplicate-recovered"
    with sessions() as session:
        codes = session.scalars(select(Biller.code).order_by(Biller.code)).all()
        assert codes == ["AQUACO", "ELECTROCO"]
        audits = session.scalars(
            select(AuditEntry).where(AuditEntry.action == "BILLER_CREATED").order_by(AuditEntry.id)
        ).all()
        assert len(audits) == 2
        assert {audit.actor_id for audit in audits} == {winner_actor, loser_actor}
        assert {audit.details["code"] for audit in audits} == {"AQUACO", "ELECTROCO"}


def test_catalog_write_and_audit_commit_together_on_postgres(catalog_postgres_env):
    sessions = catalog_postgres_env
    actor = uuid4()
    with sessions.begin() as session:
        biller = CatalogService(session).create_biller(
            **_biller_kwargs(),
            audit=CatalogAudit(actor_id=actor, actor_role="admin"),
        )
        biller_id = biller.id

    with sessions() as session:
        assert session.get(Biller, biller_id) is not None
        (entry,) = session.scalars(select(AuditEntry)).all()
        assert entry.action == "BILLER_CREATED"
        assert entry.actor_id == actor
        assert entry.actor_role == "admin"
        assert entry.object_id == str(biller_id)
        assert entry.details["code"] == "ELECTROCO"


def test_catalog_write_rolls_back_when_audit_fails_on_postgres(
    catalog_postgres_env,
    monkeypatch,
):
    sessions = catalog_postgres_env

    def explode(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.biller_catalog.service.record_audit", explode)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        with sessions.begin() as session:
            CatalogService(session).create_biller(
                **_biller_kwargs(),
                audit=CatalogAudit(actor_id=uuid4(), actor_role="admin"),
            )

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 0
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 0
