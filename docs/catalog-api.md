# Biller Catalog API

The Catalog module publishes the customer-facing biller catalog and the administrative
writes that maintain it. Routes are registered once by `create_app()`; the interactive
schema is available at `/docs` and `/openapi.json`.

## Identifiers

| Entity | Public identifier used in routes | Notes |
| --- | --- | --- |
| Biller | `code` (for example `ELECTROCO`) | Stable, uppercase business code. |
| Service | `public_id` (for example `electroco-prepaid`) | Stable across environments. |
| Input field | `id` (UUID) | No separate public identifier exists. |

Amounts are exact decimal strings in EGP (`"5.00"`), never floats. Responses are
explicit Pydantic models, so internal columns, ids, timestamps and the active flag are
not echoed unless the operation documents them.

## Endpoints

| Method and path | Caller | Contract |
| --- | --- | --- |
| `GET /catalog/billers` | Anonymous | `200` with active billers ordered by `code`; each biller lists its active services ordered by `public_id` that have a required input field matching `identifier_field`, and each service lists `identifier_field` plus its input fields ordered by `display_order`, then `name`. Empty catalog returns `[]`. |
| `POST /catalog/billers` | Admin | Body: `{"code","name","category","integration_style"}`. Returns `201` with the stored biller. `409` when the code exists. |
| `PATCH /catalog/billers/{biller_code}` | Admin | Body may contain `name`, `category`, `integration_style`. Omitting a field keeps it; `"integration_style": null` clears it. Returns `200`; `404` when the code is unknown. |
| `PUT /catalog/billers/{biller_code}/active` | Admin | Body: `{"active": true\|false}`. Returns `200`. Deactivating a biller hides it and its services from the public catalog without deleting rows. |
| `POST /catalog/billers/{biller_code}/services` | Admin | Body: `{"public_id","name","identifier_field","min_amount","max_amount","customer_sets_amount"}`. Returns `201`; `404` for an unknown biller, `409` for a duplicate public id. Creating the service does not create its input fields. |
| `PATCH /catalog/services/{service_public_id}` | Admin | Body may contain `name`, `identifier_field`, `min_amount`, `max_amount`, `customer_sets_amount`. Returns `200`; `404` when the public id is unknown, `422` when changing `identifier_field` to a name without an existing required input-field definition. |
| `PUT /catalog/services/{service_public_id}/active` | Admin | Body: `{"active": true\|false}`. Returns `200`. Deactivated services disappear from the public catalog and cannot be resolved for payment. |
| `POST /catalog/services/{service_public_id}/fields` | Admin | Body: `{"name","label","display_order","is_required","validation_pattern"}`. Returns `201`; `404` for an unknown service, `409` for a duplicate field name on that service, `422` when adding the configured identifier field as optional. |
| `PATCH /catalog/input-fields/{field_id}` | Admin | Body may contain `name`, `label`, `display_order`, `is_required`, `validation_pattern`. Returns `200`; `404` for an unknown field, `409` for a duplicate name, `422` when renaming away or making optional the configured identifier field. |
| `DELETE /catalog/input-fields/{field_id}` | Admin | Returns `204` with no body; `404` for an unknown field, `422` when the field is the service's configured identifier field. |

### Identifier-field invariant

The service creation and input-field creation routes remain separate requests. An active
service is publicly visible and payable only when a required input field named by
`identifier_field` exists for that service. Until that definition is added, the service
stays administratively manageable but is omitted from the public catalog and rejected by
resolution with `InvalidServiceIdentifierFieldError` (`422`). Once present, the identifier
definition cannot be made optional, renamed away or removed while it is configured as the
identifier. Changing `identifier_field` requires the target field to already exist and be
required. Switching to a new required target makes the old identifier field eligible for
renaming or deletion.

Request models forbid unknown keys. A client cannot send `id`, `created_at`,
`updated_at`, `active` on create, `actor_id` or `actor_role`; such payloads fail with
`422`. The active flag is changed only through the explicit `/active` routes.

## Authorization

Authentication is the injected `AuthPort` seam used by the other modules: the app
reads `application.state.auth`, and tests provide a fake through `create_app(auth=...)`.
Writes require a valid bearer token whose `Principal.role` is `admin`:

| Situation | Response |
| --- | --- |
| No usable bearer token | `401 {"detail": "authentication required"}` |
| Authenticated customer, agent or support | `403 {"detail": "admin role required"}` |
| Authentication port not configured | `503 {"detail": "authentication is not configured"}` |

Public reads have no security requirement in OpenAPI. Every write operation documents
the `HTTPBearer` scheme.

## Audit

Every successful administrative write appends exactly one row through
`app.shared.audit.record_audit()` in the same caller-owned transaction as the catalog
change. The actor id and role always come from the authenticated `Principal`; header or
body values are ignored.

| Action | `object_type` |
| --- | --- |
| `BILLER_CREATED`, `BILLER_UPDATED`, `BILLER_ACTIVATED`, `BILLER_DEACTIVATED` | `biller` |
| `SERVICE_CREATED`, `SERVICE_UPDATED`, `SERVICE_ACTIVATED`, `SERVICE_DEACTIVATED` | `biller_service` |
| `INPUT_FIELD_ADDED`, `INPUT_FIELD_UPDATED`, `INPUT_FIELD_REMOVED` | `service_input_field` |

The route commits only after the service and the audit row succeed. If audit writing
fails, the request returns `500` and the catalog change rolls back with it. Failed
validation, not-found and conflict requests write no audit row. Idempotent state
changes (setting an already-active entity active again) do not produce a second row.

## Error mapping

`CatalogError` has an explicit handler registered by `create_app()`:

| Catalog error family | HTTP status |
| --- | --- |
| `BillerNotFoundError`, `ServiceNotFoundError`, `InputFieldNotFoundError` | `404` |
| `BillerCodeAlreadyExistsError`, `ServicePublicIdAlreadyExistsError`, `InputFieldNameAlreadyExistsError` | `409` |
| `Invalid*` validation errors | `422` |
| Any other `CatalogError` | `422` |
| Unexpected exception (not a `CatalogError`) | `500` |

Messages are the safe domain messages (for example `"biller code already registered"`);
no SQL, constraint names or stack traces are returned.

## Verification scope

The API tests use an isolated in-memory SQLite database with the shared audit table and
a fake auth port. They cover public visibility and ordering, the full authorization
matrix, CRUD and conflict paths, audit actor/transaction/no-failure behavior, route
registration, and OpenAPI models and security. This feature adds no table, column,
migration or Docker change; it relies on migration `0007` from the Catalog domain work.
PostgreSQL integration was not run in the environment where this API was implemented.
