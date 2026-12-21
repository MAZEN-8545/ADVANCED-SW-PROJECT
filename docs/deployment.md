# Deployment and rollback guide

This guide describes the local Docker Compose deployment used for demos, CI smoke
checks and review, plus the operator notes for upgrading and rolling back. It
does not claim that Docker, RabbitMQ, PostgreSQL or k6 were run in the current
development environment: those tools were unavailable when this document was
written. The commands below are the ones CI and reviewers should execute. See
[`deployment-comparison.md`](deployment-comparison.md) for local outbox mode
versus Compose RabbitMQ mode and production trade-offs.

## 1. Prerequisites

- Docker Engine with Docker Compose v2 (`docker compose`).
- Git checkout of the repository root (the directory containing `docker-compose.yml`).
- Host ports `8000` (API), `5432` (PostgreSQL), `5672` (RabbitMQ), `9001`
  (ElectroCo), `9002` (AquaCo) and `9003` (TopUpNet) available. Remove the
  database, broker and mock port mappings in production.

## 2. Start the local stack

```sh
docker compose up --build -d --wait
docker compose ps
curl -fsS http://localhost:8000/health
```

`docker compose up --build` builds the API image and the shared mock-biller image,
starts PostgreSQL with a named `pgdata` volume, starts RabbitMQ, starts the three
mock billers (`electroco`, `aquaco`, `topupnet`), and starts the `app` service.
The Compose `app` service waits for the database, RabbitMQ and all mock billers to
become healthy.

The API container entrypoint is [`scripts/entrypoint.sh`](../scripts/entrypoint.sh):

1. `alembic upgrade head` applies all migrations; failure stops the container.
2. `python scripts/seed_demo.py` calls the idempotent demo catalog seed. It creates
   only missing `ELECTROCO`/`electroco-prepaid`, `AQUACO`/`aquaco-water` and
   `TOPUPNET`/`topupnet-mobile` rows and their required input fields; it never edits
   existing catalog rows or existing configuration.
3. `uvicorn app.main:app --host 0.0.0.0 --port 8000` starts the API, which also starts
   the payment and notification background workers in its lifespan. In Compose the
   API sets `BROKER_ENABLED=true`, so the lifespan starts the outbox relay and broker
   consumer as well and the payment worker leaves notification handoff to them.

The mock services use one uvicorn worker each. The API shares one PostgreSQL database
with the modules (modular monolith). Notification events use the transactional outbox
and, when `BROKER_ENABLED=true`, a RabbitMQ bridge; outside Compose the default is
`BROKER_ENABLED=false`, which keeps the local outbox handoff with no broker required.

### RabbitMQ bridge

Compose publishes RabbitMQ on host port `5672` with the development guest credentials
and sets `BROKER_URL=amqp://guest:guest@rabbitmq:5672/%2F` for the API. The bridge uses a
durable topic exchange (`paylink.events`) and durable queue (`paylink.notifications`)
bound to routing key `payment.notification.requested`, plus a durable dead-letter
exchange/queue (`paylink.dlx` -> `paylink.notifications.dlq`). Events are versioned
(`version: 1`) and carry the stable notification outbox ID.

| Setting | Default | Purpose |
| --- | --- | --- |
| `BROKER_ENABLED` | `false` (Compose `true`) | Enables the relay and consumer workers and disables the payment worker's local notification handoff. |
| `BROKER_URL` | `amqp://guest:guest@localhost:5672/%2F` | RabbitMQ AMQP URL; Compose uses host `rabbitmq`. |
| `BROKER_EXCHANGE` / `BROKER_NOTIFICATION_ROUTING_KEY` | `paylink.events` / `payment.notification.requested` | Durable topic exchange and routing key. |
| `BROKER_NOTIFICATION_QUEUE` | `paylink.notifications` | Durable notification queue bound to the routing key. |
| `BROKER_DLX` / `BROKER_DLQ_ROUTING_KEY` / `BROKER_DLQ` | `paylink.dlx` / `payment.notification.dead` / `paylink.notifications.dlq` | Dead-letter exchange, key and queue configured on the main queue; malformed, mismatched or exhausted messages are rejected without requeue into this queue. |
| `BROKER_WORKER_POLL_SECONDS` / `BROKER_BATCH_SIZE` | `1` / `20` | Relay and consumer polling cadence and batch limit. |
| `BROKER_CLAIM_LEASE_SECONDS` / `BROKER_PUBLISH_RETRY_SECONDS` | `30` / `5` | Outbox relay claim lease and delay before retrying a failed publish. |
| `BROKER_CONSUMER_MAX_RETRIES` | `3` | Consumer retries after the first failure (four total attempts); retries republish with `x-retry-count`, then the next failure rejects to the DLQ. |
| `BROKER_PREFETCH_COUNT` / `BROKER_CONNECT_TIMEOUT_SECONDS` | `20` / `5` | Channel prefetch and AMQP connection socket timeout. |

