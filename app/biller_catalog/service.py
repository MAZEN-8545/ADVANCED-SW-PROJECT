"""Biller Catalog application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so admin edits and future audit rows can share one atomic commit.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from types import MappingProxyType
from typing import TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
    BillerInactiveError,
    BillerNotFoundError,
    CatalogError,
    InputFieldNameAlreadyExistsError,
    InputFieldNotFoundError,
    InvalidBillerCategoryError,
    InvalidBillerCodeError,
    InvalidBillerNameError,
    InvalidInputFieldDisplayOrderError,
    InvalidInputFieldLabelError,
    InvalidInputFieldNameError,
    InvalidInputFieldRequiredError,
    InvalidInputFieldValidationPatternError,
    InvalidIntegrationStyleError,
    InvalidServiceAmountError,
    InvalidServiceIdentifierFieldError,
    InvalidServiceNameError,
    InvalidServicePublicIdError,
    MissingInputFieldError,
    ServiceInactiveError,
    ServiceNotFoundError,
    ServicePublicIdAlreadyExistsError,
    UnknownInputFieldError,
)
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)
from app.payment_processing import PayableService, PaymentError
from app.shared.audit import record_audit

_CODE_MAX_LENGTH = 32
_NAME_MAX_LENGTH = 120
_PUBLIC_ID_MAX_LENGTH = 64
_IDENTIFIER_FIELD_MAX_LENGTH = 64
_INPUT_FIELD_NAME_MAX_LENGTH = 64
_INPUT_FIELD_LABEL_MAX_LENGTH = 120
_VALIDATION_PATTERN_MAX_LENGTH = 255

_AMOUNT_QUANTUM = Decimal("0.01")
_AMOUNT_MAX = Decimal("999999999999.99")

_EnumMember = TypeVar("_EnumMember", bound=StrEnum)


class _UnsetType:
    """Marker that distinguishes an omitted argument from an explicit None."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


_UNSET = _UnsetType()


@dataclass(frozen=True)
class InputFieldView:
    name: str
    label: str
    display_order: int
    is_required: bool
    validation_pattern: str | None


@dataclass(frozen=True)
class ServiceView:
    public_id: str
    name: str
    identifier_field: str
    min_amount: Decimal
    max_amount: Decimal
    customer_sets_amount: bool
    input_fields: tuple[InputFieldView, ...]


@dataclass(frozen=True)
class BillerView:
    code: str
    name: str
    category: BillerCategory
    services: tuple[ServiceView, ...]


@dataclass(frozen=True)
class ResolvedService:
    public_id: str
    name: str
    biller_code: str
    biller_name: str
    identifier_field: str
    customer_identifier: str
    customer_sets_amount: bool
    min_amount: Decimal
    max_amount: Decimal
    fields: Mapping[str, str]


@dataclass(frozen=True)
class CatalogAudit:
    """The authenticated actor attached to an administrative Catalog write."""

    actor_id: UUID
    actor_role: str


