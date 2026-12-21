"""Shared field validators used by HTTP request schemas."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator

EGYPTIAN_MOBILE_PATTERN = re.compile(r"^01[0125][0-9]{8}$")
EGYPTIAN_MOBILE_ERROR = (
    "Enter a valid Egyptian mobile number: 11 digits starting with 010, 011, 012, or 015."
)


def validate_egyptian_mobile(value: str) -> str:
    """Accept only 11-digit Egyptian mobile numbers without altering the input."""
    if not isinstance(value, str) or EGYPTIAN_MOBILE_PATTERN.fullmatch(value) is None:
        raise ValueError(EGYPTIAN_MOBILE_ERROR)
    return value


EgyptianMobile = Annotated[str, AfterValidator(validate_egyptian_mobile)]
