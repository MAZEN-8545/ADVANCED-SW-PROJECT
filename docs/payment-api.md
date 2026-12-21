# Payment Processing API and team integration

FastAPI publishes the request and response schemas at `/docs`. The routes use UUID references, ISO 8601 UTC timestamps and decimal strings in EGP. The default checkout registers the routes and returns `503` when the owner implementations have not been bound. `/health` retains its existing database-health behavior.

| Method and path | Caller | Contract |
| --- | --- | --- |
| `POST /api/payments/inquiries` | Customer/agent | Body: `{"service_id":"electroco","fields":{"meter_number":"12345678"}}` (actual ID and field names come from Catalog). For customer-priced services, also send `"amount":"100.00"`. Returns `201` with `reference`, `amount`, `fee`, `total`, `customer_name`, `currency`, `expires_at`. Biller-supplied customer details and currency are persisted on the inquiry and propagated to the response; biller inquiry errors (for example ElectroCo `METER_NOT_FOUND` or AquaCo `WATER_METER_UNKNOWN`) return `422` with the biller message. No payment or hold is created. |
| `POST /api/payments` | Customer/agent | Send `Idempotency-Key` (1–100 visible ASCII characters) and `{"inquiry_reference":"<uuid>"}`. Returns `200` with the payment snapshot, including `reference`, `status`, amounts and retry information. A duplicate returns the same payment in its current state. Reusing a key for another inquiry returns `409`. Keys are payer-scoped and retained with the payment (at least 24 hours; no purge job). |
| `GET /api/payments` | Customer/agent | Own payments, newest first. `limit` defaults to 20, ranged 1–100; `offset` defaults to 0. |
| `GET /api/payments/{reference}` | Customer/agent | Own payment status, amounts and biller/PayLink references as the receipt. |
| `GET /api/payments/{reference}/events` | Customer/agent | Own events in occurrence order, same pagination parameters. |
| `GET /api/support/payments/{reference}` | Support | Payment, payer ID, full event timeline and biller call results, Wallet ledger, notification history (including awaiting handoff), any FR-27 refund, and the append-only audit trail. |
| `GET /api/support/payments/{reference}/audit` | Support | Append-only audit entries for the payment (actor, role, timestamp, action, reason) in occurrence order. |
| `GET /api/support/refunds` | Support | Paginated support-only refund queue (`search`, `status=pending\|approved\|all`, `limit`, `offset`) feeding `POST /api/support/payments/{reference}/refund-approval`. Admin tokens receive `403`. |
| `GET /api/admin/daily-totals` | Admin | Optional `day=YYYY-MM-DD` (default: today in the configured timezone). Returns completed payment count and value, fees earned, commissions paid, and failures per biller for that business day. Refunds approved that day reverse fee income and commission. |
| `POST /api/payments/{reference}/refund-requests` | Customer/agent | Body: `{"reason":"wrong bill"}`. Requests one full refund of a completed payment. Same reason returns the stored request; a changed reason conflicts. |
| `POST /api/support/payments/{reference}/refund-approval` | Support | Approves and applies compensating entries atomically. A duplicate returns the prior approval. The original payment stays `Completed`; no call to the biller is made. |
| `POST /api/callbacks/{biller_code}` | Authenticated biller | The [TopUpNet callback body](mock-billers.md#callback-endpoint) works at `/api/callbacks/topupnet`. The verifier receives original bytes and headers. The endpoint records the raw callback once in `biller_callbacks` and applies a first result in the same transaction; duplicates increment `duplicate_count` and return `200` without re-applying. Responses are `{"result":"APPLIED"}`, `{"result":"DUPLICATE_IGNORED"}` (including a conflicting status on the same reference, logged at error level), or `{"result":"RECORDED_PAYMENT_NOT_FOUND"}` (unknown payment retained and logged as a warning). Conflicting biller/payment references return `409`; invalid payloads return `422`; application failures roll back the callback insert so a retry can apply. |

### Admin Portal read APIs and staff authentication

The separate Admin Portal uses persistent staff accounts in `admin_accounts`
(migration `0017_admin_accounts`). There is no public admin registration endpoint.
Operators provision accounts with `scripts/create_admin.py` (interactive prompt or a
password read from a named environment variable); only salted PBKDF2-HMAC-SHA256 hashes
are stored and an `ADMIN_ACCOUNT_CREATED`/`ADMIN_ACCOUNT_UPDATED` audit row is written.
`POST /auth/admin/token` exchanges a provisioned username and password for a bearer token
whose role (`admin` or `support`) comes from the stored account, records `ADMIN_LOGIN`,
and updates `last_login_at`. `GET /auth/admin/me` returns the active staff profile.
`POST /auth/refresh` rejects a persistent staff account that has been deactivated or
whose role has changed; legacy operator tokens minted by `scripts/issue_token.py` keep
their previous behaviour.

Every route below requires a token with the `admin` role; `support` tokens are rejected
with `403 {"detail":"admin role required"}` (and support routes remain support-only):

| Method and path | Contract |
| --- | --- |
| `GET /api/admin/overview` | Database-backed totals: customers, agents, payments by outcome, pending/approved refunds, total transaction value (completed payments), fees earned and commissions paid (completed totals less approved refunds). |
| `GET /api/admin/stats/daily?days=7` | One row per Cairo business day, oldest first, with completed payment count/value, fees, commissions and failures by biller (`days` 1-31). |
| `GET /api/admin/customers` | Paginated customers from `accounts` with effective status, block metadata, verification level and wallet balances; supports `search`, `status`, `limit`, `offset`. |
| `GET /api/admin/agents` | Paginated agent accounts with shop/terminal details and wallet balances; supports `search`, `status`, `limit`, `offset`. |
| `GET /api/admin/payments` | Paginated payment list with payer name/phone, biller details and refund state; supports `search`, `status`, `biller_code`, `date_from`, `date_to`, `limit`, `offset`. |
| `GET /api/admin/payments/{reference}` | Support-level payment detail (`payment`, `payer_id`, payer name/phone, events, ledger entries, notifications, refund and audit). |
| `GET /api/admin/refunds` | Read-only paginated refund list (`search`, `status=pending\|approved\|all`, `limit`, `offset`). Admin tokens cannot call support refund approval. |
| `GET /api/admin/audit` | Paginated append-only audit log with `search`, `action`, `actor_role`, `object_type`, `date_from`, `date_to`, `limit`, `offset`. |
| `GET /api/admin/catalog/billers` | Full catalog including inactive billers, services and input fields. Catalog/fee/limit/account writes reuse the existing admin-only routes below and in the catalog and accounts guides. |

### Runtime fee and limit configuration (FR-24 / US-29)

The default composition binds the same cached `ConfiguredFeeService` and
`ConfiguredFraudService` used by the payment path. Both routers require an `admin`
bearer token; every write requires a trimmed non-empty `reason` (at most 200
characters), uses a strict body (`extra="forbid"`) and accepts monetary values only as
decimal strings. JSON numbers are rejected so money never passes through `float`.
Successful writes append a shared `audit_log` row and commit the configuration and
audit row together; a domain validation failure rolls back and returns `422`. If the
configuration service is not bound, reads and writes return `503`.

| Method and path | Contract |
| --- | --- |
| `GET /api/admin/fees` | Current fee, promotion and commission document. |
| `PUT /api/admin/fees` | Replace the whole document (`fees`, `promotion`, `commission`). |
| `PUT /api/admin/fees/rules/{key}` | Add or replace one fee rule keyed by service public ID or biller code. |
| `PUT /api/admin/fees/promotion` | Set the single-biller promotion window, or clear it with `{"promotion":null}`. |
| `PUT /api/admin/fees/commission` | Set `agent_share_of_fee`. |
| `GET /api/admin/limits` | Current timezone, daily/single-payment limits and velocity rule. |
| `PUT /api/admin/limits` | Replace the whole limits/fraud document. |
| `PUT /api/admin/limits/daily/{basic\|verified}` | Change one daily payment limit. |
| `PUT /api/admin/limits/single-payment` | Change the global minimum and maximum bill amount. |
| `PUT /api/admin/limits/velocity` | Change the attempt threshold, window and temporary-block minutes. |

The cache invalidates immediately in the writing process and expires within 60 seconds
in other processes, meeting the US-29/NFR-8 runtime-change target without a redeploy.
Fee writes also append `FeeConfigAudit` with the version and payload; fraud writes use
`ADMIN_LIMIT_CHANGED` in the shared audit trail.

User routes require `Authorization: Bearer <token>`. Invalid/missing credentials return `401`; a mismatched role returns `403`; another payer's record is reported as `404`. An expired quote or a changed bill amount returns `409`; an explicit inquiry refusal returns `422`, an unavailable response `502`, and inquiry timeout `504`. Fixed bill amounts are re-queried as a **read-only** preflight on confirmation (A26). The biller **payment** call only runs after the hold is committed. An outage affecting the preflight may prevent submission before any funds are held. The quoted fee and commission are snapshots for that quote's validity window; confirmation does not silently change the displayed price.

Fraud Checks runs inside the payer-locked transaction before funds are held. It rejects
blocked accounts (`"account blocked"`), bill amounts outside the configured
single-payment bounds, daily committed totals above the basic/verified limit, and the
sixth attempt in the rolling 60-second window. The velocity rejection creates a
10-minute temporary block and writes an `ACCOUNT_BLOCKED` audit row. Idempotent replays
return the stored payment before a new attempt is recorded.

`Unknown` means the biller outcome is uncertain. Funds stay held across retries and after exhaustion. A definitive refusal moves through `Failed` to `Refunded` in one transaction; both states appear in history, with the original refusal reason on the payment. Status lookup must be read-only. A missing, malformed, or non-authoritative response cannot authorize release.

## Owner bindings

The application composition point is [`create_app()`](../app/main.py). Bind the existing SQLAlchemy session factory (with `expire_on_commit=False`), `PaymentRules.load()`, and implementations of [`PaymentPorts`](../app/payment_processing/contracts.py) to `PaymentService`. The application lifespan starts the payment and notification workers when their services are bound, and starts the broker relay/consumer workers when `BROKER_ENABLED=true` (in that mode the payment worker leaves notification handoff to the broker). Static rules load from `config/business_rules.yaml`; the default app additionally binds the database-backed FR-24 fee/limit services and their admin routes.

| Owner | Binding and integration work |
| --- | --- |
| Mazen — Auth (A27) | `TokenAuth` in `app/shared/auth.py` provides signed HMAC-SHA256 bearer tokens for the four roles (`customer`, `agent`, `support`, `admin`). `POST /auth/token` derives the role from a registered customer/agent account, `POST /auth/admin/token` authenticates provisioned Admin Portal staff from `admin_accounts`, and `POST /auth/refresh` renews a valid token while checking account role/active state. `scripts/create_admin.py` provisions staff accounts; `scripts/issue_token.py` remains for legacy dev staff tokens. |
| Mokhtar — Wallet, Catalog, Fraud | Lock the payer wallet before the fraud decision and hold. Wallet owns ledger-derived balances, holds and movements; write audit rows through the shared kernel (`app/shared/audit.py`). Fraud counts committed amounts and new attempts in that same transaction (exclude the current reference from historical checks and exclude API replays), rejects blocked accounts, enforces single/daily limits and applies the velocity block; Catalog validates availability, normalizes fields, and marks customer-priced services. The concrete `WalletAdapter`, `CatalogAdapter` and `ConfiguredFraudService` are bound by `create_default_app()`. |
| Mazen — Fees, Notifications, CI/performance | Return a `Decimal` fee and any agent commission. Post the snapshot and its refund reversals with the caller's transaction. Accept each outbox event by ID in the supplied local session; own SMS/Push/Email fan-out, retries, deduplication and history. Failed local notification handoff leaves the payment untouched and the original notice eligible for retry; with `BROKER_ENABLED=true`, the optional RabbitMQ relay/consumer in `app/broker/` carries the same stable notice event and acks only after its transaction. The concrete `ConfiguredFeeService`, `NotificationService`/`NotificationWorker`, simulated Email provider, and optional broker runtime are bound by the default composition; the k6 NFR-2 scenario lives in `tests/performance/electroco_payments.js` and has not been run in this environment. |
| Yasser — Biller Integration/Reconciliation | The [adapter factory](../app/biller_integration/factory.py) and [biller configuration](../config/billers.yaml) provide the `pay` operation for `ELECTROCO`, `AQUACO`, and `TOPUPNET` (including the configured callback URL). The callback record/dedupe table is owned by Biller Integration and written through the caller's transaction; the callback endpoint still requires a production `BillerPort.verify_callback` binding for TopUpNet credentials. For settlement, the Reconciliation module validates biller, reference and amount and submits trusted evidence through `PaymentService.apply_result(..., source="reconciliation")` inside the upload's caller-owned transaction, so report persistence and any `Unknown -> Completed` or `Unknown -> Failed -> Refunded` transition commit or roll back together. Flag terminal mismatches in Reconciliation. Never treat a missing row in an incomplete or unverified file as a refusal; support routes live under `/api/support/reconciliation` (see the US-31/US-36 note in `docs/requirements.md`). |

**Authentication status:** `TokenAuth` ([`app/shared/auth.py`](../app/shared/auth.py)) implements `AuthPort` with HMAC-SHA256 signed compact tokens, strict header/claim validation, expiry enforcement and roles `customer`, `agent`, `support` and `admin`. A customer or agent obtains a token with `POST /auth/token` (body `{"phone_number":"...","password":"..."}`); `phone_number` must match `^01[0125][0-9]{8}$` — exactly 11 digits starting with `010`, `011`, `012` or `015`, with no letters, spaces, symbols, trimming or truncation. Invalid input is rejected with `Enter a valid Egyptian mobile number: 11 digits starting with 010, 011, 012, or 015.` The password is verified against the account's salted PBKDF2-HMAC-SHA256 hash. Registration (`POST /accounts/customers` and `POST /accounts/agents`) applies the same Egyptian mobile validation and requires a password of 8-128 characters, which is hashed before storage; plaintext passwords are never stored. Wrong, unknown, missing or legacy passwordless-account credentials return the same generic `401 {"detail":"invalid credentials"}` and refresh tokens are unchanged. The role is derived from the stored account kind, never from the request. `POST /auth/refresh` issues a fresh token while the current bearer token is valid, rechecking account/staff role for persistent records. Blocked accounts may still obtain a token and read balance/history (A24); top-ups and payments remain rejected by Wallet and Fraud Checks. Staff (`support`/`admin`) use provisioned `admin_accounts` accounts via `POST /auth/admin/token` and `GET /auth/admin/me`; no public staff registration exists. Legacy operator tokens can still be minted with `scripts/issue_token.py --role admin|support` using the same secret for local development. Configure `AUTH_TOKEN_SECRET` (at least 32 characters) and optionally `AUTH_TOKEN_TTL_SECONDS`; `.env.example` and `docker-compose.yml` carry a dev-only secret. Without `AUTH_TOKEN_SECRET`, protected routes and token issuance fail closed with `503`. A27 assigns authentication to Mazen. Tests inject a fake authenticator when they exercise another module's port wiring.

Owners must use the supplied transaction for financial writes and audit rows, with no internal commits or external I/O. Audit rows are append-only and shared: `app/shared/audit.py` owns `AuditEntry` and `record_audit(...)` (ADR 004); payment lifecycle transitions, refund decisions, payment-side fee/notification handoffs and the Accounts & Wallet registration, agent, block/unblock, top-up and verification-upgrade operations already write rows. Accounts & Wallet exposes support/admin block/unblock at `POST /accounts/{account_id}/block` and `POST /accounts/{account_id}/unblock` and persists permanent or temporary block state. Payment Processing now observes it through `ConfiguredFraudService`: a blocked account is `Rejected` with `"account blocked"`, and `VelocityCheck` creates the US-24 temporary block after the sixth attempt. Runtime fee and limit writes append shared audit rows as described above. Agree a lock order (payment row, payer wallet, any platform accounts) and align UUIDs/schema revision numbering before merging branches. Confirm with the team how a customer is identified for agent-assisted payments and whether customers can request those refunds; this implementation authorizes the paying account, including an agent, and returns money to that wallet. Confirm how to handle refusal of a discretionary refund request, biller-side settlement of completed refunds, and an agent whose commission can no longer be reversed without a negative balance. The current API supports request and approval; failed compensations roll back with the request still pending.

## Verification

```sh
alembic upgrade head
PAYLINK_TEST_DATABASE_URL='<postgresql+psycopg test URL>' pytest --cov --cov-fail-under=70
```

The PostgreSQL integration suite creates a disposable schema per test and uses test-only implementations of owner ports where a test needs isolation. It runs the ElectroCo and AquaCo payment adapters against their mock ASGI apps for the 12-second payment and a definitive XML refusal. It switches ElectroCo to slow mode after preflight, at the payment call. The mock's special `00000012` meter currently triggers delay without being a registered customer; this flow uses the normal test meter and the documented slow control. The TopUpNet mock tests verify callback delivery and duplicates separately. A dedicated integration test hands real Payment Processing outbox notices to the real Notifications service and worker with a failing SMS provider (HC-5), and the default composition dispatches SMS, Push and Email. The global ledger↔audit test `tests/unit/shared/test_ledger_audit_consistency.py` drives real wallet/payment flows and maps every ledger entry (all eight entry types) to matching audit actions with actor role, timestamp and non-empty reason; unit tests prove audit entries cannot be updated or deleted through the application. The optional RabbitMQ bridge has broker unit tests with an in-memory transport (envelope validation, relay confirm/retry, consumer idempotency, retry/DLQ) and an opt-in real transport test gated on `PAYLINK_TEST_BROKER_URL`; Compose/CI provide RabbitMQ while `BROKER_ENABLED=false` keeps the local mode. The default composition test asserts that every payment port, both configured FR-24 services and both admin routers are present; the NFR-2 k6 scenario is defined but its throughput/latency result remains unmeasured until it is run against a dedicated stack.
