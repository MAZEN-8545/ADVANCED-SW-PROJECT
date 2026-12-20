# Phase 2 pattern notes — Elsawy

The starting checkout had an empty Payment Processing module and these designs in PlantUML. The “before” examples below are initial design sketches considered in this implementation session; there are no prior implementations or commits for them. Technical critiques are recorded for Elsawy's review.

## State — payment lifecycle

- **Problem:** Enforce the nine lifecycle edges for submit, send, callback, re-query and reconciliation. An invalid transition must leave state unchanged.
- **Before:** The natural initial sketch was a status enum and a transition dictionary checked directly in `PaymentService`; nothing in Phase 1 executable code enforced it.
- **AI refactoring prompt (Phase 2 request excerpt):** “Implement the State design pattern for payment lifecycle management. Enforce valid state transitions and reject illegal transitions (FR-11).”
- **Initial AI suggestion:** Validate `(current, next)` in the orchestrator using a map of allowed targets.
- **Technical critique:** A map alone could validate the edges but would leave the service responsible for state behavior. Copying role, wallet or biller concerns into per-state subclasses would also make transactional behavior harder to trace. The state needs one validation interface whose outcome is independent of those concerns.
- **Final:** `PaymentState` delegates `can_transition_to` and `transition_to` to the current immutable `LifecycleState`. Each of the eight instances declares its own successors. `PaymentService` applies a legal transition under a transaction and appends its event; money side effects are coordinated at that same transaction boundary. `Completed`, `Rejected` and `Refunded` have no successors. `Unknown` can only move to `Completed` or `Failed` based on definitive evidence.
- **References:** [`state.py`](../../app/payment_processing/state.py), [`service.py`](../../app/payment_processing/service.py), [`paymentlifecycle.puml`](paymentlifecycle.puml), [prompt log #18](../prompt-log.md).

### State TDD evidence (working-tree sequence)

1. **Red:** Added [`test_state.py`](../../tests/unit/payment_processing/test_state.py) with all 64 independently specified source/target pairs. `python -m pytest tests/unit/payment_processing/test_state.py` failed at collection with `ModuleNotFoundError: No module named 'app.payment_processing.state'`. This is a missing-implementation red, not an observed incorrect transition in an earlier implementation.
2. **Green:** Added the State implementation, reran the matrix, and observed **64 passed**.
3. **Refactor:** Extracted the guard as `allows()` with a shared non-mutating `can_transition_to()` check, verified that it agreed with every mutating path, and supplied a concrete parameter collection to remove a pytest deprecation warning. Reran: **64 passed**.

Git history contains no earlier Phase 2 State commits. No commits were created in this task. Evidence here is the actual execution order and test results, not a synthetic Git history.

## Command — re-query an Unknown payment

- **Problem:** Invoke the same bounded, read-only status lookup from normal polling or recovery, while allowing another worker or the callback to win safely.
- **Before:** No retry code existed. The initial sketch was one in-memory background coroutine per Unknown payment, sleeping between status checks.
- **AI refactoring prompt (Phase 2 request excerpt):** “Implement the Command design pattern for payment retry operations. Retry/re-query payments in the `Unknown` state after [1, 5, and 15 minutes].”
- **Initial AI suggestion:** A coroutine wakes for the next retry and calls the adapter, then sleeps again if it cannot resolve the payment.
- **Technical critique:** Process exit discards timers. Relative sleeps drift after slow calls and restarts. Multiple workers can overlap with each other or a callback, causing duplicate side effects if they apply results without a database guard.
- **Final:** The worker is the invoker. `RequeryPayment(reference)` is the command, and the worker/service pair claims and applies the result. The invoker discovers work by persisted due time. It uses an expiring token to claim work before any network call; result application checks the token and current state in a new row-locked transaction. The first definitive response wins. The attempt counter advances only when a claimed result is recorded; a crashed query can be repeated safely because status lookup is read-only. After the third recorded inconclusive result, funds remain held for authoritative evidence.
- **References:** [`retries.py`](../../app/payment_processing/retries.py), [`models.py`](../../app/payment_processing/models.py), [`pay-a-bill-unknown-callback.puml`](pay-a-bill-unknown-callback.puml), [prompt log #21](../prompt-log.md), [`test_payment_processing.py`](../../tests/integration/test_payment_processing.py).

## Strategy — fee calculation

- **Problem:** Fixed, percentage, tiered and promotional fees must be selectable from
  configuration without branching in the payment orchestrator.
- **Before:** A single fee function with `if rule_type == ...` would mix all algorithms and
  make each new rule a change to the payment module.
- **Final:** `FeeStrategy` is the common `calculate(amount)` protocol in
  [`strategies.py`](../../app/fees_commissions/strategies.py). `FixedStrategy`,
  `PercentageStrategy` and `TieredStrategy` own their decimal maths; `ConfiguredFeeService`
  selects the strategy from the persisted `FeesRules` document and applies the promotion
  and commission policy. All money stays `Decimal`, is finite/non-negative and is
  quantised with `ROUND_HALF_UP` (NFR-7, A19).
- **Tests:** [`tests/unit/fees_commissions`](../../tests/unit/fees_commissions) cover each
  strategy, tier boundaries (A20), promotion dates (A21) and rounding; the admin API tests
  prove a runtime rule change reaches the next quote.
- **References:** [`strategies.py`](../../app/fees_commissions/strategies.py),
  [`service.py`](../../app/fees_commissions/service.py),
  [`config.py`](../../app/fees_commissions/config.py).

## Chain of Responsibility — fraud checks

- **Problem:** Blocked-account, velocity, single-payment and daily-limit rules must run in
  a defined order, stop at the first rejection, and record exactly one attempt in the
  caller's transaction.
- **Before:** A growing `if` block in `PaymentService` would duplicate wallet/account
  queries and make the rejection order implicit.
- **Final:** [`fraud_checks/service.py`](../../app/fraud_checks/service.py) defines a
  `FraudCheck` callable protocol and four handlers: `BlockedAccountCheck`,
  `VelocityCheck`, `SinglePaymentLimitCheck` and `DailyLimitCheck`. `FraudService` builds
  the chain, passes a frozen `FraudContext`, stops at the first reason, and calls
  `_record_attempt` once. `VelocityCheck` also performs the US-24 temporary block. The
  configured adapter reloads rules through the 60-second cache before building the chain.
- **Tests:** [`tests/unit/fraud_checks`](../../tests/unit/fraud_checks) cover each handler,
  rejection ordering, attempt recording and velocity blocking;
  [`tests/integration/test_payment_processing.py`](../../tests/integration/test_payment_processing.py)
  exercises the payment path.
- **References:** [`service.py`](../../app/fraud_checks/service.py),
  [`configured.py`](../../app/fraud_checks/configured.py),
  [`config.py`](../../app/fraud_checks/config.py).

## Adapter and Ports — module boundaries

- **Problem:** Payment Processing must hold funds, quote fees, check fraud, call three
  different biller protocols and hand off notifications without importing another
  module's ORM models.
- **Before:** Direct imports of Wallet/Catalog/Biller implementations would couple the
  orchestrator to SQLAlchemy tables and concrete HTTP clients.
- **Final:** [`contracts.py`](../../app/payment_processing/contracts.py) defines
  `WalletPort`, `CatalogPort`, `FeesPort`, `FraudPort`, `BillerPort`, `NotificationPort`,
  `AuthPort` and the `PaymentPorts` bundle. The default composition binds structural
  adapters: `WalletAdapter`, `CatalogAdapter`, `ConfiguredFeeService`,
  `ConfiguredFraudService`, `BillerGateway` and `NotificationService`. Each adapter uses
  the caller's `Session` and never commits, so Payment Processing keeps the transaction
  boundary. `BillerGateway` dispatches by biller code, while each adapter translates its
  own protocol (ElectroCo v1/v2 JSON, AquaCo XML, TopUpNet async callback).
- **Tests:** [`tests/unit/test_composition_root.py`](../../tests/unit/test_composition_root.py)
  asserts the complete production graph and admin routes;
  [`tests/unit/biller_integration`](../../tests/unit/biller_integration) covers each
  adapter and the gateway.
- **References:** [`contracts.py`](../../app/payment_processing/contracts.py),
  [`composition.py`](../../app/payment_processing/composition.py),
  [`gateway.py`](../../app/biller_integration/gateway.py), [`main.py`](../../app/main.py).

## Observer — notification fan-out

- **Problem:** One payment notice must become SMS, Push and Email deliveries, with
  retries and per-channel status, without making payment success depend on a provider.
- **Before:** Calling an SMS client directly from `PaymentService` would put external I/O
  and provider failures inside the money transaction.
- **Final:** Payment Processing only stages an outbox row. `NotificationService` persists
  one delivery row per configured channel, and `SmsObserver`/`PushObserver`/`EmailObserver`
  implement the `NotificationObserver` interface in
  [`observers.py`](../../app/notifications/observers.py). The observer receives a
  `DeliveryRequest`; providers are injected (`SimulatedSmsProvider`,
  `SimulatedPushProvider`, `SimulatedEmailProvider`), so a provider failure is recorded
  and retried by `NotificationWorker` rather than raised into the payment transaction.
  Missing email/phone contact data is recorded as a failed delivery attempt and follows
  the same retry/`UNDELIVERED` policy.
- **Tests:** [`tests/unit/notifications`](../../tests/unit/notifications) cover rendering,
  deduplication, retry and exhaustion; the integration suite checks all three channels;
  [`tests/integration/test_notifications_integration.py`](../../tests/integration/test_notifications_integration.py)
  covers the real outbox handoff and hard case 5.
- **References:** [`observers.py`](../../app/notifications/observers.py),
  [`service.py`](../../app/notifications/service.py),
  [`worker.py`](../../app/notifications/worker.py), [ADR 005](../adr/005-notifications-template-and-delivery-contract.md).

## Adapter + transactional outbox — optional RabbitMQ notification bridge

- **Problem:** Moving notification handoff over a broker must add an acknowledged
  transport without weakening the payment transaction, losing notices, or duplicating
  notifications on redelivery.
- **Final:** `app/broker/` hides RabbitMQ behind the `MessageBroker` protocol
  (`publish`, `ensure_topology`, `receive`, `ack`, `reject`, `close`).
  `NotificationOutboxRelay` claims due outbox rows with a lease, publishes a versioned
  `MessageEnvelope` with persistent delivery and `mandatory=True`, and relies on
  publisher confirms before marking `published_at`. `NotificationBrokerConsumerWorker`
  validates the envelope, writes the `broker_processed_messages` inbox row,
  Notification rows, outbox deletion and `NOTIFICATION_HANDED_OFF` audit in one
  transaction, then acks; failed processing republishes with `x-retry-count` and
  malformed/mismatched/exhausted messages go to the DLX/DLQ. The stable outbox/notice
  ID makes retries idempotent. With `BROKER_ENABLED=false` the existing local handoff
  remains the default.
- **Tests:** [`tests/unit/broker`](../../tests/unit/broker) use an in-memory transport
  for config, envelope validation, relay/consumer idempotency, retry/DLQ and migration
  checks; [`tests/integration/test_broker_integration.py`](../../tests/integration/test_broker_integration.py)
  is an opt-in real RabbitMQ round-trip/ack/reject test gated on
  `PAYLINK_TEST_BROKER_URL`. Compose and CI start RabbitMQ and enable the bridge.
- **References:** [`app/broker`](../../app/broker),
  [`migrations/versions/0014_broker.py`](../../migrations/versions/0014_broker.py),
  [ADR 002](../adr/002-module-communication.md),
  [`deployment-comparison.md`](../deployment-comparison.md).

## Repository — persisted configuration and settlement data

- **Problem:** FR-24 configuration and reconciliation reports need persistence,
  concurrency control and audit rows without leaking SQL into services or HTTP handlers.
- **Before:** Reading YAML on every payment would make admin changes require a restart;
  writing SQL directly in a route would make transactions hard to test.
- **Final:** `FeeConfigRepository` and `FraudConfigRepository` own the singleton config
  document, versioning, row locking and cache invalidation; the fee repository also writes
  `FeeConfigAudit` and the shared `AuditEntry`. `ReconciliationService` persists settlement
  files, reports and differences through its repository while keeping payment updates in
  the same caller-owned transaction. Services stay transaction-neutral; routes commit.
- **Tests:** [`tests/integration/test_fees_commissions.py`](../../tests/integration/test_fees_commissions.py)
  covers PostgreSQL locking/bootstrap; [`tests/unit/reconciliation`](../../tests/unit/reconciliation)
  covers matching, flags, review and idempotent reruns.
- **References:** [`repository.py`](../../app/fees_commissions/repository.py),
  [`fraud_checks/repository.py`](../../app/fraud_checks/repository.py),
  [`reconciliation/service.py`](../../app/reconciliation/service.py).

## Factory — biller adapter selection

- **Problem:** Adding a biller must not require changes to the gateway, payment service or
  HTTP layer (NFR-4, HC-8).
- **Final:** [`factory.py`](../../app/biller_integration/factory.py) maps a biller code to
  an adapter class and reads its `base_url`, timeout and protocol settings from
  `config/billers.yaml`. `BillerGateway` depends only on the registry and the config.
  Adding a biller means one adapter, one registry entry, one YAML block and tests.
- **Tests:** [`tests/hard_cases/test_hc8_add_biller.py`](../../tests/hard_cases/test_hc8_add_biller.py)
  registers a throwaway `DEMOCO` adapter, asserts no production module outside the
  registry/config mentions it, and drives the real payment path (the payment-path case
  needs PostgreSQL).
- **References:** [`factory.py`](../../app/biller_integration/factory.py),
  [`config.py`](../../app/biller_integration/config.py),
  [`config/billers.yaml`](../../config/billers.yaml).
