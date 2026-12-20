# Phase 2 final report

**Date:** 2026-12-19 · **Branch:** `feature/final-completion-and-broker` (from `main` at `4d3febd`) · **Scope:** close the remaining Phase 2 implementation and documentation gaps (real RabbitMQ notification bridge, Email composition, demo-catalog fee alignment, global ledger↔audit evidence, deployment/demo docs), excluding optional NetCo batch billing (US-37).

## 1. Summary of completed work

| Area | Status | Evidence / notes |
| --- | --- | --- |
| Payment Processing lifecycle, idempotency, holds, callbacks, refunds, daily totals | Implemented | State and Command patterns in `app/payment_processing`, composition root in `app/main.py`; tests cover hard cases 1, 2, 3 and 6 plus refunds and ledger/audit consistency (hard case 7 is covered by reconciliation tests; see section 5). |
| Accounts & Wallet | Implemented by team | Registration, verification upgrade, blocking, card/agent top-ups, ledger and audit; see [`accounts-wallet-api.md`](accounts-wallet-api.md). Top-up audit rows now carry explicit non-empty reasons (`"simulated card top-up"`/`"card declined"` and `"agent cash top-up"`). |
| Biller Catalog + demo seed + fee alignment | Implemented + aligned | Admin/public API; `app/biller_catalog/demo_seed.py` and `scripts/seed_demo.py` run from `scripts/entrypoint.sh` after `alembic upgrade head`. Demo service IDs `electroco-prepaid`, `aquaco-water` and `topupnet-mobile` have explicit fee-rule aliases aligned with their category rules in `config/business_rules.yaml`, so a clean Compose checkout can inquire/pay without editing seed data. |
| Biller Integration | Implemented | ElectroCo v1/v2 JSON, AquaCo XML, TopUpNet async callbacks, `BillerGateway` inquiry/pay/query/verify, callback verification/dedupe; HC-8 test adds a throwaway fourth biller. |
| Fees & Commissions + FR-24 admin API | Implemented | `FeeStrategy` implementations, promotion/commission, `ConfiguredFeeService`, `/api/admin/fees` routes, shared audit rows and `FeeConfigAudit`. Fee-income audit rows now include reason `"biller confirmed"`. |
| Fraud Checks + FR-24 limits API | Implemented | `BlockedAccountCheck`, `SinglePaymentLimitCheck`, `DailyLimitCheck`, `VelocityCheck`; rejects blocked accounts with `"account blocked"`, enforces Cairo daily totals, creates the US-24 10-minute temporary block, and writes shared audit rows. `/api/admin/limits` routes update cached rules. |
| Notifications | Implemented (simulated delivery, all three channels) | SMS/Push/Email observers and simulated providers, templates, retry worker and `0013_notifications`; `EmailObserver(SimulatedEmailProvider())` is composed and dispatched alongside SMS and Push. See ADR 005 for pending approvals. |
| RabbitMQ broker bridge (optional) | Implemented + Compose/CI wired | `app/broker/` adds a real RabbitMQ transport (`pika==1.3.2`) with durable topic exchange/queue, dead-letter exchange/queue, persistent messages, publisher confirms, lease-based outbox relay, versioned `payment.notification.requested` envelope, idempotent inbox consumer, manual ack after commit, retry headers and DLQ. Migration `0014_broker.py` (revision `0014`) adds `broker_processed_messages` and relay columns/index. Local default remains `BROKER_ENABLED=false` (existing outbox handoff). |
| Audit trail / NFR-5 | Implemented + global consistency test | Shared append-only `audit_log` (`app/shared/audit.py`), module wiring and reasons. `tests/unit/shared/test_ledger_audit_consistency.py` drives real wallet/payment flows on SQLite and proves every ledger entry (all eight `LedgerEntryType` values) maps to matching audit actions with actor role, timestamp and non-empty reason, with zero unmatched entries. |
| Reconciliation | Implemented | CSV parser/compare/service, support report/review APIs, `Unknown` resolution through `PaymentService.apply_result`, flagged-only differences for hard case 7, and `scripts/reconcile_settlements.py` for nightly download/import. |
| Mock billers | Existing contracts + settlement + ElectroCo load controls | Implemented `GET /settlements/latest` and `settlement_mismatch` on ElectroCo, AquaCo and TopUpNet, plus `POST /control/meters` and `POST /control/reset_state` for the NFR-2 scenario; default payment behavior unchanged. NetCo optional batch mock remains unimplemented (US-37). |
| Deployment, docs and demo material | Added/updated | [`deployment.md`](deployment.md), [`deployment-comparison.md`](deployment-comparison.md), [`demo-script.md`](demo-script.md), README, `.env.example`, requirements, payment API and ADRs 002/004/005. Docker Compose and CI include RabbitMQ. Actual 8-minute video recording was not produced; the runnable demo script is the artifact. |

