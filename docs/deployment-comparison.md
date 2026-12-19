# Deployment comparison: local outbox mode vs RabbitMQ bridge

PayLink supports two runtime modes for the Payment-to-Notifications handoff. Both use
the same transactional outbox (`payment_notification_outbox`), the same Notifications
module and the same simulated SMS/Push/Email providers. Only the transport between the
payment outbox and Notifications changes. See [ADR 002](adr/002-module-communication.md)
and [ADR 005](adr/005-notifications-template-and-delivery-contract.md).

| Aspect | Local outbox mode (`BROKER_ENABLED=false`, default) | Compose RabbitMQ mode (`BROKER_ENABLED=true`) | Production target (recommended shape) |
| --- | --- | --- | --- |
| Infrastructure | PostgreSQL only; no broker process | PostgreSQL + RabbitMQ 3.13 service; API waits for the broker health check | PostgreSQL + managed/HA RabbitMQ with dedicated vhost/user and TLS |
| Wiring | `PaymentWorker` runs local `deliver_notifications()` after payment work | `PaymentWorker(handoff_notifications=False)`; `NotificationOutboxRelay` publishes, `NotificationBrokerConsumerWorker` consumes, `NotificationWorker` delivers | Same app wiring as broker mode, scaled across API replicas or dedicated worker replicas |
| Handoff path | Outbox row -> `NotificationPort.enqueue(...)` inside a savepoint -> Notification rows | Outbox row -> durable topic exchange `paylink.events` -> queue `paylink.notifications` -> consumer inbox/notification/audit transaction -> ack | Same RabbitMQ path with durable/exclusive-free topology and operational monitoring |
| Delivery guarantees | At-least-once local retry by the payment worker; notification rows are deduplicated by `(notice_id, channel)` | At-least-once publish/consume: persistent messages, publisher confirms, consumer ack only after DB commit; stable event ID plus `broker_processed_messages` inbox dedupe | At-least-once with the same idempotency; monitoring and runbooks for DLQ and lag |
| Retry / failure handling | Failed handoff rolls back the savepoint; payment remains committed; outbox row becomes due again on the payment retry schedule | Relay retries publish after `BROKER_PUBLISH_RETRY_SECONDS` with a claim lease; consumer republishes with `x-retry-count` up to `BROKER_CONSUMER_MAX_RETRIES` (3 retries, 4 total attempts), then rejects to DLX/DLQ; malformed or mismatched envelopes go directly to DLQ; dispatch retries stay in Notifications config | Same, plus alerts on `paylink.notifications.dlq`, queue depth and stale outbox rows |
| Failure isolation | Payment commit never depends on notification provider success; worker outage delays notifications | RabbitMQ outage or consumer outage delays notifications; payment commit still succeeds because only the outbox row is staged. The relay retries later; if the broker is unavailable at startup the API's worker loops log and retry rather than failing payment requests | Broker outage is an operational alert; payment path remains decoupled; optionally fall back to local mode after draining/inspecting queues |
| Operational complexity | Lowest: one database, one app process family | Adds broker deployment, durable queues/exchanges, DLQ inspection, credentials and connection health | Highest: HA, backups, TLS, monitoring, access control and capacity planning |
| Scaling | One or more app processes; each polls pending outbox rows via row locks/leases (`SKIP LOCKED` on PostgreSQL) | Relay claim uses row locks/leases; multiple consumers share the queue; inbox prevents duplicate processing across replicas | Suitable for multiple replicas and independent worker deployments |
| Best fit | Local development, unit tests, CI without broker, small/single-node deployments | Demo Compose stack, CI with RabbitMQ service, deployments that want an explicit broker boundary and DLQ operations | Regulated/high-throughput deployments needing broker durability, observability and independent scaling |

## Transactional boundaries

1. **Payment transaction:** Payment Processing commits the payment transition and the
   `payment_notification_outbox` row (plus `NOTIFICATION_QUEUED` audit) atomically. It
   never performs broker I/O inside the money transaction.