The relay claims due outbox rows with a row lock and lease, publishes persistent
messages with publisher confirms, and marks the row published only after the confirm.
The consumer writes the `broker_processed_messages` inbox row, Notification rows,
deletion of the outbox row and a `NOTIFICATION_HANDED_OFF` audit row in one database
transaction before acknowledging the broker message. Duplicate or redelivered events
with the same stable ID are therefore acknowledged without creating duplicate
notifications. See [ADR 002](adr/002-module-communication.md) and
[ADR 005](adr/005-notifications-template-and-delivery-contract.md).

## 3. Configuration and secrets

| Variable | Default / example | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://paylink:...@db:5432/paylink` | Use the Compose service name `db` inside containers; `.env.example` uses `localhost` for host runs. |
| `AUTH_TOKEN_SECRET` | Dev-only value in `docker-compose.yml` | Must be at least 32 characters and must be replaced in any shared/deployed environment. Without it, protected routes fail closed with `503` and customers cannot obtain tokens. |
| `AUTH_TOKEN_TTL_SECONDS` | `3600` in Compose; model default `300` | Bearer-token lifetime. |
| `BILLERS_CONFIG` | `config/billers.yaml` | Optional path override; Compose uses the default with service hostnames `electroco`, `aquaco`, `topupnet` and `paylink`. |
| `PAYLINK_BILLER_TOPUPNET_CALLBACK_SECRET` / `TOPUPNET_CALLBACK_SECRET` | Dev secret in `config/billers.yaml` | Override the TopUpNet callback signing key together with the mock secret in a real deployment. |
| `BROKER_ENABLED` / `BROKER_URL` | `false` / `amqp://guest:guest@localhost:5672/%2F`; Compose sets `true` and host `rabbitmq` | Optional RabbitMQ notification bridge; see the RabbitMQ bridge settings above. Keep `false` for local mode without a broker. |
| `PAYLINK_TEST_DATABASE_URL` | unset in production | Only for the PostgreSQL integration/concurrency test suites; never point it at production data. |
| `PAYLINK_TEST_BROKER_URL` | unset by default | Set to a disposable RabbitMQ AMQP URL to run `tests/integration/test_broker_integration.py`; CI provides one. Never point it at production queues. |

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
Migration `0017_admin_accounts` creates the separate `admin_accounts` table. After it has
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
- The Compose stack checks RabbitMQ with `rabbitmq-diagnostics -q ping`; the API waits
  for that health check before starting. Useful live checks:
  `docker compose exec rabbitmq rabbitmq-diagnostics -q ping` and
  `docker compose exec rabbitmq rabbitmqctl list_queues name messages consumers`.
  The main queue is `paylink.notifications` and the dead-letter queue is
  `paylink.notifications.dlq`; while the stack is idle both should normally have zero
  messages.
- To run the opt-in real RabbitMQ transport test (round trip, publisher confirm,
  ack and reject/DLQ cleanup), set `PAYLINK_TEST_BROKER_URL` to a disposable broker,
  for example `PAYLINK_TEST_BROKER_URL=amqp://guest:guest@localhost:5672/%2F pytest
  tests/integration/test_broker_integration.py`. It creates and deletes uniquely named
  test queues/exchanges so it can run against a disposable broker.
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
2. Review new files in `migrations/versions/` and the release notes; the current
   head is `0017_admin_accounts` (following `0016_inquiry_customer_details`,
   `0015_account_password_hash`, `0014_broker`, `0013_notifications`,
   `0012_reconciliation`, `0011_fraud_checks`, `0009_platform_account`,
   `0006_audit_log` and the earlier baseline migrations). Migrations `0014`-`0017`
   are additive:
   - `0014_broker` adds the broker inbox table `broker_processed_messages` and the
     outbox relay columns/index on `payment_notification_outbox`.
   - `0015_account_password_hash` adds the nullable `accounts.password_hash` column.
     Pre-existing accounts keep `NULL` password hashes and cannot sign in until an
     operator provisions their password.
   - `0016_inquiry_customer_details` adds persisted biller customer name and currency
     columns on inquiries (the bill amount is already stored on inquiries).
   - `0017_admin_accounts` creates `admin_accounts` for persistent Admin Portal staff.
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
   confirm newly started workers process due outbox/retry work. When the broker is
   enabled, also confirm the relay/consumer logs and that `paylink.notifications` and
   `paylink.notifications.dlq` drain/remain empty during normal traffic.