class CatalogService:
    """Catalog operations for one caller-owned session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_biller(
        self,
        *,
        code: str,
        name: str,
        category: BillerCategory,
        integration_style: IntegrationStyle | None = None,
        audit: CatalogAudit | None = None,
    ) -> Biller:
        """Create an active biller or raise a Catalog domain error.

        A code belongs to at most one biller. The pre-check gives the caller a stable
        error; the savepoint translates a concurrent unique violation without leaving
        the caller's transaction unusable.
        """
        code = _biller_code(code)
        name = _biller_name(name)
        category = _biller_category(category)
        integration_style = _integration_style(integration_style)

        if self._biller_id_for_code(code) is not None:
            raise BillerCodeAlreadyExistsError("biller code already registered")

        biller = Biller(
            code=code,
            name=name,
            category=category,
            integration_style=integration_style,
        )
        try:
            with self._session.begin_nested():
                self._session.add(biller)
                self._session.flush()
        except IntegrityError as error:
            if self._biller_id_for_code(code) is not None:
                raise BillerCodeAlreadyExistsError("biller code already registered") from error
            raise

        _record_audit(
            self._session,
            audit,
            action="BILLER_CREATED",
            object_type="biller",
            object_id=biller.id,
            details=_biller_audit_details(biller),
        )
        return biller

    def update_biller(
        self,
        biller_id: UUID,
        *,
        name: str | None = None,
        category: BillerCategory | None = None,
        integration_style: IntegrationStyle | None | _UnsetType = _UNSET,
        audit: CatalogAudit | None = None,
    ) -> Biller:
        """Update editable biller fields; the code never changes.

        Omitted arguments keep their stored value. An explicit
        ``integration_style=None`` clears it, which is why the sentinel exists.
        """
        biller = self._require_biller(biller_id)

        new_name = _biller_name(name) if name is not None else biller.name
        new_category = _biller_category(category) if category is not None else biller.category
        style_supplied = integration_style is not _UNSET
        new_style = (
            _integration_style(integration_style) if style_supplied else biller.integration_style
        )

        if (
            new_name == biller.name
            and new_category == biller.category
            and new_style == biller.integration_style
        ):
            return biller

        biller.name = new_name
        biller.category = new_category
        biller.integration_style = new_style

        biller.updated_at = datetime.now(UTC)
        self._session.flush()
        _record_audit(
            self._session,
            audit,
            action="BILLER_UPDATED",
            object_type="biller",
            object_id=biller.id,
            details=_biller_audit_details(biller),
        )
        return biller

    def set_biller_active(
        self,
        biller_id: UUID,
        is_active: bool,
        *,
        audit: CatalogAudit | None = None,
    ) -> Biller:
        """Enable or disable a biller without changing its services."""
        biller = self._require_biller(biller_id)

        if biller.active is not is_active:
            biller.active = is_active
            biller.updated_at = datetime.now(UTC)
            self._session.flush()
            _record_audit(
                self._session,
                audit,
                action="BILLER_ACTIVATED" if is_active else "BILLER_DEACTIVATED",
                object_type="biller",
                object_id=biller.id,
                details={"code": biller.code, "active": is_active},
            )

        return biller

    def create_service(
        self,
        biller_id: UUID,
        *,
        public_id: str,
        name: str,
        identifier_field: str,
        min_amount: Decimal,
        max_amount: Decimal,
        customer_sets_amount: bool = False,
        audit: CatalogAudit | None = None,
    ) -> BillerService:
        """Create an active service under an existing biller.

        The pre-check gives the caller a stable error; the savepoint translates a
        concurrent unique violation without leaving the caller's transaction unusable.
        """
        self._require_biller(biller_id)

        public_id = _service_public_id(public_id)
        name = _service_name(name)
        identifier_field = _identifier_field(identifier_field)
        min_amount = _service_amount(min_amount, "minimum amount")
        max_amount = _service_amount(max_amount, "maximum amount")
        _validate_amount_range(min_amount, max_amount)

        if self._service_id_for_public_id(public_id) is not None:
            raise ServicePublicIdAlreadyExistsError("service public id already registered")

        service = BillerService(
            biller_id=biller_id,
            public_id=public_id,
            name=name,
            identifier_field=identifier_field,
            customer_sets_amount=customer_sets_amount,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        try:
            with self._session.begin_nested():
                self._session.add(service)
                self._session.flush()
        except IntegrityError as error:
            if self._service_id_for_public_id(public_id) is not None:
                raise ServicePublicIdAlreadyExistsError(
                    "service public id already registered"
                ) from error
            raise

        _record_audit(
            self._session,
            audit,
            action="SERVICE_CREATED",
            object_type="biller_service",
            object_id=service.id,
            details=_service_audit_details(service),
        )
        return service

    def update_service(
        self,
        service_id: UUID,
        *,
        name: str | None = None,
        identifier_field: str | None = None,
        min_amount: Decimal | None = None,
        max_amount: Decimal | None = None,
        customer_sets_amount: bool | _UnsetType = _UNSET,
        audit: CatalogAudit | None = None,
    ) -> BillerService:
        """Update editable service fields; public id and biller never change.

        Every supplied value is validated before any assignment, so a caller that
        catches a validation error cannot commit a partial update.
        """
        service = self._require_service(service_id)

        new_name = _service_name(name) if name is not None else service.name
        new_identifier_field = (
            _identifier_field(identifier_field)
            if identifier_field is not None
            else service.identifier_field
        )
        new_min_amount = (
            _service_amount(min_amount, "minimum amount")
            if min_amount is not None
            else service.min_amount
        )
        new_max_amount = (
            _service_amount(max_amount, "maximum amount")
            if max_amount is not None
            else service.max_amount
        )
        customer_sets_supplied = customer_sets_amount is not _UNSET
        new_customer_sets_amount = (
            customer_sets_amount if customer_sets_supplied else service.customer_sets_amount
        )

        _validate_amount_range(new_min_amount, new_max_amount)

        if new_identifier_field != service.identifier_field:
            target = self._input_field_for_name(service.id, new_identifier_field)
            if target is None or not target.is_required:
                raise InvalidServiceIdentifierFieldError(
                    "identifier field must name a required input field"
                )

        if (
            new_name == service.name
            and new_identifier_field == service.identifier_field
            and new_min_amount == service.min_amount
            and new_max_amount == service.max_amount
            and new_customer_sets_amount == service.customer_sets_amount
        ):
            return service

        service.name = new_name
        service.identifier_field = new_identifier_field
        service.min_amount = new_min_amount
        service.max_amount = new_max_amount
        service.customer_sets_amount = new_customer_sets_amount

        service.updated_at = datetime.now(UTC)
        self._session.flush()
        _record_audit(
            self._session,
            audit,
            action="SERVICE_UPDATED",
            object_type="biller_service",
            object_id=service.id,
            details=_service_audit_details(service),
        )
        return service

    def set_service_active(
        self,
        service_id: UUID,
        is_active: bool,
        *,
        audit: CatalogAudit | None = None,
    ) -> BillerService:
        """Enable or disable a service without touching its biller or siblings."""
        service = self._require_service(service_id)

        if service.active is not is_active:
            service.active = is_active
            service.updated_at = datetime.now(UTC)
            self._session.flush()
            _record_audit(
                self._session,
                audit,
                action="SERVICE_ACTIVATED" if is_active else "SERVICE_DEACTIVATED",
                object_type="biller_service",
                object_id=service.id,
                details={"public_id": service.public_id, "active": is_active},
            )

        return service

    def add_input_field(
        self,
        service_id: UUID,
        *,
        name: str,
        label: str,
        display_order: int = 0,
        is_required: bool = True,
        validation_pattern: str | None = None,
        audit: CatalogAudit | None = None,
    ) -> ServiceInputField:
        """Add an input field to an existing service.

        The pre-check gives the caller a stable error; the savepoint translates a
        concurrent unique violation without leaving the caller's transaction unusable.
        """
        service = self._require_service(service_id)

        name = _input_field_name(name)
        label = _input_field_label(label)
        display_order = _display_order(display_order)
        is_required = _input_field_required(is_required)
        validation_pattern = _validation_pattern(validation_pattern)

        duplicate_error = "input field name already registered"
        if self._input_field_id_for_name(service_id, name) is not None:
            raise InputFieldNameAlreadyExistsError(duplicate_error)

        if name == service.identifier_field and not is_required:
            raise InvalidServiceIdentifierFieldError("identifier field must be required")

        field = ServiceInputField(
            service_id=service_id,
            name=name,
            label=label,
            display_order=display_order,
            is_required=is_required,
            validation_pattern=validation_pattern,
        )
        try:
            with self._session.begin_nested():
                self._session.add(field)
                self._session.flush()
        except IntegrityError as error:
            if self._input_field_id_for_name(service_id, name) is not None:
                raise InputFieldNameAlreadyExistsError(duplicate_error) from error
            raise

        _record_audit(
            self._session,
            audit,
            action="INPUT_FIELD_ADDED",
            object_type="service_input_field",
            object_id=field.id,
            details=_input_field_audit_details(field),
        )
        return field

    def update_input_field(
        self,
        field_id: UUID,
        *,
        name: str | _UnsetType = _UNSET,
        label: str | _UnsetType = _UNSET,
        display_order: int | _UnsetType = _UNSET,
        is_required: bool | _UnsetType = _UNSET,
        validation_pattern: str | None | _UnsetType = _UNSET,
        audit: CatalogAudit | None = None,
    ) -> ServiceInputField:
        """Update editable input field values, preserving omitted ones.

        Every supplied value is validated before assignment. The savepoint is entered
        before assignment, so a uniqueness race rolls back both the database row and
        the in-memory field state before the error is translated.
        """
        field = self._require_input_field(field_id)

        new_name = _input_field_name(name) if name is not _UNSET else None
        new_label = _input_field_label(label) if label is not _UNSET else None
        new_display_order = _display_order(display_order) if display_order is not _UNSET else None
        new_is_required = _input_field_required(is_required) if is_required is not _UNSET else None
        new_validation_pattern = (
            _validation_pattern(validation_pattern) if validation_pattern is not _UNSET else None
        )

        effective_name = new_name if new_name is not None else field.name
        effective_label = new_label if new_label is not None else field.label
        effective_display_order = (
            new_display_order if new_display_order is not None else field.display_order
        )
        effective_is_required = (
            new_is_required if new_is_required is not None else field.is_required
        )
        effective_validation_pattern = (
            new_validation_pattern if validation_pattern is not _UNSET else field.validation_pattern
        )

        if (
            effective_name == field.name
            and effective_label == field.label
            and effective_display_order == field.display_order
            and effective_is_required == field.is_required
            and effective_validation_pattern == field.validation_pattern
        ):
            return field

        service = self._require_service(field.service_id)

        if field.name == service.identifier_field and effective_name != service.identifier_field:
            raise InvalidServiceIdentifierFieldError("identifier field cannot be renamed")

        duplicate_error = "input field name already registered"

        other_field_id = self._input_field_id_for_name(field.service_id, effective_name)
        if other_field_id is not None and other_field_id != field.id:
            raise InputFieldNameAlreadyExistsError(duplicate_error)

        if effective_name == service.identifier_field and not effective_is_required:
            raise InvalidServiceIdentifierFieldError("identifier field must be required")

        try:
            with self._session.begin_nested():
                field.name = effective_name
                field.label = effective_label
                field.display_order = effective_display_order
                field.is_required = effective_is_required
                field.validation_pattern = effective_validation_pattern
                self._session.flush()
        except IntegrityError as error:
            duplicate_id = self._input_field_id_for_name(field.service_id, effective_name)
            if duplicate_id is not None and duplicate_id != field.id:
                raise InputFieldNameAlreadyExistsError(duplicate_error) from error
            raise

        _record_audit(
            self._session,
            audit,
            action="INPUT_FIELD_UPDATED",
            object_type="service_input_field",
            object_id=field.id,
            details=_input_field_audit_details(field),
        )
        return field

    def remove_input_field(
        self,
        field_id: UUID,
        *,
        audit: CatalogAudit | None = None,
    ) -> ServiceInputField:
        """Permanently remove an input field from its service.

        The caller owns the transaction: a later rollback restores the row. Nothing
        references service input fields, so no dependent rows are affected.
        """
        field = self._require_input_field(field_id)
        service = self._require_service(field.service_id)
        if field.name == service.identifier_field:
            raise InvalidServiceIdentifierFieldError("identifier field cannot be removed")

        details = _input_field_audit_details(field)
        self._session.delete(field)
        self._session.flush()
        _record_audit(
            self._session,
            audit,
            action="INPUT_FIELD_REMOVED",
            object_type="service_input_field",
            object_id=field_id,
            details=details,
        )
        return field

    def list_active_billers(self) -> tuple[BillerView, ...]:
        """Return the public catalog of active billers and payable active services.

        Active services are included only when a required input field matches their
        configured identifier field.
        """
        rows = self._session.execute(
            select(Biller, BillerService)
            .outerjoin(
                BillerService,
                (BillerService.biller_id == Biller.id) & (BillerService.active.is_(True)),
            )
            .where(Biller.active.is_(True))
            .order_by(Biller.code, BillerService.public_id)
        ).all()

        service_ids = [service.id for _, service in rows if service is not None]
        fields_by_service: dict[UUID, list[InputFieldView]] = {
            service_id: [] for service_id in service_ids
        }
        required_names_by_service: dict[UUID, set[str]] = {
            service_id: set() for service_id in service_ids
        }
        if service_ids:
            fields = self._session.scalars(
                select(ServiceInputField)
                .where(ServiceInputField.service_id.in_(service_ids))
                .order_by(ServiceInputField.display_order, ServiceInputField.name)
            )
            for field in fields:
                fields_by_service[field.service_id].append(
                    InputFieldView(
                        name=field.name,
                        label=field.label,
                        display_order=field.display_order,
                        is_required=field.is_required,
                        validation_pattern=field.validation_pattern,
                    )
                )
                if field.is_required:
                    required_names_by_service[field.service_id].add(field.name)

        billers: dict[UUID, Biller] = {}
        services: dict[UUID, list[ServiceView]] = {}
        for biller, service in rows:
            billers[biller.id] = biller
            biller_services = services.setdefault(biller.id, [])
            if (
                service is not None
                and service.identifier_field in required_names_by_service[service.id]
            ):
                biller_services.append(
                    ServiceView(
                        public_id=service.public_id,
                        name=service.name,
                        identifier_field=service.identifier_field,
                        min_amount=service.min_amount,
                        max_amount=service.max_amount,
                        customer_sets_amount=service.customer_sets_amount,
                        input_fields=tuple(fields_by_service[service.id]),
                    )
                )

        return tuple(
            BillerView(
                code=biller.code,
                name=biller.name,
                category=biller.category,
                services=tuple(services[biller.id]),
            )
            for biller in billers.values()
        )

    def resolve_service(self, public_id: str, fields: Mapping[str, str]) -> ResolvedService:
        """Resolve a payable service by public id and validate its customer inputs."""
        row = self._session.execute(
            select(BillerService, Biller)
            .join(Biller, Biller.id == BillerService.biller_id)
            .where(BillerService.public_id == public_id)
        ).one_or_none()
        if row is None:
            raise ServiceNotFoundError("service not found")

        service, biller = row
        if not biller.active:
            raise BillerInactiveError("biller is inactive")
        if not service.active:
            raise ServiceInactiveError("service is inactive")

        definitions = self._session.scalars(
            select(ServiceInputField)
            .where(ServiceInputField.service_id == service.id)
            .order_by(ServiceInputField.display_order, ServiceInputField.name)
        ).all()

        identifier_definition = next(
            (
                definition
                for definition in definitions
                if definition.name == service.identifier_field
            ),
            None,
        )
        if identifier_definition is None or not identifier_definition.is_required:
            raise InvalidServiceIdentifierFieldError(
                "identifier field must have a required input field definition"
            )

        known_names = {definition.name for definition in definitions}
        unknown_names = sorted(name for name in fields if name not in known_names)
        if unknown_names:
            raise UnknownInputFieldError(f"unknown input field: {unknown_names[0]}")

        validated: dict[str, str] = {}
        for definition in definitions:
            value = (fields.get(definition.name) or "").strip()
            if not value:
                if definition.is_required:
                    raise MissingInputFieldError(f"{definition.name} is required")
                continue
            validated[definition.name] = value

        identifier_value = (fields.get(service.identifier_field) or "").strip()
        if not identifier_value:
            raise MissingInputFieldError(f"{service.identifier_field} is required")
        validated[service.identifier_field] = identifier_value

        return ResolvedService(
            public_id=service.public_id,
            name=service.name,
            biller_code=biller.code,
            biller_name=biller.name,
            identifier_field=service.identifier_field,
            customer_identifier=validated[service.identifier_field],
            customer_sets_amount=service.customer_sets_amount,
            min_amount=service.min_amount,
            max_amount=service.max_amount,
            fields=MappingProxyType(validated),
        )

    def resolve_payable(self, service_id: str, fields: Mapping[str, str]) -> PayableService:
        """Adapt a resolved service to the Payment Processing contract."""
        try:
            resolved = self.resolve_service(service_id, fields)
        except (BillerInactiveError, ServiceInactiveError) as error:
            raise PaymentError(409, "biller unavailable") from error
        except ServiceNotFoundError as error:
            raise PaymentError(404, "service not found") from error
        except (
            InvalidServiceIdentifierFieldError,
            MissingInputFieldError,
            UnknownInputFieldError,
        ) as error:
            raise PaymentError(422, str(error)) from error

        return PayableService(
            service_id=resolved.public_id,
            biller_code=resolved.biller_code,
            customer_identifier=resolved.customer_identifier,
            customer_sets_amount=resolved.customer_sets_amount,
        )

    def _require_biller(self, biller_id: UUID) -> Biller:
        biller = self._session.get(Biller, biller_id)
        if biller is None:
            raise BillerNotFoundError("biller not found")
        return biller

    def _require_service(self, service_id: UUID) -> BillerService:
        service = self._session.get(BillerService, service_id)
        if service is None:
            raise ServiceNotFoundError("service not found")
        return service

    def _require_input_field(self, field_id: UUID) -> ServiceInputField:
        field = self._session.get(ServiceInputField, field_id)
        if field is None:
            raise InputFieldNotFoundError("input field not found")
        return field

    def _biller_id_for_code(self, code: str) -> UUID | None:
        return self._session.scalar(select(Biller.id).where(Biller.code == code))

    def _service_id_for_public_id(self, public_id: str) -> UUID | None:
        return self._session.scalar(
            select(BillerService.id).where(BillerService.public_id == public_id)
        )

    def biller_id_by_code(self, code: str) -> UUID:
        """Resolve a biller code to its id for HTTP path parameters."""
        biller_id = self._biller_id_for_code(code)
        if biller_id is None:
            raise BillerNotFoundError("biller not found")
        return biller_id

    def service_id_by_public_id(self, public_id: str) -> UUID:
        """Resolve a public service id to its internal id for HTTP path parameters."""
        service_id = self._service_id_for_public_id(public_id)
        if service_id is None:
            raise ServiceNotFoundError("service not found")
        return service_id

    def _input_field_id_for_name(self, service_id: UUID, name: str) -> UUID | None:
        return self._session.scalar(
            select(ServiceInputField.id).where(
                ServiceInputField.service_id == service_id,
                ServiceInputField.name == name,
            )
        )

    def _input_field_for_name(self, service_id: UUID, name: str) -> ServiceInputField | None:
        return self._session.scalar(
            select(ServiceInputField).where(
                ServiceInputField.service_id == service_id,
                ServiceInputField.name == name,
            )
        )


def _bounded_text(
    value: object,
    *,
    max_length: int,
    error_type: type[CatalogError],
    label: str,
) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(text) <= max_length:
        raise error_type(f"{label} must be 1-{max_length} characters")
    return text


def _biller_code(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_CODE_MAX_LENGTH,
        error_type=InvalidBillerCodeError,
        label="biller code",
    )


def _biller_name(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_NAME_MAX_LENGTH,
        error_type=InvalidBillerNameError,
        label="biller name",
    )


def _biller_category(value: BillerCategory) -> BillerCategory:
    return _enum_member(value, BillerCategory, InvalidBillerCategoryError, "biller category")


def _integration_style(value: IntegrationStyle | None) -> IntegrationStyle | None:
    if value is None:
        return None
    return _enum_member(value, IntegrationStyle, InvalidIntegrationStyleError, "integration style")


def _enum_member(
    value: object,
    enum_class: type[_EnumMember],
    error_type: type[CatalogError],
    label: str,
) -> _EnumMember:
    if not isinstance(value, enum_class):
        raise error_type(f"invalid {label}")
    return value


def _service_public_id(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_PUBLIC_ID_MAX_LENGTH,
        error_type=InvalidServicePublicIdError,
        label="service public id",
    )


def _service_name(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_NAME_MAX_LENGTH,
        error_type=InvalidServiceNameError,
        label="service name",
    )


def _identifier_field(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_IDENTIFIER_FIELD_MAX_LENGTH,
        error_type=InvalidServiceIdentifierFieldError,
        label="identifier field",
    )


def _input_field_name(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_INPUT_FIELD_NAME_MAX_LENGTH,
        error_type=InvalidInputFieldNameError,
        label="input field name",
    )


def _input_field_label(value: str) -> str:
    return _bounded_text(
        value,
        max_length=_INPUT_FIELD_LABEL_MAX_LENGTH,
        error_type=InvalidInputFieldLabelError,
        label="input field label",
    )


def _display_order(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidInputFieldDisplayOrderError("display order must be a non-negative integer")
    return value


def _input_field_required(value: bool) -> bool:
    if not isinstance(value, bool):
        raise InvalidInputFieldRequiredError("is_required must be a boolean")
    return value


def _validation_pattern(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(text) <= _VALIDATION_PATTERN_MAX_LENGTH:
        raise InvalidInputFieldValidationPatternError(
            f"validation pattern must be 1-{_VALIDATION_PATTERN_MAX_LENGTH} characters"
        )
    return text


def _record_audit(
    session: Session,
    audit: CatalogAudit | None,
    *,
    action: str,
    object_type: str,
    object_id: UUID,
    details: dict[str, object],
) -> None:
    """Append the administrative audit row inside the caller-owned transaction."""
    if audit is None:
        return
    record_audit(
        session,
        actor_id=audit.actor_id,
        actor_role=audit.actor_role,
        action=action,
        object_type=object_type,
        object_id=object_id,
        details=details,
    )


def _biller_audit_details(biller: Biller) -> dict[str, object]:
    return {
        "code": biller.code,
        "name": biller.name,
        "category": biller.category.value,
        "integration_style": (
            biller.integration_style.value if biller.integration_style is not None else None
        ),
        "active": biller.active,
    }


def _service_audit_details(service: BillerService) -> dict[str, object]:
    return {
        "public_id": service.public_id,
        "name": service.name,
        "identifier_field": service.identifier_field,
        "min_amount": str(service.min_amount),
        "max_amount": str(service.max_amount),
        "customer_sets_amount": service.customer_sets_amount,
        "active": service.active,
    }


def _input_field_audit_details(field: ServiceInputField) -> dict[str, object]:
    return {
        "name": field.name,
        "label": field.label,
        "display_order": field.display_order,
        "is_required": field.is_required,
        "validation_pattern": field.validation_pattern,
    }


def _service_amount(value: Decimal, label: str) -> Decimal:
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise InvalidServiceAmountError(f"{label} must be a decimal amount") from None
    if not amount.is_finite():
        raise InvalidServiceAmountError(f"{label} must be finite")
    if abs(amount) > _AMOUNT_MAX:
        raise InvalidServiceAmountError(f"{label} must fit in 14 digits with 2 decimal places")
    scale_error = f"{label} must have at most 2 decimal places"
    try:
        quantized = amount.quantize(_AMOUNT_QUANTUM)
    except InvalidOperation:
        raise InvalidServiceAmountError(scale_error) from None
    if amount != quantized:
        raise InvalidServiceAmountError(scale_error)
    return amount


def _validate_amount_range(min_amount: Decimal, max_amount: Decimal) -> None:
    if min_amount <= 0:
        raise InvalidServiceAmountError("minimum amount must be greater than zero")
    if max_amount < min_amount:
        raise InvalidServiceAmountError("maximum amount cannot be below the minimum amount")