## 2. FR-24 admin configuration details

- Admin routes reuse the exact `ConfiguredFeeService` and `ConfiguredFraudService`
  instances bound into `PaymentPorts`, so caches, repositories and caller-owned
  transactions are shared with the payment path.
- Every route requires an `admin` bearer token. The actor comes only from the
  authenticated `Principal`; bodies are strict (`extra="forbid"`), reasons are
  trimmed non-empty strings of at most 200 characters, and money values must be
  decimal strings (JSON numbers are rejected).
- Writes commit only after both the configuration update and shared audit row
  succeed; domain validation errors roll back and return `422`. Unbound configuration
  services return `503`.
- Fee changes write both `FeeConfigAudit` and a shared `AuditEntry` with
  `object_type="fee_config"`, the configuration version and payload/previous payload
  (actions `FEE_RULE_CHANGED`, `PROMOTION_CHANGED`, `COMMISSION_CHANGED`,
  `CONFIG_REPLACED`). Limit/velocity changes write a shared `AuditEntry` with
  `action="ADMIN_LIMIT_CHANGED"` and `object_type="fraud_config"`.
- Cache invalidation is immediate in the writing process and expires within 60
  seconds in other processes (US-29/NFR-8).

## 3. Notifications, Email and the RabbitMQ bridge

### Notifications and Email

- Payment Processing stages outbox notices; the default local mode has
  `NotificationWorker` hand them to `NotificationService` in a savepoint after the
  payment transaction. A handoff failure leaves the payment untouched and the notice
  eligible for retry.
- `NotificationService` persists one row per channel (`SMS`, `PUSH`, `EMAIL`),
  deduplicates by notice ID/channel, and dispatches through
  `SmsObserver`/`PushObserver`/`EmailObserver` with `SimulatedSmsProvider`,
  `SimulatedPushProvider` and `SimulatedEmailProvider`.
- Templates cover `payment.completed`, `payment.failed` (with mapped reason) and
  `payment.unknown`; technical timeout details are hidden from `payment.unknown`.
- Missing phone/email contact data is a failed delivery attempt handled by the normal
  retry policy (`max_retries: 3`, delays `[1, 5, 15]` minutes, then `UNDELIVERED`),
  not an exception into the payment or broker path.
- Retry rules come from `config/business_rules.yaml`: `max_retries: 3`,
  `retry_delays_minutes: [1, 5, 15]`, `worker_poll_seconds: 1`,
  `worker_batch_size: 20`.
- Hard case 5 is covered by
  `tests/integration/test_notifications_integration.py::test_hard_case_5_sms_provider_down_keeps_payment_completed_and_retries`;
  composition and notification tests assert all three channels.

### RabbitMQ bridge (optional, enabled in Compose)

