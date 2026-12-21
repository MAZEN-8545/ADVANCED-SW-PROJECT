# Deployment and rollback guide

This guide describes the local Docker Compose deployment used for demos, CI smoke
checks and review, plus the operator notes for upgrading and rolling back. It does
not claim that Docker, PostgreSQL or k6 were run in the current development
environment: those tools were unavailable when this document was written. The
commands below are the ones CI and reviewers should execute.

## 1. Prerequisites

- Docker Engine with Docker Compose v2 (`docker compose`).
- Git checkout of the repository root (the directory containing `docker-compose.yml`).
- Host ports `8000` (API), `5432` (PostgreSQL), `9001` (ElectroCo), `9002` (AquaCo)
  and `9003` (TopUpNet) available. Remove the mock port mappings in production.

## 2. Start the local stack

```sh
docker compose up --build -d --wait
docker compose ps
curl -fsS http://localhost:8000/health
```

`docker compose up --build` builds the API image and the shared mock-biller image,
starts PostgreSQL with a named `pgdata` volume, starts the three mock billers
(`electroco`, `aquaco`, `topupnet`), and starts the `app` service.

The API container entrypoint is [`scripts/entrypoint.sh`](../scripts/entrypoint.sh):

1. `alembic upgrade head` applies all migrations; failure stops the container.
2. `python scripts/seed_demo.py` calls the idempotent demo catalog seed. It creates
   only missing `ELECTROCO`/`electroco-prepaid`, `AQUACO`/`aquaco-water` and
   `TOPUPNET`/`topupnet-mobile` rows and their required input fields; it never edits
   existing catalog rows or existing configuration.
3. `uvicorn app.main:app --host 0.0.0.0 --port 8000` starts the API, which also starts
   the payment and notification background workers in its lifespan.

The mock services use one uvicorn worker each. The API shares one PostgreSQL database
with the modules (modular monolith); there is no broker in this phase (ADR 002).

## 3. Configuration and secrets

| Variable | Default / example | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://paylink:...@db:5432/paylink` | Use the Compose service name `db` inside containers; `.env.example` uses `localhost` for host runs. |
| `AUTH_TOKEN_SECRET` | Dev-only value in `docker-compose.yml` | Must be at least 32 characters and must be replaced in any shared/deployed environment. Without it, protected routes fail closed with `503` and customers cannot obtain tokens. |
| `AUTH_TOKEN_TTL_SECONDS` | `3600` in Compose; model default `300` | Bearer-token lifetime. |
| `BILLERS_CONFIG` | `config/billers.yaml` | Optional path override; Compose uses the default with service hostnames `electroco`, `aquaco`, `topupnet` and `paylink`. |
| `PAYLINK_BILLER_TOPUPNET_CALLBACK_SECRET` / `TOPUPNET_CALLBACK_SECRET` | Dev secret in `config/billers.yaml` | Override the TopUpNet callback signing key together with the mock secret in a real deployment. |
| `PAYLINK_TEST_DATABASE_URL` | unset in production | Only for the PostgreSQL integration/concurrency test suites; never point it at production data. |

Static business rules and notification/worker settings live in
[`config/business_rules.yaml`](../config/business_rules.yaml). Runtime FR-24 fee and
limit changes are stored in PostgreSQL through `/api/admin/fees` and
`/api/admin/limits` and cached for at most 60 seconds per process.

Demo request:

```sh
curl -s -X POST localhost:8000/accounts/customers \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","password":"CorrectHorse1!","display_name":"Demo"}'
curl -s -X POST localhost:8000/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","password":"CorrectHorse1!"}'
```

### Admin Portal provisioning and login

There is no public admin registration and no default/hard-coded admin credential.
Migration `0016_admin_accounts` creates the separate `admin_accounts` table. After it has
been applied, provision the first Administrator account inside the running container.
The password is prompted without echo, or read from a named environment variable so it
need not appear in shell history:

```sh
docker compose exec app python scripts/create_admin.py \
  --username admin --display-name "Local Admin"
# Non-interactive:
docker compose exec -e PAYLINK_ADMIN_PASSWORD='choose-a-strong-password' app \
  python scripts/create_admin.py --username ops.admin --display-name "Operations Admin" \
  --role admin --password-env PAYLINK_ADMIN_PASSWORD
# A support account is confined to the support refund queue:
docker compose exec -e PAYLINK_ADMIN_PASSWORD='choose-a-strong-password' app \
  python scripts/create_admin.py --username support --display-name "Support Desk" \
  --role support --password-env PAYLINK_ADMIN_PASSWORD
```

The script only stores a salted PBKDF2-HMAC-SHA256 hash, never prints the password or
hash, refuses duplicate usernames unless `--update` is explicitly passed, and does not
apply migrations. Sign in to the Admin Portal frontend at `/admin/login` (for example
`http://localhost:5173/admin/login` during development) with the provisioned username
and password; this calls `POST /auth/admin/token`. Support staff are redirected to and
confined to the refund queue, while Administrators can reach the dashboard, customer,
agent, payment, read-only refund, catalog, fee/commission, limits/fraud and audit pages.
Admin sessions use separate browser storage and bearer tokens from customer sessions.

For local development only, `scripts/issue_token.py --role admin|support` can still mint
a legacy staff token directly from `AUTH_TOKEN_SECRET`; it does not create a persistent
staff account for the Admin Portal login.

## 4. Health and smoke checks

- `GET /health` checks the database with `SELECT 1`. It returns `200` with
  `{"status":"ok","database":"up","version":"0.1.0"}` when healthy, or `503` with
  `status: "degraded"` when the database is down.
