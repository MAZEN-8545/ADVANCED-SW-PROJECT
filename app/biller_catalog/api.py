"""FastAPI boundary for the Biller Catalog.

Public reads expose active billers, services and input-field metadata.
Administrative writes require the injected bearer-auth port and the ``admin`` role;
the audit actor always comes from the authenticated Principal, never from the
request body or headers.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
    BillerNotFoundError,
    CatalogError,
    InputFieldNameAlreadyExistsError,
    InputFieldNotFoundError,
    ServiceNotFoundError,
    ServicePublicIdAlreadyExistsError,
)
from app.biller_catalog.schemas import (
    ActiveUpdate,
    BillerCreate,
    BillerDetailResponse,
    BillerResponse,
    BillerUpdate,
    InputFieldCreate,
    InputFieldDetailResponse,
    InputFieldUpdate,
    ServiceCreate,
    ServiceDetailResponse,
    ServiceUpdate,
)
from app.biller_catalog.service import CatalogAudit, CatalogService
from app.payment_processing.contracts import AuthPort, Principal
from app.shared.db import get_session

router = APIRouter(prefix="/catalog", tags=["catalog"])
bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[Session, Depends(get_session)]

NOT_FOUND_ERRORS = (BillerNotFoundError, ServiceNotFoundError, InputFieldNotFoundError)
CONFLICT_ERRORS = (
    BillerCodeAlreadyExistsError,
    ServicePublicIdAlreadyExistsError,
    InputFieldNameAlreadyExistsError,
)

AUTH_RESPONSES = {
    401: {"description": "Authentication required"},
    403: {"description": "Administrator role required"},
}
CONFLICT_RESPONSES = {**AUTH_RESPONSES, 409: {"description": "Duplicate code, public id or name"}}
NOT_FOUND_RESPONSES = {**AUTH_RESPONSES, 404: {"description": "Entity not found"}}


def catalog_error_handler(_request: Request, error: CatalogError) -> JSONResponse:
    """Translate expected Catalog failures into safe 4xx responses."""
    if isinstance(error, NOT_FOUND_ERRORS):
        status_code = 404
    elif isinstance(error, CONFLICT_ERRORS):
        status_code = 409
    else:
        status_code = 422
    return JSONResponse(status_code=status_code, content={"detail": str(error)})


def get_auth(request: Request) -> AuthPort:
    auth = getattr(request.app.state, "auth", None)
    if auth is None:
        raise HTTPException(503, "authentication is not configured")
    return auth


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    auth: Annotated[AuthPort, Depends(get_auth)],
) -> Principal:
    principal = auth.authenticate(credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    return principal


def admin_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "admin":
        raise HTTPException(403, "admin role required")
    return principal


Admin = Annotated[Principal, Depends(admin_only)]


def _audit(principal: Principal) -> CatalogAudit:
    return CatalogAudit(actor_id=principal.account_id, actor_role=principal.role)


@router.get("/billers", response_model=list[BillerResponse])
def list_billers(session: SessionDep):
    """Public catalog: active billers with active services and input metadata."""
    views = CatalogService(session).list_active_billers()
    return [BillerResponse.model_validate(view) for view in views]


@router.post(
    "/billers",
    response_model=BillerDetailResponse,
    status_code=201,
    responses=CONFLICT_RESPONSES,
)
def create_biller(body: BillerCreate, principal: Admin, session: SessionDep):
    biller = CatalogService(session).create_biller(
        code=body.code,
        name=body.name,
        category=body.category,
        integration_style=body.integration_style,
        audit=_audit(principal),
    )
    session.commit()
    return biller


@router.patch(
    "/billers/{biller_code}",
    response_model=BillerDetailResponse,
    responses=NOT_FOUND_RESPONSES,
)
def update_biller(biller_code: str, body: BillerUpdate, principal: Admin, session: SessionDep):
    service = CatalogService(session)
    biller_id = service.biller_id_by_code(biller_code)
    biller = service.update_biller(
        biller_id,
        audit=_audit(principal),
        **body.model_dump(exclude_unset=True),
    )
    session.commit()
    return biller


@router.put(
    "/billers/{biller_code}/active",
    response_model=BillerDetailResponse,
    responses=NOT_FOUND_RESPONSES,
)
def set_biller_active(
    biller_code: str,
    body: ActiveUpdate,
    principal: Admin,
    session: SessionDep,
):
    service = CatalogService(session)
    biller_id = service.biller_id_by_code(biller_code)
    biller = service.set_biller_active(biller_id, body.active, audit=_audit(principal))
    session.commit()
    return biller


@router.post(
    "/billers/{biller_code}/services",
    response_model=ServiceDetailResponse,
    status_code=201,
    responses={**NOT_FOUND_RESPONSES, 409: CONFLICT_RESPONSES[409]},
)
def create_service(
    biller_code: str,
    body: ServiceCreate,
    principal: Admin,
    session: SessionDep,
):
    service = CatalogService(session)
    biller_id = service.biller_id_by_code(biller_code)
    created = service.create_service(
        biller_id=biller_id,
        public_id=body.public_id,
        name=body.name,
        identifier_field=body.identifier_field,
        min_amount=body.min_amount,
        max_amount=body.max_amount,
        customer_sets_amount=body.customer_sets_amount,
        audit=_audit(principal),
    )
    session.commit()
    return created


@router.patch(
    "/services/{service_public_id}",
    response_model=ServiceDetailResponse,
    responses=NOT_FOUND_RESPONSES,
)
def update_service(
    service_public_id: str,
    body: ServiceUpdate,
    principal: Admin,
    session: SessionDep,
):
    service = CatalogService(session)
    service_id = service.service_id_by_public_id(service_public_id)
    updated = service.update_service(
        service_id,
        audit=_audit(principal),
        **body.model_dump(exclude_unset=True),
    )
    session.commit()
    return updated


@router.put(
    "/services/{service_public_id}/active",
    response_model=ServiceDetailResponse,
    responses=NOT_FOUND_RESPONSES,
)
def set_service_active(
    service_public_id: str,
    body: ActiveUpdate,
    principal: Admin,
    session: SessionDep,
):
    service = CatalogService(session)
    service_id = service.service_id_by_public_id(service_public_id)
    updated = service.set_service_active(service_id, body.active, audit=_audit(principal))
    session.commit()
    return updated


@router.post(
    "/services/{service_public_id}/fields",
    response_model=InputFieldDetailResponse,
    status_code=201,
    responses={**NOT_FOUND_RESPONSES, 409: CONFLICT_RESPONSES[409]},
)
def add_input_field(
    service_public_id: str,
    body: InputFieldCreate,
    principal: Admin,
    session: SessionDep,
):
    service = CatalogService(session)
    service_id = service.service_id_by_public_id(service_public_id)
    field = service.add_input_field(
        service_id,
        audit=_audit(principal),
        **body.model_dump(),
    )
    session.commit()
    return field


@router.patch(
    "/input-fields/{field_id}",
    response_model=InputFieldDetailResponse,
    responses={**NOT_FOUND_RESPONSES, 409: CONFLICT_RESPONSES[409]},
)
def update_input_field(
    field_id: UUID,
    body: InputFieldUpdate,
    principal: Admin,
    session: SessionDep,
):
    field = CatalogService(session).update_input_field(
        field_id,
        audit=_audit(principal),
        **body.model_dump(exclude_unset=True),
    )
    session.commit()
    return field


@router.delete(
    "/input-fields/{field_id}",
    status_code=204,
    response_class=Response,
    responses={**NOT_FOUND_RESPONSES, 422: {"description": "Invalid input field id"}},
)
def remove_input_field(field_id: UUID, principal: Admin, session: SessionDep):
    CatalogService(session).remove_input_field(field_id, audit=_audit(principal))
    session.commit()
    return Response(status_code=204)
