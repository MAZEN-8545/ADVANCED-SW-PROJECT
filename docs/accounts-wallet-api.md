# Accounts & Wallet API

The Accounts & Wallet module owns customer and agent accounts, wallet balances derived
from ledger entries, simulated top-ups, account blocks and the simulated customer
verification upgrade. Routes are registered once by `create_app()`; the interactive
schema is available at `/docs` and `/openapi.json`.

## Account reads and effective status

`GET /accounts/me` and `GET /accounts/{account_id}` return `AccountResponse` (and agent
creation/reads return the inherited `AgentResponse`). The response includes `status`,
`block_reason` and `blocked_until`, and account creation routes use the same projection.

- `status` is the effective status at response time, computed from
  `Account.is_blocked_at()` using one current UTC timestamp per response rather than from
  the raw persisted `status` column. The ORM entity is not mutated by reads.
- A permanent block returns `status: "BLOCKED"`, the stored `block_reason`, and
  `blocked_until: null`.
- An active temporary block (`blocked_until` in the future) returns `status: "BLOCKED"`,
  the stored `block_reason`, and the UTC `blocked_until`.
- An expired temporary block (`blocked_until` in the past) returns `status: "ACTIVE"` while
  retaining the last `block_reason` and the past UTC `blocked_until` as metadata. The
  persisted row may still say `BLOCKED`; effective status is what clients should use for
  current restrictions, while `block_reason`/`blocked_until` explain the historical block.

## Verification upgrade (US-02 / FR-2)

`POST /accounts/me/verification-requests` lets an authenticated customer request a
simulated verification check. The check is immediate and deterministic (A14): no identity
documents are stored and there is no support approval step.

| Method and path | Caller | Contract |
| --- | --- | --- |
| `POST /accounts/me/verification-requests` | Customer | Body: `{"simulated_outcome":"approved"\|"rejected"}`. Returns `200` with `outcome`, `verification_level` and `reason`. |

- The target account always comes from the authenticated `Principal.account_id`; the
  body cannot supply an account id, actor id or role.
- The request body is strict: only `simulated_outcome` with the exact lowercase values
  `approved` or `rejected` is accepted. Missing, unknown, differently cased or extra
  fields return `422`.
- Only `CUSTOMER` accounts may use the route. Agent and platform accounts are rejected
  with `403`.
- An approved request on a `BASIC` customer changes the persisted level to `VERIFIED`,
  returns `{"outcome":"approved","verification_level":"VERIFIED","reason":null}` and appends
  exactly one `ACCOUNT_VERIFICATION_UPGRADED` row through the shared audit seam with the
  authenticated customer as actor and the previous/new levels in `details`.
- A rejected request returns `200` with `{"outcome":"rejected","verification_level":"BASIC",
  "reason":"simulated verification was rejected"}`, leaves the account unchanged and writes
  no upgrade audit row.
- An already `VERIFIED` customer receives the idempotent approved response for either
  simulated outcome, with no state change and no additional audit row.
- A blocked customer (permanent block or a temporary block whose `blocked_until` is still in
  the future) is rejected with `403 account blocked`, matching A24; an expired temporary
  block no longer blocks the upgrade.

### Authorization and errors

Authentication reuses the injected `AuthPort` seam (`application.state.auth`); tests
provide a fake through `create_app(auth=...)`.

| Situation | Response |
| --- | --- |
| No or invalid bearer token | `401` |
| Authenticated role is not `customer` | `403 {"detail": "customer role required"}` |
| Customer principal whose account does not exist | `404 {"detail": "account not found"}` |
| Customer principal attached to an agent or platform account | `403 {"detail": "only customers can request verification upgrades"}` |
| Account is blocked | `403 {"detail": "account blocked"}` |
| Invalid request body | `422` |

### Transaction and daily-limit boundary

`request_verification_upgrade()` is transaction-neutral: it never commits or rolls back.
The HTTP route commits after the service succeeds, so the account update and the audit row
share the caller-owned transaction and roll back together on failure.

Accounts & Wallet does not enforce daily payment limits. The upgraded level is persisted
for Fraud Checks to read on the next payment, where the `verified` limit
(`30000.00` EGP, compared with `5000.00` EGP for `basic` in `config/business_rules.yaml`)
applies. Fraud Checks is implemented: `DailyLimitCheck` reads the account level and
sums committed bill amounts for the Cairo business day, excluding the fee (A2-A5).

## Account blocking (US-26 / FR-21)

`POST /accounts/{account_id}/block` and `POST /accounts/{account_id}/unblock` let an
authenticated support employee or administrator stop and restore an account. Both roles
are accepted through the existing `STAFF_ROLES` convention (`support`, `admin`).

