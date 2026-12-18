"""Structural adapter from Payment Processing's ``FraudPort`` to Fraud Checks.

All methods use the caller's Session without committing or rolling back.
"""

from .service import FraudAdapter

__all__ = ["FraudAdapter"]
