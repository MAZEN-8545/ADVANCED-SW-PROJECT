# Eight-minute demo script and walkthrough

This is a runnable demo script for a live presentation or an 8-minute screen recording.
The recording itself has **not** been produced in this environment (Docker was not
available), so the commands below are written against the committed API/Compose
configuration and tests; run them once on the demo machine before recording.

## Preconditions

- Docker Engine with Compose v2.
- Repository root checked out; ports `8000`, `5432`, `5672` and `9001`-`9003` free.
- `curl`; `jq` is used to extract response IDs (or copy values manually from JSON).
- Start from a clean database for repeatable results:
  `docker compose down -v` (deletes the local PostgreSQL volume).

## 0:00-0:45 — Architecture and the broker in one slide

Show `docs/deployment-comparison.md` or `docs/adr/002-module-communication.md` and say:

- PayLink is a modular monolith: synchronous in-process ports handle account, fraud,
  fee, wallet and biller decisions inside the payment transaction.
- Notifications must not block or reverse a committed payment. Payment Processing
  commits a `NotificationOutbox` row with the payment; that row is the durable source
  of truth.
- Compose enables `BROKER_ENABLED=true`: `NotificationOutboxRelay` publishes a
  versioned event over RabbitMQ with publisher confirms, durability and a stable notice
  ID. `NotificationBrokerConsumerWorker` validates it, deduplicates through the
  `broker_processed_messages` inbox, creates Notification rows, deletes the outbox row
  and writes the handoff audit in one database transaction, then acknowledges. Repeated
  delivery cannot create duplicate notifications; failures retry with `x-retry-count`
  and land in `paylink.notifications.dlq` after 3 retries (4 total attempts).
- With `BROKER_ENABLED=false` (the local default), `PaymentWorker` hands the outbox row
  to the same Notifications module locally. Both modes share Notifications and its
  simulated SMS, Push and Email delivery.

## 0:45-1:30 — Start the stack

```sh
docker compose up --build -d --wait
docker compose ps
curl -s http://localhost:8000/health
```

Expected: `{"status":"ok","database":"up","version":"0.1.0"}`. All services including
`rabbitmq`, `db`, the three mock billers and `app` are up; the database, RabbitMQ and
mock billers report healthy and the API container passes its Docker health check. The
API entrypoint applied migrations through revision `0014` (`0014_broker.py`) and ran
the idempotent demo catalog seed.

```sh
docker compose exec rabbitmq rabbitmq-diagnostics -q ping
docker compose exec rabbitmq rabbitmqctl list_queues name messages consumers
```

Expected: `Ping succeeded`; queues `paylink.notifications` and
`paylink.notifications.dlq` exist with zero messages when idle.

## 1:30-2:45 — Demo catalog and aligned fee rules

```sh
curl -s http://localhost:8000/catalog/billers
```

Expected: `AQUACO`/`aquaco-water`, `ELECTROCO`/`electroco-prepaid` and
`TOPUPNET`/`topupnet-mobile` with their identifier fields (`meter_number`,
`meter_number`, `phone_number`). Public service IDs have matching fee rules
(`electroco-prepaid` fixed `2.50`, `aquaco-water` fixed `2.50`, `topupnet-mobile`
1.5% with minimum `1.00`), so a clean Compose checkout can quote and pay.

Show runtime fee editing without redeploy (FR-24), then set a visible demo fee:

```sh
ADMIN_TOKEN=$(docker compose exec -T app python scripts/issue_token.py --role admin)
curl -s -H "Authorization: Bearer $ADMIN_TOKEN" http://localhost:8000/api/admin/fees

curl -s -X PUT http://localhost:8000/api/admin/fees/rules/electroco-prepaid \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"reason":"demo runtime fee update","rule":{"type":"fixed","amount":"3.00"}}'
```

Expected: the response shows `electroco-prepaid` at `3.00`; a versioned
`FeeConfigAudit` and a shared `AuditEntry` (`FEE_RULE_CHANGED`) are persisted atomically
with the change. Point out that monetary values are decimal strings, not JSON numbers.

## 2:45-4:30 — Customer, wallet top-up, inquiry, payment and replay

Register a customer (with email so all three simulated channels can deliver), get a
token, and top up with a simulated card:

```sh
curl -s -X POST http://localhost:8000/accounts/customers \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001","display_name":"Demo Customer","email":"demo@example.com"}'

TOKEN=$(curl -s -X POST http://localhost:8000/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"phone_number":"01000000001"}' | jq -r .access_token)

curl -s -X POST http://localhost:8000/wallet/top-ups/card \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-topup-1' \
  -d '{"amount":"1000.00","card_token":"ok_demo"}'
```

Inquire for the seeded ElectroCo prepaid bill (meter `12345678` is the mock's known
meter; its bill amount is `350.00`):

```sh
INQUIRY=$(curl -s -X POST http://localhost:8000/api/payments/inquiries \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"service_id":"electroco-prepaid","fields":{"meter_number":"12345678"}}' \
  | jq -r .reference)
echo "$INQUIRY"
```

