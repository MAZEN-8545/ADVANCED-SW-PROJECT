# Payment Processing API and team integration

FastAPI publishes the request and response schemas at `/docs`. The routes use UUID references, ISO 8601 UTC timestamps and decimal strings in EGP. The default checkout registers the routes and returns `503` when the owner implementations have not been bound. `/health` retains its existing database-health behavior.

| Method and path | Caller | Contract |
| --- | --- | --- |
| `POST /api/payments/inquiries` | Customer/agent | Body: `{"service_id":"electroco","fields":{"meter_number":"12345678"}}` (actual ID and field names come from Catalog). For customer-priced services, also send `"amount":"100.00"`. Returns `201` with `reference`, `amount`, `fee`, `total`, `expires_at`. No payment or hold is created. |
| `POST /api/payments` | Customer/agent | Send `Idempotency-Key` (1–100 visible ASCII characters) and `{"inquiry_reference":"<uuid>"}`. Returns `200` with the payment snapshot, including `reference`, `status`, amounts and retry information. A duplicate returns the same payment in its current state. Reusing a key for another inquiry returns `409`. Keys are payer-scoped and retained with the payment (at least 24 hours; no purge job). |
| `GET /api/payments` | Customer/agent | Own payments, newest first. `limit` defaults to 20, ranged 1–100; `offset` defaults to 0. |
| `GET /api/payments/{reference}` | Customer/agent | Own payment status, amounts and biller/PayLink references as the receipt. |
| `GET /api/payments/{reference}/events` | Customer/agent | Own events in occurrence order, same pagination parameters. |
| `GET /api/support/payments/{reference}` | Support | Payment, payer ID, full event timeline and biller call results, Wallet ledger, notification history (including awaiting handoff), any FR-27 refund, and the append-only audit trail. |
| `GET /api/support/payments/{reference}/audit` | Support | Append-only audit entries for the payment (actor, role, timestamp, action, reason) in occurrence order. |
| `GET /api/admin/daily-totals` | Admin | Optional `day=YYYY-MM-DD` (default: today in the configured timezone). Returns completed payment count and value, fees earned, commissions paid, and failures per biller for that business day. Refunds approved that day reverse fee income and commission. |
| `POST /api/payments/{reference}/refund-requests` | Customer/agent | Body: `{"reason":"wrong bill"}`. Requests one full refund of a completed payment. Same reason returns the stored request; a changed reason conflicts. |
| `POST /api/support/payments/{reference}/refund-approval` | Support | Approves and applies compensating entries atomically. A duplicate returns the prior approval. The original payment stays `Completed`; no call to the biller is made. |
| `POST /api/callbacks/{biller_code}` | Authenticated biller | The [TopUpNet callback body](mock-billers.md#callback-endpoint) works at `/api/callbacks/topupnet`. The verifier receives original bytes and headers. `200` acknowledges an applied or already resolved result; conflicting references return `409`. |

User routes require `Authorization: Bearer <token>`. Invalid/missing credentials return `401`; a mismatched role returns `403`; another payer's record is reported as `404`. An expired quote or a changed bill amount returns `409`; an explicit inquiry refusal returns `422`, an unavailable response `502`, and inquiry timeout `504`. Fixed bill amounts are re-queried as a **read-only** preflight on confirmation (A26). The biller **payment** call only runs after the hold is committed. An outage affecting the preflight may prevent submission before any funds are held. The quoted fee and commission are snapshots for that quote's validity window; confirmation does not silently change the displayed price.

`Unknown` means the biller outcome is uncertain. Funds stay held across retries and after exhaustion. A definitive refusal moves through `Failed` to `Refunded` in one transaction; both states appear in history, with the original refusal reason on the payment. Status lookup must be read-only. A missing, malformed, or non-authoritative response cannot authorize release.

## Owner bindings

The application composition point is [`create_app()`](../app/main.py). Bind the existing SQLAlchemy session factory (with `expire_on_commit=False`), `PaymentRules.load()`, and implementations of [`PaymentPorts`](../app/payment_processing/contracts.py) to `PaymentService`. The application lifespan starts the worker when the service is bound. Rules load from `config/business_rules.yaml`; runtime FR-24 configuration is separate team work.

| Owner | Binding and integration work |
| --- | --- |
| Mothtar — Auth/Wallet, Catalog, Fraud | Authenticate bearer tokens from the owning account implementation; lock the payer wallet before the fraud decision and hold. Wallet owns ledger-derived balances, holds and movements; write audit rows through the shared kernel (`app/shared/audit.py`). Fraud counts committed amounts and new attempts in that same transaction (exclude the current reference from historical checks and exclude API replays); Catalog validates availability, normalizes fields, and marks customer-priced services. |
| Mazen — Fees, Notifications, CI/performance | Return a `Decimal` fee and any agent commission. Post the snapshot and its refund reversals with the caller's transaction. Accept each outbox event by ID in the supplied local session; own SMS/push fan-out, retries, deduplication and history. Failed notification handoff leaves the payment untouched and the original notice eligible for retry. |
| Yasser — Biller Integration/Reconciliation | The [adapter factory](../app/biller_integration/factory.py) and [biller configuration](../config/billers.yaml) provide the `pay` operation for `ELECTROCO` and `AQUACO`. The full port still needs inquiry, read-only status lookup, and a `TOPUPNET` adapter with callback authentication and URL configuration. For settlement, validate biller, reference and amount before submitting trusted evidence to `PaymentService.record_result(..., source="reconciliation")`. Flag terminal mismatches in Reconciliation. Never treat a missing row in an incomplete or unverified file as a refusal. |

**Authentication status:** [`AuthPort`](../app/payment_processing/contracts.py) is only a seam on this branch; there is no concrete token implementation, so user routes return `401` until the owning module binds one. Tests inject a fake authenticator. A27 assigns the decision to Mazen (the table above lists Mothtar), and a production implementation must not use static or development tokens.

Owners must use the supplied transaction for financial writes and audit rows, with no internal commits or external I/O. Audit rows are append-only and shared: `app/shared/audit.py` owns `AuditEntry` and `record_audit(...)` (ADR 004); payment lifecycle transitions, refund decisions, payment-side fee/notification handoffs and the Accounts & Wallet registration, agent, block/unblock and top-up operations already write rows. Catalog, Fraud and runtime configuration actions still need to add their rows when those modules are implemented. Agree a lock order (payment row, payer wallet, any platform accounts) and align UUIDs/schema revision numbering before merging branches. Confirm with the team how a customer is identified for agent-assisted payments and whether customers can request those refunds; this implementation authorizes the paying account, including an agent, and returns money to that wallet. Confirm how to handle refusal of a discretionary refund request, biller-side settlement of completed refunds, and an agent whose commission can no longer be reversed without a negative balance. The current API supports request and approval; failed compensations roll back with the request still pending.

## Verification

```sh
alembic upgrade head
PAYLINK_TEST_DATABASE_URL='<postgresql+psycopg test URL>' pytest --cov --cov-fail-under=70
```

The PostgreSQL integration suite creates a disposable schema per test and uses test-only implementations of owner ports. It runs the ElectroCo and AquaCo payment adapters against their mock ASGI apps for the 12-second payment and a definitive XML refusal. It switches ElectroCo to slow mode after preflight, at the payment call. The mock's special `00000012` meter currently triggers delay without being a registered customer; this flow uses the normal test meter and the documented slow control. The TopUpNet mock tests verify callback delivery and duplicates separately. The audit test maps every payment ledger movement to an audit action (NFR-5), and unit tests prove audit entries cannot be updated or deleted through the application. Full-stack payment, SMS/push delivery and settlement verification require the remaining owner bindings.