5. To run tests and migrations outside Compose:

```sh
alembic upgrade head
PAYLINK_TEST_DATABASE_URL='<disposable postgresql+psycopg URL>' \
  pytest --cov --cov-fail-under=70
```

To include the RabbitMQ transport test, also set
`PAYLINK_TEST_BROKER_URL='<disposable amqp URL>'`.

Never point `PAYLINK_TEST_DATABASE_URL` or `PAYLINK_TEST_BROKER_URL` at a shared or
production system: the integration fixtures create/drop disposable schemas and
uniquely named test queues/exchanges on the configured broker.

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
- **Broker rollback:** the broker is optional. Set `BROKER_ENABLED=false` and restart
  the API container to return to the local outbox handoff without requiring RabbitMQ;
  remove the RabbitMQ service/URL from the deployment if it is no longer used. Migration
  `0014_broker.py` (revision `0014`) is additive (new columns and the broker inbox
  table), so an application rollback to the previous image does not require a schema
  downgrade. Do not drop the
  migration tables/columns as an emergency step; restore the pre-upgrade backup if a
  full schema rollback is required. Check `payment_notification_outbox` for pending rows
  and `paylink.notifications.dlq` for undelivered events before switching modes.
- **Mock state:** mock billers are in-memory. `POST /control/reset` resets failure
  modes (including any settlement mismatch override), and ElectroCo's
  `POST /control/reset_state` clears its recorded payments, settlement rows and bulk
  meters. A container restart also clears in-memory mock state.

## 7. Production notes and known limitations

- The Compose setup publishes PostgreSQL, RabbitMQ and mock-biller ports for local
  testing. Remove the mock `ports:` mappings and database/broker host publishing in
  production, and provide a strong secret for `AUTH_TOKEN_SECRET`. The Compose RabbitMQ
  guest credentials are development-only. Never deploy with the dev-only secret or
  hard-code Admin Portal credentials: provision staff with `scripts/create_admin.py`
  after migrations and protect `admin_accounts` with normal database access controls.
  Admin Portal staff accounts are separate from customer accounts.
- SMS, Push and Email all use simulated providers in this phase
  (`SimulatedSmsProvider`, `SimulatedPushProvider`, `SimulatedEmailProvider`) and are
  composed for payment events. See
  [ADR 005](adr/005-notifications-template-and-delivery-contract.md) for the delivery
  contract and pending team approvals. Email requires a recipient email address on the
  account; otherwise the simulated email delivery is retried and eventually marked
  `UNDELIVERED`, while SMS and Push can still succeed.
- Mock biller settlement CSV endpoints are implemented for ElectroCo, AquaCo and
  TopUpNet, and `scripts/reconcile_settlements.py` downloads and reconciles them for
  a nightly cron/Kubernetes CronJob. NetCo batch billing (US-37, optional) remains a
  contract without a mock implementation; see [mock biller contracts](mock-billers.md).
- RabbitMQ is included in Compose for the demo/CI stack and is optional via
  `BROKER_ENABLED`. Compose runs a single development RabbitMQ node without TLS; a
  production deployment should use a managed/HA RabbitMQ cluster, a dedicated vhost and
  user with TLS, restrict the management surface, and monitor queue depth, unacked
  messages, outbox rows with `published_at IS NULL`/expired leases and the dead-letter
  queue `paylink.notifications.dlq`. Multiple API replicas may run the relay and
  consumer: relay claims use row locks/leases, and consumers deduplicate through the
  `broker_processed_messages` inbox before acknowledging. See
  [`deployment-comparison.md`](deployment-comparison.md) for the trade-offs between
  local outbox mode and RabbitMQ mode.
- The NFR-2 k6 scenario is defined in
  [`tests/performance/electroco_payments.js`](../tests/performance/electroco_payments.js)
  but no measured throughput/latency result is claimed here.