- `GET /openapi.json` and `/docs` expose the API contract.
- The CI Docker job builds the image, runs `docker compose up -d --build --wait`,
  curls `/health`, then tears the stack down with `docker compose down -v`.
- The mock billers expose health checks in Compose and their control endpoints on
  ports `9001`-`9003`. The additive ElectroCo `POST /control/meters` and
  `POST /control/reset_state` endpoints support the NFR-2 load scenario.
- Each mock biller exposes `GET /settlements/latest` in the common settlement CSV
  format and supports the `settlement_mismatch` control mode; `POST /control/reset`
  clears the override.
- Run the nightly settlement download/import job inside the app environment:
  `docker compose exec app python scripts/reconcile_settlements.py --date YYYY-MM-DD`
  (omit `--biller` to reconcile every configured biller, or repeat `--biller CODE`).
  It fetches `GET /settlements/latest`, commits one report per biller, and exits
  non-zero if any biller download/reconciliation failed. Schedule it externally as a
  nightly cron/Kubernetes CronJob; there is no in-process scheduler.

## 5. Upgrade procedure

1. Take a PostgreSQL backup (for example `pg_dump -Fc`) before applying migrations.
2. Review new files in `migrations/versions/` and the release notes; the current
   head is `0016_admin_accounts` (following `0015_inquiry_customer_details`,
   `0014_account_password_hash`, `0013_notifications`, `0012_reconciliation`,
   `0011_fraud_checks`, `0009_platform_account`, `0006_audit_log` and the earlier
   baseline migrations). Migrations `0014`-`0016` are additive:
   - `0014_account_password_hash` adds the nullable `accounts.password_hash` column.
     Pre-existing accounts keep `NULL` password hashes and cannot sign in until an
     operator provisions their password.
   - `0015_inquiry_customer_details` adds persisted biller customer name and currency
     columns on inquiries (the bill amount is already stored on inquiries).
   - `0016_admin_accounts` creates `admin_accounts` for persistent Admin Portal staff.
     Provision staff only after this migration has been applied, using
     `scripts/create_admin.py` (see section 3).
   These migrations are not applied by runtime application code or provisioning
   scripts; follow the explicit deployment migration step below (the Compose entrypoint
   also runs `alembic upgrade head`). Do not start the stack expecting to skip migration
   review.
3. Rebuild and recreate the API container (`docker compose up --build -d --wait`).
   The entrypoint applies `alembic upgrade head` before starting uvicorn; if a
   migration fails the container exits and the old container is not replaced.
4. Verify `/health`, run a read-only spot check of the catalog and payments, and
   confirm newly started workers process due outbox/retry work.
5. To run tests and migrations outside Compose:

```sh
alembic upgrade head
PAYLINK_TEST_DATABASE_URL='<disposable postgresql+psycopg URL>' \
  pytest --cov --cov-fail-under=70
```

Never point `PAYLINK_TEST_DATABASE_URL` at a shared or production database: the
integration fixtures create and drop disposable schemas.

## 6. Rollback and restore

- **Application rollback:** deploy the previous image tag. The database schema is
  forward-only by default; if an older image expects an older schema, restore the
  matching database backup instead of relying on automatic downgrades. Alembic does
  not run `downgrade` in the entrypoint.
- **Database restore:** stop the API to avoid concurrent writes, restore the `pg_dump`
  into a fresh database/volume, point `DATABASE_URL` at it, start the stack and verify
  `/health` plus payment/ledger counts before re-enabling traffic. Do not delete the
  named `pgdata` volume as a rollback step; deleting volumes destroys all data.
- **Configuration rollback:** FR-24 fee/limit changes are audited. Restore a previous
  document with the corresponding `PUT /api/admin/fees` or `PUT /api/admin/limits`
  request (including a reason), or use the admin service methods in a reviewed
  maintenance script. Every write is versioned and audited.
- **Mock state:** mock billers are in-memory. `POST /control/reset` resets failure
  modes (including any settlement mismatch override), and ElectroCo's
  `POST /control/reset_state` clears its recorded payments, settlement rows and bulk
  meters. A container restart also clears in-memory mock state.

## 7. Production notes and known limitations

- The Compose setup publishes PostgreSQL and mock-biller ports for local testing.
  Remove the mock `ports:` mappings and database host publishing in production, and
  provide a strong secret for `AUTH_TOKEN_SECRET`. Never deploy with the dev-only
  secret or hard-code Admin Portal credentials: provision staff with
  `scripts/create_admin.py` after migrations and protect `admin_accounts` with normal
  database access controls. Admin Portal staff accounts are separate from customer
  accounts.
- SMS and Push use simulated providers in this phase; Email is interface-only. See
  [ADR 005](adr/005-notifications-template-and-delivery-contract.md) for pending
  team approvals.
- Mock biller settlement CSV endpoints are implemented for ElectroCo, AquaCo and
  TopUpNet, and `scripts/reconcile_settlements.py` downloads and reconciles them for
  a nightly cron/Kubernetes CronJob. NetCo batch billing (US-37, optional) remains a
  contract without a mock implementation; see [mock biller contracts](mock-billers.md).
- No message broker is deployed. The transactional outbox plus worker polling is the
  current integration mechanism; broker choice remains open per ADR 002.
- The NFR-2 k6 scenario is defined in
  [`tests/performance/electroco_payments.js`](../tests/performance/electroco_payments.js)
  but no measured throughput/latency result is claimed here.
