"""Errors raised by the Biller Catalog module."""


class CatalogError(Exception):
    """Base class for every Catalog error."""


class BillerNotFoundError(CatalogError):
    """No biller exists for the requested id."""


class ServiceNotFoundError(CatalogError):
    """No biller service exists for the requested id."""


class BillerInactiveError(CatalogError):
    """The biller is disabled and cannot accept new payments."""


class ServiceInactiveError(CatalogError):
    """The service is disabled and cannot accept new payments."""


class MissingInputFieldError(CatalogError):
    """A required customer input value is missing or empty."""


class UnknownInputFieldError(CatalogError):
    """A supplied input name is not configured for the service."""


class InputFieldNotFoundError(CatalogError):
    """No service input field exists for the requested id."""


class InvalidBillerCodeError(CatalogError):
    """The biller code is missing or outside the accepted length."""


class InvalidBillerNameError(CatalogError):
    """The biller name is missing or outside the accepted length."""


class InvalidBillerCategoryError(CatalogError):
    """The category is not one of the supported BillerCategory values."""


class InvalidIntegrationStyleError(CatalogError):
    """The integration style is not one of the supported IntegrationStyle values."""


class BillerCodeAlreadyExistsError(CatalogError):
    """The biller code already belongs to another biller."""


class InvalidServicePublicIdError(CatalogError):
    """The service public id is missing or outside the accepted length."""


class InvalidServiceNameError(CatalogError):
    """The service name is missing or outside the accepted length."""


class InvalidServiceIdentifierFieldError(CatalogError):
    """The identifier field configuration does not name a required input field."""


class InvalidServiceAmountError(CatalogError):
    """A service amount is not finite or the limits are inconsistent."""


class ServicePublicIdAlreadyExistsError(CatalogError):
    """The service public id already belongs to another service."""


class InvalidInputFieldNameError(CatalogError):
    """The input field name is missing or outside the accepted length."""


class InvalidInputFieldLabelError(CatalogError):
    """The input field label is missing or outside the accepted length."""


class InvalidInputFieldDisplayOrderError(CatalogError):
    """The display order is not a non-negative integer."""


class InvalidInputFieldRequiredError(CatalogError):
    """The required flag is not a boolean."""


class InvalidInputFieldValidationPatternError(CatalogError):
    """The validation pattern is not text or exceeds the stored length."""


class InputFieldNameAlreadyExistsError(CatalogError):
    """The input field name already belongs to another field of the service."""