| Method and path | Caller | Contract |
| --- | --- | --- |
| `POST /accounts/{account_id}/block` | Support or admin | Body: `{"reason":"suspected fraud"}` for a permanent block, or add `"blocked_until":"<ISO-8601 timestamp with timezone>"` for a temporary block. Returns `200` with `id`, `status`, `block_reason` and `blocked_until`. |
| `POST /accounts/{account_id}/unblock` | Support or admin | No request body. Returns `200` with the same fields; `status` is `ACTIVE` and `block_reason`/`blocked_until` are `null`. |

- The acting account and role come only from the authenticated `Principal`; the route
  passes `staff.account_id` and `staff.role` to the service and audit seam. Block request
  bodies are strict (`extra="forbid"`), so forged `account_id`, `actor_id`, `actor_role`,
  `status` or unknown fields return `422`.
- `reason` is required, trimmed, non-empty and at most 200 characters (the database column
  limit).
- Absent `blocked_until` creates a permanent block. A present `blocked_until` must be an
  ISO-8601 timestamp with a timezone and in the future; it creates a temporary block.
  `Account.is_blocked_at()` treats a temporary block as restricting operations only while
  `blocked_until > now`, even though the stored status remains `BLOCKED`; after expiry the
  account can top up and request verification again without a manual unblock. Permanent
  blocks have no expiry and remain effective until unblocked.
- A block on an account that is already effectively blocked (including a temporary block
  whose expiry is still in the future) returns `409 {"detail":"account is already blocked"}`
  and leaves the existing reason, expiry and audit history untouched. Once a temporary block
  has expired, a new block may replace it.
- Unblocking an account that is not effectively blocked (an active account or a temporary
  block that has already expired) returns `409 {"detail":"account is not blocked"}` with no
  audit row. Repeated blocks and unblocks therefore never create duplicate audit entries.
- Each successful block appends one `ACCOUNT_BLOCKED` row through the shared audit seam with
  the authenticated staff actor, object type `account`, the trimmed reason and
  `details.blocked_until` (`null` for a permanent block). Each successful unblock appends one
  `ACCOUNT_UNBLOCKED` row with the authenticated staff actor and
  `details.previous_reason`. Validation failures, `401`/`403`/`404`/`409` responses and
  repeated transitions write no audit row.

### Account blocking authorization and errors

| Situation | Response |
| --- | --- |
| No or invalid bearer token | `401` |
| Authenticated role is not `support` or `admin` | `403 {"detail": "staff role required"}` |
| Target account does not exist | `404 {"detail": "account not found"}` |
| Account is already effectively blocked | `409 {"detail": "account is already blocked"}` |
| Account is not effectively blocked on unblock | `409 {"detail": "account is not blocked"}` |
| Invalid reason, expiry or extra request field | `422` |

### Account blocking transaction boundary and integration

`block_account()` and `unblock_account()` are transaction-neutral: they never commit or
roll back. Each HTTP route commits after the service succeeds, so the account state change
and its audit row share the caller-owned transaction and roll back together on failure.
The services lock the account row (`SELECT ... FOR UPDATE`, refreshing any identity-map
state) before checking mutable block state, so concurrent block/block, unblock/unblock and
block/unblock requests serialize to one valid outcome and one audit row per transition.
The same locking protects concurrent verification upgrades.

Blocked accounts can still read their balance and transaction history (A24). Top-ups and
the US-02 verification upgrade reject them with `403 {"detail":"account blocked"}`; an
expired temporary block no longer does so. Reaction to a blocked payment is owned by
Payment Processing and Fraud Checks: Payment Processing delegates rejection to
`FraudPort.rejection_reason(...)`, and `BlockedAccountCheck` returns `"account blocked"`
before any hold is created. The payment is therefore `Rejected` with that reason and works
again after unblocking; this is covered by the Fraud Checks and payment integration tests.

Temporary `blocked_until` semantics also support the 10-minute block described by US-24 /
A11. `VelocityCheck` counts attempts in the sliding 60-second window (excluding idempotent
replays), rejects the sixth, and calls `block_account(..., reason="velocity limit exceeded",
blocked_until=now + 10 minutes)`. The automatic block writes the same `ACCOUNT_BLOCKED`
audit row as a support block, with the system caller.

## Wallet top-ups, replay and limits

- `POST /wallet/top-ups/card` accepts the existing payer roles (`customer` and `agent`).
  Agent-role card top-ups remain authorized and fund the authenticated agent's own wallet,
  recording the agent as initiator and audit actor; restricting this would be a separate
  product decision.
- `POST /wallet/top-ups/agent` is agent-only and moves agent cash to the named customer in
  one transaction after checking both accounts.
