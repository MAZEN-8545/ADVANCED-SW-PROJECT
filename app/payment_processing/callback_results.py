"""Integration seam for biller result application (provided by Elsawy in production).

Callers and tests inject the real implementation; the default fails loudly if the
integration module was not supplied.
"""

from sqlalchemy.orm import Session


def apply_biller_result(
    session: Session,
    *,
    payment_ref: str,
    success: bool,
    biller_ref: str,
    error_code: str | None = None,
    reason: str | None = None,
) -> bool:
    """Apply a definitive biller result to a payment."""
    raise NotImplementedError("apply_biller_result must be provided by the payment owner")