| Concern | Implementation |
| --- | --- |
| Transport | `app/broker/rabbitmq.py` (`RabbitMQBroker`) uses `pika` blocking connections behind the `MessageBroker` protocol; one connection/channel per worker. |
| Topology | Durable topic exchange `paylink.events`, durable queue `paylink.notifications` bound to `payment.notification.requested`, durable dead-letter exchange `paylink.dlx` and queue `paylink.notifications.dlq` bound to `payment.notification.dead`. |
| Message contract | `MessageEnvelope(id, type="payment.notification.requested", version=1, occurred_at, payload={reference, recipient, kind, reason})`; the ID is the stable `NotificationOutbox`/notice ID; envelopes are strict Pydantic models serialized to JSON and published persistent with `mandatory=True` and publisher confirms. |
| Relay | `NotificationOutboxRelay` claims due rows where `published_at IS NULL` and lease is free/expired using `FOR UPDATE SKIP LOCKED`, sets an attempt token/lease, publishes, then marks `published_at` only after the confirm. Publish failures schedule a retry after `BROKER_PUBLISH_RETRY_SECONDS` and record `NOTIFICATION_HANDOFF_FAILED`. |
| Consumer | `NotificationBrokerConsumerWorker` validates JSON/envelope ID/type, opens one database transaction, inserts the `broker_processed_messages` inbox row (primary-key conflict = duplicate), calls `NotificationService.enqueue`, deletes the outbox row when present, records `NOTIFICATION_HANDED_OFF`, commits, then manually acks. Duplicate/redelivered messages are acked without new rows. |
| Retry / DLQ | Processing failures republish the envelope with `x-retry-count` incremented (up to `BROKER_CONSUMER_MAX_RETRIES=3` retries, four total attempts) and ack the failed delivery; malformed or ID/type-mismatched envelopes and exhausted messages are rejected with `requeue=False`, routing them through the DLX to the DLQ. |
| Runtime wiring | `app/main.py` loads `BrokerSettings.from_env()`; when `BROKER_ENABLED=true`, `build_broker_runtime(...)` is created, `PaymentWorker` runs with `handoff_notifications=False`, and the lifespan starts relay/consumer tasks and closes them on shutdown. When disabled, the existing `PaymentWorker` local handoff path is unchanged. |
| Schema | Migration `0014_broker.py` (revision `0014`) adds `publish_token`, `publish_lease_until`, `publish_attempts`, `last_publish_error`, `published_at` and index `ix_payment_notification_outbox_pending_due` to `payment_notification_outbox`, plus `broker_processed_messages`. |
| Config / Compose / CI | `docker-compose.yml` adds RabbitMQ 3.13 with health check, API depends on it, and sets `BROKER_ENABLED=true`, `BROKER_URL=amqp://guest:guest@rabbitmq:5672/%2F`, `BROKER_WORKER_POLL_SECONDS=1`. CI adds a RabbitMQ service and `PAYLINK_TEST_BROKER_URL`. `.env.example` and [`deployment.md`](deployment.md) document the settings. |

The bridge is at-least-once by design: database publication state and RabbitMQ confirms
cannot share one transaction. Stable IDs, relay leases/retries, the inbox table,
outbox deletion and ack-after-commit prevent duplicate notifications and lost work
within the documented failure model. See [`deployment-comparison.md`](deployment-comparison.md)
for local outbox mode vs Compose RabbitMQ mode and production considerations.

## 4. End-to-end payment flow

1. **Account and wallet:** a customer registers with phone (and optionally email),
   obtains a bearer token from `POST /auth/token`, and tops up a wallet via simulated
   card (`ok*` succeeds, `declined*` declines with no ledger entry); the top-up row,
   ledger entries and `WALLET_TOP_UP_CARD` audit commit atomically with idempotency
   replay support.
2. **Inquiry:** `POST /api/payments/inquiries` resolves the catalog service and
   validates fields, calls the biller inquiry adapter for the bill amount (or uses
   customer-supplied amount), snapshots the fee/commission rules and returns an
   inquiry reference with expiry. No payment or hold is created. Demo services quote
   using the aligned aliases (`2.50` fixed for ElectroCo/AquaCo, `1.5%` with `1.00`
   minimum for TopUpNet).