Expected: `amount: 350.00`, `fee: 3.00` (the demo fee just set), `total: 353.00`, plus
an expiration timestamp. No hold exists yet. Now pay with an idempotency key:

```sh
PAY_RESPONSE=$(curl -s -X POST http://localhost:8000/api/payments \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-pay-1' \
  -d "{\"inquiry_reference\":\"$INQUIRY\"}")
echo "$PAY_RESPONSE"
PAYMENT=$(printf '%s' "$PAY_RESPONSE" | jq -r .reference)
```

Expected: the payment reaches `Completed` (the ElectroCo mock confirms immediately);
the wallet holds/captures the total, and the balance becomes `647.00`:

```sh
curl -s -H "Authorization: Bearer $TOKEN" http://localhost:8000/wallet/balance
```

Replay the exact same payment request with the same `Idempotency-Key` and show that
the same payment reference/status is returned without a second charge:

```sh
curl -s -X POST http://localhost:8000/api/payments \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-pay-1' \
  -d "{\"inquiry_reference\":\"$INQUIRY\"}"
```

## 4:30-6:15 — Notifications, audit trail and ledger↔audit proof

Wait a couple of seconds for the relay, broker consumer and NotificationWorker (1 s
poll) to process the outbox event, then inspect the support view with a staff token:

```sh
SUPPORT_TOKEN=$(docker compose exec -T app python scripts/issue_token.py --role support)
curl -s -H "Authorization: Bearer $SUPPORT_TOKEN" \
  http://localhost:8000/api/support/payments/$PAYMENT | jq

curl -s -H "Authorization: Bearer $SUPPORT_TOKEN" \
  http://localhost:8000/api/support/payments/$PAYMENT/audit | jq
```

Point out in the JSON:

- `notifications` has one `payment.completed` notice whose `channels` list contains
  `SMS`, `PUSH` and `EMAIL` entries marked `SENT` (the logged simulated deliveries
  come from `SimulatedSmsProvider`, `SimulatedPushProvider`,
  `SimulatedEmailProvider`; provider failures would retry with `[1, 5, 15]` minute
  delays and become `UNDELIVERED` after 3 retries).
- `ledger_entries` contains the payment hold, capture and fee-income entries; the card
  top-up entries appear in the customer's `GET /wallet/transactions` history.
- The payment audit rows (in the support response's `audit` field and from
  `/api/support/payments/$PAYMENT/audit`) include `NOTIFICATION_QUEUED`, payment
  lifecycle rows (`PAYMENT_FUNDS_HELD`, `PAYMENT_SENT_TO_BILLER`,
  `PAYMENT_COMPLETED`), fee income (`FEE_INCOME_RECORDED` with reason
  `"biller confirmed"`) and broker handoff (`NOTIFICATION_PUBLISHED`,
  `NOTIFICATION_HANDED_OFF`). The customer's top-up audit row
  (`WALLET_TOP_UP_CARD`, non-empty reason) is stored with
  `object_type="wallet_top_up"` and is not part of the payment audit endpoint; show
  the wallet transactions/history for the top-up instead. Every ledger movement maps
  to an audit action with actor, role, timestamp and reason; the global test
  `tests/unit/shared/test_ledger_audit_consistency.py` asserts zero unmatched
  movements.

Show broker state and logs (prove the event actually crossed RabbitMQ rather than the
local handoff):

```sh
docker compose exec rabbitmq rabbitmqctl list_queues name messages consumers
docker compose logs --tail=120 app
```

Expected: `paylink.notifications` and `paylink.notifications.dlq` are empty; app logs
show relay/consumer activity and simulated SMS/Push/Email deliveries. To inspect the
topology:

```sh
docker compose exec rabbitmq rabbitmqctl list_exchanges name type durable
docker compose exec rabbitmq rabbitmqctl list_bindings
```

## 6:15-7:15 — Reconciliation (optional stretch) and failure behavior

Run the nightly settlement job for ElectroCo against the running mock:

```sh
docker compose exec app python scripts/reconcile_settlements.py --biller ELECTROCO
```

Expected: exit `0`; a persisted settlement file/report and zero unexpected differences
for the completed payment. Point out the hard-case map in
`tests/hard_cases/README.md`: HC-5 (provider down), HC-6 (duplicate callback), HC-7
(mismatch flagged only) and the broker unit tests (retry/DLQ, duplicate inbox) cover
resilience paths; tests do not replace the NFR-2/k6 or container fault-injection
measurements listed as unrun in the final report.

## 7:15-8:00 — Close: evidence and honest limitations

- Show the verification summary in
  [`phase-2-final-report.md`](phase-2-final-report.md) and
  [`deployment-comparison.md`](deployment-comparison.md).
- State the environment limits plainly: Docker Compose smoke, live RabbitMQ transport
  test, PostgreSQL suites, k6 NFR-2 and container NFR-3/9/10 measurements were not run
  in the environment that produced this branch; CI provides PostgreSQL and RabbitMQ
  services. The optional NetCo batch-billing story (US-37) is intentionally not
  implemented.
- Before recording, reset the demo environment with `docker compose down -v` if a clean
  database is needed for a second take.
