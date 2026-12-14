"""Biller Catalog module.

Owner: Mothtar | Pattern: -
Keep the public interface small: other modules import only from here.
"""

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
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
    InvalidIntegrationStyleError,
    InvalidServiceAmountError,
    InvalidServiceIdentifierFieldError,
    InvalidServiceNameError,
    InvalidServicePublicIdError,
    ServiceNotFoundError,
    ServicePublicIdAlreadyExistsError,
)
from app.biller_catalog.service import CatalogService

__all__ = [
    "BillerCodeAlreadyExistsError",
    "BillerNotFoundError",
    "CatalogError",
    "CatalogService",
    "InputFieldNameAlreadyExistsError",
    "InputFieldNotFoundError",
    "InvalidBillerCategoryError",
    "InvalidBillerCodeError",
    "InvalidBillerNameError",
    "InvalidInputFieldDisplayOrderError",
    "InvalidInputFieldLabelError",
    "InvalidInputFieldNameError",
    "InvalidInputFieldRequiredError",
    "InvalidIntegrationStyleError",
    "InvalidServiceAmountError",
    "InvalidServiceIdentifierFieldError",
    "InvalidServiceNameError",
    "InvalidServicePublicIdError",
    "ServiceNotFoundError",
    "ServicePublicIdAlreadyExistsError",
]