3. **Confirmation:** `POST /api/payments` with `Idempotency-Key` and inquiry
   reference replays an existing payment when the key matches, otherwise locks the
   payer wallet, runs Fraud Checks (blocked account, single/daily limits, velocity),
   rechecks the inquiry/bill amount via a read-only biller preflight, creates the
   payment in `FundsHeld` with ledger hold entries and `PAYMENT_FUNDS_HELD` audit,
   then calls the biller adapter outside the money transaction.
4. **Outcome:**
   - **Completed:** capture hold, post fee/commission entries, write
     `PAYMENT_COMPLETED`/`FEE_INCOME_RECORDED` (`"biller confirmed"`) audit and stage
     `payment.completed` in `payment_notification_outbox` with
     `NOTIFICATION_QUEUED` in the same payment transaction.
   - **Failed/Refunded:** release the hold, record refund/release entries and audit
     (`PAYMENT_FAILED`/`PAYMENT_REFUNDED`) and stage `payment.failed`.
   - **Unknown:** keep funds held, stage `payment.unknown`, schedule re-query retries
     per `config/business_rules.yaml`; callbacks/reconciliation resolve later.
5. **Notification handoff:** with `BROKER_ENABLED=false`, `PaymentWorker` later calls
   `NotificationService.enqueue` locally; with `BROKER_ENABLED=true`, the relay
   publishes the outbox event over RabbitMQ and the consumer enqueues Notification
   rows in its own transaction as described above. `NotificationWorker` then
   dispatches SMS, Push and Email through simulated providers, retrying failed
   deliveries and marking exhausted rows `UNDELIVERED`.
6. **Read APIs / audit:** customers query payments/events; support queries
   `GET /api/support/payments/{reference}` and `/audit` for events, ledger,
   notification history and the append-only audit trail. `FEE_INCOME_RECORDED` and
   notification handoff/queued/published audit rows are written alongside their
   respective operations.

## 5. Hard-case coverage

The full map is in [`tests/hard_cases/README.md`](../tests/hard_cases/README.md) and
is checked by `tests/unit/test_hard_case_inventory.py`. Existing test locations were
kept intact; HC-8 lives in `tests/hard_cases/test_hc8_add_biller.py`.

- HC-1/2/3: `tests/integration/test_payment_processing.py`
- HC-4: `tests/integration/test_hc4_payment_concurrency.py`
- HC-5: `tests/integration/test_notifications_integration.py`
- HC-6: `tests/integration/test_biller_callbacks.py`
- HC-7: `tests/unit/reconciliation/test_reconciliation_service.py` (plus parser/compare tests)
- HC-8: `tests/hard_cases/test_hc8_add_biller.py`

The PostgreSQL integration/concurrency tests require `PAYLINK_TEST_DATABASE_URL` and
skip without it; CI provides a PostgreSQL 16 service and runs them. The RabbitMQ
transport integration test requires `PAYLINK_TEST_BROKER_URL`; CI provides a RabbitMQ
service. Broker behavior beyond transport (relay/consumer/retry/DLQ) is covered by
the in-memory unit tests in `tests/unit/broker`.

## 6. Verification performed

Run on 2026-12-19 in the local `.venv` environment on Windows using the repository's
default SQLite/unit setup:

| Check | Result |
| --- | --- |
| `python -m pytest --cov --cov-fail-under=70` (full suite) | **1527 passed, 58 skipped, 3 warnings**; total coverage **91.14%** (threshold 70%) |
| Broker unit tests (`tests/unit/broker`, in-memory transport) | Passed (config, envelope validation, relay publish/confirm/failure, consumer idempotency/retry/DLQ, migration 0014 static checks) |
| Notification composition/unit tests and updated integration expectations | Passed; all three channels (`SMS`, `PUSH`, `EMAIL`) asserted |
| Demo seed/fee alignment tests and fee config tests | Passed; demo service IDs quote using aligned rules |
| Global ledger↔audit consistency test (`tests/unit/shared/test_ledger_audit_consistency.py`) | Passed; 15 ledger entries covering all 8 entry types, zero unmatched audit mappings, non-empty reasons |
| `python -m ruff check .` | Passed |
| `python -m ruff format --check .` | Passed (all files formatted) |
| `git diff --check` | Passed (line-ending warning only for files Git will touch with CRLF) |