2. **Publish path (broker mode):** the relay claims due/unpublished rows with a lease,
   publishes a versioned `MessageEnvelope` (`version: 1`, type
   `payment.notification.requested`, ID = stable outbox/notice ID), waits for a
   publisher confirm and marks `published_at` only after confirmation. A failed publish
   records `NOTIFICATION_HANDOFF_FAILED` and schedules the row for retry. The database
   publish and broker acknowledgement cannot be one atomic transaction, so redelivery
   is possible and expected.
3. **Consume path (broker mode):** the consumer validates the envelope (schema,
   message ID, event type), opens one database transaction, inserts the
   `broker_processed_messages` inbox row (primary-key conflict means duplicate),
   enqueues Notification rows, deletes the outbox row when present and records
   `NOTIFICATION_HANDED_OFF`. It acknowledges the RabbitMQ delivery only after this
   transaction commits. Redelivered messages are acknowledged as duplicates; processing
   failures are republished with an incremented retry header (then acked) or rejected
   to the dead-letter queue after retries are exhausted.
4. **Delivery path:** `NotificationWorker` dispatches due rows to SMS, Push and Email
   observers through simulated providers. Provider failures never touch the payment;
   Notifications applies its configured `max_retries: 3`, `[1, 5, 15]` minute delays and
   marks exhausted rows `UNDELIVERED`.

## Configuration

| Variable | Local default | Compose value |
| --- | --- | --- |
| `BROKER_ENABLED` | `false` | `true` |
| `BROKER_URL` | `amqp://guest:guest@localhost:5672/%2F` | `amqp://guest:guest@rabbitmq:5672/%2F` |
| `BROKER_WORKER_POLL_SECONDS` | `1` | `1` |
| Exchange / routing key / queue | `paylink.events` / `payment.notification.requested` / `paylink.notifications` | Same |
| DLX / DLQ | `paylink.dlx` / `paylink.notifications.dlq` | Same |

See [`deployment.md`](deployment.md#rabbitmq-bridge) for the full tuning table
(`BROKER_BATCH_SIZE`, `BROKER_CLAIM_LEASE_SECONDS`, `BROKER_PUBLISH_RETRY_SECONDS`,
`BROKER_CONSUMER_MAX_RETRIES`, `BROKER_PREFETCH_COUNT`,
`BROKER_CONNECT_TIMEOUT_SECONDS`).

## Verification status for this branch

- **Run locally:** broker unit tests using the in-memory transport (envelope
  validation, relay claim/publish/confirm/failure, consumer idempotency, retry/DLQ
  behavior, migration static checks), notification composition/tests with Email,
  demo fee-alignment tests, and the global ledger↔audit consistency test. Full pytest,
  Ruff, format and diff checks were run; exact counts are in
  [`phase-2-final-report.md`](phase-2-final-report.md).
- **Not run locally:** real RabbitMQ transport test
  (`tests/integration/test_broker_integration.py` needs `PAYLINK_TEST_BROKER_URL`),
  Docker Compose smoke and live queue inspection (no Docker binary), PostgreSQL
  integration suites (no disposable PostgreSQL available) and any NFR-2/NFR-3/NFR-9/
  NFR-10 measurements. CI provides PostgreSQL and RabbitMQ services for the automated
  checks.

## Choosing a mode

- Keep `BROKER_ENABLED=false` for local development, unit tests and any environment
  that does not need a broker; the local handoff has no extra infrastructure and still
  keeps the outbox safety boundary.
- Use Compose or a production RabbitMQ deployment when the team wants an explicit
  broker contract, durable topic routing, dead-letter inspection and independent
  consumer scaling. The Compose RabbitMQ service is a development convenience only
  (guest credentials, single node, published port, no TLS); replace it with managed or
  hardened infrastructure before production use.
- Switching modes is configuration-only. Before disabling the broker, check for pending
  outbox rows and DLQ messages; after enabling it, watch the relay/consumer logs and
  queue metrics. Migration `0014_broker.py` (revision `0014`) is additive and is
  supported by both modes once applied.