- Idempotency replay precedes the blocked-account check. Repeating a previously successful
  card top-up with the same idempotency key and payload while the customer is blocked, or
  repeating a successful agent-cash top-up while the customer or agent is blocked, returns
  the original stored result without new ledger movement or audit rows. A new idempotency
  key while an involved account is blocked is still rejected with
  `403 {"detail":"account blocked"}`.
- Services never commit or roll back; routes commit after success so the top-up row, ledger
  entries and audit row share one transaction. If audit writing fails, the request rolls
  back all top-up, ledger and audit changes.
- There is no business-level maximum wallet balance (A29). Large representable amounts can
  accumulate across top-ups, and balances remain ledger-derived `Decimal` sums. The
  `NUMERIC(14,2)` database storage and Pydantic `max_digits=14, decimal_places=2` request
  validation impose a per-entry representation boundary: amounts outside that precision or
  with more than two decimal places are rejected with `422`, which is a storage/validation
  limit rather than a wallet balance cap.

## Verification scope and hard-case evidence

Unit tests run on isolated in-memory SQLite with the injected fake auth port. They cover
registration, agent creation, verification, blocking, top-ups, ledger/hold/capture/refund
arithmetic, audit behavior, OpenAPI and HTTP error mapping. SQLite cannot exercise
`SELECT ... FOR UPDATE`, caller-session recovery after a concurrent unique violation, or
PostgreSQL `NUMERIC(14,2)` and named constraints, so those paths are covered by
PostgreSQL integration tests that run only when `PAYLINK_TEST_DATABASE_URL` is set to a
dedicated disposable database. Each test creates a unique schema and drops only that
schema; these integration fixtures use `Base.metadata.create_all` for the isolated tables
rather than applying Alembic migrations.

Live verification was completed against a separate disposable `postgres:16-bookworm`
container on `127.0.0.1:55432` (database/user `paylink_test`), not the dev compose service
or its volume. `tests/integration/test_account_concurrency.py` (6 tests),
`test_wallet_concurrency.py` (7), `test_fee_settlement.py` (3) and
`test_biller_catalog.py` (7) passed (23 total); the full `tests/integration` suite also
passed (52 tests). The Accounts & Wallet tests prove:

- concurrent duplicate customer and agent registration translates the unique-phone
  violation into the domain error while keeping the loser's caller-owned session usable;
  counts and audit rows are exact and a replacement registration can commit;
- concurrent block/unblock/verification transitions serialize through row locks with one
  winner and one audit row per transition;
- concurrent holds, captures, refunds and agent top-ups cannot overdraw a wallet, including
  duplicate top-up idempotency replay and conflicting-payload conflict;
- duplicate fee/commission settlement posts once and settlement/reversal conserve money.

### Hard-case coverage and remaining gaps

- **HC-4 (concurrent payments never overdraw):** Accounts & Wallet's owned contribution is
  verified on PostgreSQL by `test_concurrent_holds_cannot_overspend` (simultaneous holds
  against a balance that can fund only one), `test_concurrent_agent_top_ups_cannot_overdraw_the_agent`,
  and the hold/capture/refund serialization tests. The end-to-end payment scenario belongs
  to Payment Processing; its existing integration tests (`test_payment_processing.py`, not
  modified here) also passed in the full PostgreSQL run, but this module does not claim
  ownership of the payment lifecycle.
- **HC-8 (add a biller without changing existing modules):** Catalog is data-driven; adding
  a biller uses the existing biller/service/input-field writes, and adapter registration
  lives in `app/biller_integration/factory.py` (`_REGISTRY`) plus `config/billers.yaml`.
  `tests/hard_cases/test_hc8_add_biller.py` now registers a throwaway fourth biller and
  reaches the full payment path without changing files outside the adapter,
  registration/config and tests (the payment-path case requires PostgreSQL).
- **Unique constraint naming:** PostgreSQL enforces uniqueness for `accounts.phone_number`
  and `wallets.account_id`, but migration `0003`/models define these two as unnamed
  constraints (`unique=True`). Renaming them would require changing shared migration schema
  and was left unchanged; integration tests do not depend on their names.
- **Top-up idempotency scope (A9):** The unique constraint is
  `(wallet_id, idempotency_key)` and is shared across card and agent-cash top-ups.
  Requirements specify per-customer and per-endpoint idempotency; changing the scope would
  be a product/schema change and was left unchanged. Replay/conflict tests therefore
  exercise the existing wallet-level scope.
- **Fraud Checks dependency:** blocked-account payment rejection, daily-limit enforcement
  and velocity-triggered temporary blocks remain in the teammate-owned Fraud Checks stub,
  as described above.