The 58 skipped tests are environment-gated integration/concurrency tests, including
the PostgreSQL suites (`PAYLINK_TEST_DATABASE_URL` unset) and the opt-in RabbitMQ
transport test (`PAYLINK_TEST_BROKER_URL` unset). An earlier revision of this report
recorded a disposable-PostgreSQL run from 2026-12-18 on a previous branch
(1542 passed, 94.79% coverage); those database-backed checks were not re-run against
the changes on this branch in this environment and are not claimed as re-verified
here. CI is configured to run PostgreSQL and RabbitMQ service jobs.

### Not run / unverified in this environment

- **Docker / Compose smoke and live RabbitMQ:** the `docker` binary is unavailable, so
  `docker compose up --build --wait`, live queue/exchange inspection and the Compose
  RabbitMQ API path were not executed here. CI has a Docker job and a RabbitMQ service,
  but the changes on this branch were not observed in a CI run in this environment.
- **Real RabbitMQ transport test:** `tests/integration/test_broker_integration.py`
  skipped because `PAYLINK_TEST_BROKER_URL` is not configured locally; it was not run
  against a live RabbitMQ broker.
- **PostgreSQL integration/concurrency suites:** skipped locally without a disposable
  PostgreSQL URL (`psql`/`initdb`/`pg_ctl` and Docker were unavailable). The new global
  ledger↔audit test ran on SQLite; PostgreSQL-specific locking/concurrency remains
  covered by the existing integration suites in CI.
- **k6 NFR-2 load test:** `k6` is unavailable, so no 6,000-payment throughput, p95
  latency or error-rate result is claimed. The scenario and thresholds are defined in
  [`tests/performance/README.md`](../tests/performance/README.md).
- **NFR-3/NFR-9/NFR-10 container fault injection and restart checks:** require the
  Docker runtime and have not been re-measured after these changes.
- **Demo video:** no 8-minute recording was produced; [`demo-script.md`](demo-script.md)
  is a runnable walkthrough for the team to record/execute on a Docker host.

Do not quote NFR-2, NFR-3, NFR-9 or NFR-10 as measured until the corresponding
Docker/k6/PostgreSQL commands are actually run and their real output is recorded.

## 7. Open items and team decisions

1. **Notification approvals (ADR 005):** confirm agent-assisted notification
   recipient (`payment.payer_id`), aggregate history shape, retry/config defaults,
   English copy/localization, Email dispatch scope (now composed and simulated),
   Push simulation acceptance and deferred amount/biller fields. Real SMS/Push/Email
   providers remain a production replacement task.
2. **RabbitMQ bridge operations (ADR 002):** the broker choice is now implemented as
   an optional RabbitMQ bridge; local default remains `BROKER_ENABLED=false`, Compose
   enables it for demo/CI. Production decisions remain: managed/HA topology, TLS and
   non-guest credentials, monitoring/alerting for queue depth/DLQ/outbox lag, and
   whether to enable the bridge by default in shared environments.
3. **Production infrastructure:** replace the dev `AUTH_TOKEN_SECRET` and TopUpNet
   callback secret, remove published PostgreSQL/RabbitMQ/mock ports, and replace
   simulated providers as required by the deployment target.
4. **Performance/resilience measurements:** run NFR-2 with the k6 scenario and record
   real results; run the container restart/fault-injection checks for NFR-3, NFR-9 and
   NFR-10.
5. **Optional NetCo batch billing (US-37):** contract remains documented in
   `docs/mock-billers.md`; no NetCo mock/batch integration is implemented because it
   is marked out of scope/optional in `docs/requirements.md`.
