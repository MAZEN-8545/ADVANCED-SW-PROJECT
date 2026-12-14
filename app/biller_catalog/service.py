"""Biller Catalog application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so admin edits and future audit rows can share one atomic commit.
"""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
    BillerNotFoundError,
    CatalogError,
    InputFieldNameAlreadyExistsError,
    InvalidBillerCategoryError,
    InvalidBillerCodeError,
    InvalidBillerNameError,
    InvalidInputFieldDisplayOrderError,
    InvalidInputFieldLabelError,
    InvalidInputFieldNameError,
    InvalidInputFieldRequiredError,
    InvalidIntegrationStyleError,
    InvalidServiceAmountError,
    InvalidServiceIdentifierFieldError,
    InvalidServiceNameError,
    InvalidServicePublicIdError,
    ServiceNotFoundError,
    ServicePublicIdAlreadyExistsError,
)
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)

_CODE_MAX_LENGTH = 32
_NAME_MAX_LENGTH = 120
_PUBLIC_ID_MAX_LENGTH = 64
_IDENTIFIER_FIELD_MAX_LENGTH = 64
_INPUT_FIELD_NAME_MAX_LENGTH = 64
_INPUT_FIELD_LABEL_MAX_LENGTH = 120

_AMOUNT_QUANTUM = Decimal("0.01")
_AMOUNT_MAX = Decimal("999999999999.99")

_EnumMember = TypeVar("_EnumMember", bound=StrEnum)


class _UnsetType:
    """Marker that distinguishes an omitted argument from an explicit None."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


_UNSET = _UnsetType()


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

        return biller

    def update_biller(
        self,
        biller_id: UUID,
        *,
        name: str | None = None,
        category: BillerCategory | None = None,
        integration_style: IntegrationStyle | None | _UnsetType = _UNSET,
    ) -> Biller:
        """Update editable biller fields; the code never changes.

        Omitted arguments keep their stored value. An explicit
        ``integration_style=None`` clears it, which is why the sentinel exists.
        """
        biller = self._require_biller(biller_id)

        new_name = _biller_name(name) if name is not None else None
        new_category = _biller_category(category) if category is not None else None
        style_supplied = integration_style is not _UNSET
        new_style = _integration_style(integration_style) if style_supplied else None

        if new_name is not None:
            biller.name = new_name
        if new_category is not None:
            biller.category = new_category
        if style_supplied:
            biller.integration_style = new_style

        biller.updated_at = datetime.now(UTC)
        self._session.flush()
        return biller

    def set_biller_active(self, biller_id: UUID, is_active: bool) -> Biller:
        """Enable or disable a biller without changing its services."""
        biller = self._require_biller(biller_id)

        if biller.active is not is_active:
            biller.active = is_active
            biller.updated_at = datetime.now(UTC)
            self._session.flush()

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
    ) -> BillerService:
        """Update editable service fields; public id and biller never change.

        Every supplied value is validated before any assignment, so a caller that
        catches a validation error cannot commit a partial update.
        """
        service = self._require_service(service_id)

        new_name = _service_name(name) if name is not None else None
        new_identifier_field = (
            _identifier_field(identifier_field) if identifier_field is not None else None
        )
        new_min_amount = (
            _service_amount(min_amount, "minimum amount") if min_amount is not None else None
        )
        new_max_amount = (
            _service_amount(max_amount, "maximum amount") if max_amount is not None else None
        )
        customer_sets_supplied = customer_sets_amount is not _UNSET

        effective_min = new_min_amount if new_min_amount is not None else service.min_amount
        effective_max = new_max_amount if new_max_amount is not None else service.max_amount
        _validate_amount_range(effective_min, effective_max)

        if new_name is not None:
            service.name = new_name
        if new_identifier_field is not None:
            service.identifier_field = new_identifier_field
        if new_min_amount is not None:
            service.min_amount = new_min_amount
        if new_max_amount is not None:
            service.max_amount = new_max_amount
        if customer_sets_supplied:
            service.customer_sets_amount = customer_sets_amount

        service.updated_at = datetime.now(UTC)
        self._session.flush()
        return service

    def set_service_active(self, service_id: UUID, is_active: bool) -> BillerService:
        """Enable or disable a service without touching its biller or siblings."""
        service = self._require_service(service_id)

        if service.active is not is_active:
            service.active = is_active
            service.updated_at = datetime.now(UTC)
            self._session.flush()

        return service

    def add_input_field(
        self,
        service_id: UUID,
        *,
        name: str,
        label: str,
        display_order: int = 0,
        is_required: bool = True,
    ) -> ServiceInputField:
        """Add an input field to an existing service.

        The pre-check gives the caller a stable error; the savepoint translates a
        concurrent unique violation without leaving the caller's transaction unusable.
        """
        self._require_service(service_id)

        name = _input_field_name(name)
        label = _input_field_label(label)
        display_order = _display_order(display_order)
        is_required = _input_field_required(is_required)

        duplicate_error = "input field name already registered"
        if self._input_field_id_for_name(service_id, name) is not None:
            raise InputFieldNameAlreadyExistsError(duplicate_error)

        field = ServiceInputField(
            service_id=service_id,
            name=name,
            label=label,
            display_order=display_order,
            is_required=is_required,
        )
        try:
            with self._session.begin_nested():
                self._session.add(field)
                self._session.flush()
        except IntegrityError as error:
            if self._input_field_id_for_name(service_id, name) is not None:
                raise InputFieldNameAlreadyExistsError(duplicate_error) from error
            raise

        return field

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

    def _biller_id_for_code(self, code: str) -> UUID | None:
        return self._session.scalar(select(Biller.id).where(Biller.code == code))

    def _service_id_for_public_id(self, public_id: str) -> UUID | None:
        return self._session.scalar(
            select(BillerService.id).where(BillerService.public_id == public_id)
        )

    def _input_field_id_for_name(self, service_id: UUID, name: str) -> UUID | None:
        return self._session.scalar(
            select(ServiceInputField.id).where(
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
