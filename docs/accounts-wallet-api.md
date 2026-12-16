# Accounts & Wallet API

The Accounts & Wallet module owns customer and agent accounts, wallet balances derived
from ledger entries, simulated top-ups, account blocks and the simulated customer
verification upgrade. Routes are registered once by `create_app()`; the interactive
schema is available at `/docs` and `/openapi.json`.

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
applies. Fraud Checks is still a package stub on this branch, so that reading and
enforcement remains an integration gap owned by Fraud Checks.
