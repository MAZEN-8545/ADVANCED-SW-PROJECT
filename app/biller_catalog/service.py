"""Biller Catalog application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so admin edits and future audit rows can share one atomic commit.
"""

from datetime import UTC, datetime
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
    InvalidBillerCategoryError,
    InvalidBillerCodeError,
    InvalidBillerNameError,
    InvalidIntegrationStyleError,
)
from app.biller_catalog.models import Biller, BillerCategory, IntegrationStyle

_CODE_MAX_LENGTH = 32
_NAME_MAX_LENGTH = 120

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

    def _require_biller(self, biller_id: UUID) -> Biller:
        biller = self._session.get(Biller, biller_id)
        if biller is None:
            raise BillerNotFoundError("biller not found")
        return biller

    def _biller_id_for_code(self, code: str) -> UUID | None:
        return self._session.scalar(select(Biller.id).where(Biller.code == code))


def _biller_code(value: str) -> str:
    code = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(code) <= _CODE_MAX_LENGTH:
        raise InvalidBillerCodeError(f"biller code must be 1-{_CODE_MAX_LENGTH} characters")
    return code


def _biller_name(value: str) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(name) <= _NAME_MAX_LENGTH:
        raise InvalidBillerNameError(f"biller name must be 1-{_NAME_MAX_LENGTH} characters")
    return name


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
