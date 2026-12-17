"""Structural adapter from Payment Processing's CatalogPort to Biller Catalog.

All methods use the caller's Session without committing or rolling back.
"""

from collections.abc import Mapping

from sqlalchemy.orm import Session

from app.biller_catalog.service import CatalogService
from app.payment_processing import PayableService


class CatalogAdapter:
    """CatalogPort implementation backed by CatalogService and the caller's Session."""

    def payable(
        self,
        session: Session,
        service_id: str,
        fields: Mapping[str, str],
    ) -> PayableService:
        return CatalogService(session).resolve_payable(service_id, fields)
