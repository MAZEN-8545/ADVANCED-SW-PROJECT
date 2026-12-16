"""Biller integration request schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class TopUpNetCallback(BaseModel):
    """Final result posted by TopUpNet."""

    paylink_reference: str
    biller_reference: str
    status: Literal["SUCCESS", "FAILED"]
    completed_at: datetime | None = None
    error_code: str | None = None
    message: str | None = None
