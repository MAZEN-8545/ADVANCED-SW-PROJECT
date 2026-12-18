"""Pydantic request and response schemas for the Biller Catalog HTTP API.

Requests forbid unknown keys so a caller can never supply server-managed fields
such as an id, timestamps, the active flag or an audit actor. Responses are
separate models so internal ORM state is never returned implicitly.
"""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.biller_catalog.models import BillerCategory, IntegrationStyle

BillerCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
BillerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ServicePublicId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
ServiceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
IdentifierField = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
InputFieldName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
InputFieldLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
ValidationPattern = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BillerCreate(_Request):
    code: BillerCode
    name: BillerName
    category: BillerCategory
    integration_style: IntegrationStyle | None = None


class BillerUpdate(_Request):
    name: BillerName | None = None
    category: BillerCategory | None = None
    integration_style: IntegrationStyle | None = None

    @field_validator("name", "category")
    @classmethod
    def _reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("field may not be null")
        return value


class ServiceCreate(_Request):
    public_id: ServicePublicId
    name: ServiceName
    identifier_field: IdentifierField
    min_amount: Decimal
    max_amount: Decimal
    customer_sets_amount: bool = False


class ServiceUpdate(_Request):
    name: ServiceName | None = None
    identifier_field: IdentifierField | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    customer_sets_amount: bool | None = None

    @field_validator(
        "name",
        "identifier_field",
        "min_amount",
        "max_amount",
        "customer_sets_amount",
    )
    @classmethod
    def _reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("field may not be null")
        return value


class InputFieldCreate(_Request):
    name: InputFieldName
    label: InputFieldLabel
    display_order: int = Field(default=0, ge=0)
    is_required: bool = True
    validation_pattern: ValidationPattern | None = None


class InputFieldUpdate(_Request):
    name: InputFieldName | None = None
    label: InputFieldLabel | None = None
    display_order: int | None = Field(default=None, ge=0)
    is_required: bool | None = None
    validation_pattern: ValidationPattern | None = None


class ActiveUpdate(_Request):
    active: bool


class InputFieldResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    label: str
    display_order: int
    is_required: bool
    validation_pattern: str | None


class ServiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    name: str
    identifier_field: str
    min_amount: Decimal
    max_amount: Decimal
    customer_sets_amount: bool
    input_fields: list[InputFieldResponse]


class BillerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    category: BillerCategory
    services: list[ServiceResponse]


class BillerDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    category: BillerCategory
    integration_style: IntegrationStyle | None
    active: bool


class ServiceDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    public_id: str
    name: str
    identifier_field: str
    customer_sets_amount: bool
    min_amount: Decimal
    max_amount: Decimal
    active: bool


class InputFieldDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    label: str
    display_order: int
    is_required: bool
    validation_pattern: str | None
