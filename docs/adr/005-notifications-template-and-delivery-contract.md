# ADR 005 — Notifications template payload, delivery contract and retry

**Status:** Implemented; Email composed and optional RabbitMQ bridge added 2026-12-19; team review pending · **Author:** Mazen · **Date:** 2026-12-17

**Context:** Notifications owns outbound SMS, Push and Email delivery for payment events. The only boundary between Payment Processing and Notifications already exists: `PaymentService._notice()` stages a `NotificationOutbox` row in the same transaction as the payment transition, and `PaymentWorker.deliver_notifications()` later calls `NotificationPort.enqueue(session, PaymentNotice)` inside a savepoint (or, with `BROKER_ENABLED=true`, the outbox relay publishes a versioned event over RabbitMQ and the consumer calls the same enqueue in its transaction). `PaymentNotice` carries only `id`, `reference`, `recipient`, `kind` and `reason`. Notifications is implemented in `app/notifications/` with renderer, observer interfaces, simulated SMS/Push/Email providers, retry worker, recipient directory adapter and the `0013_notifications` migration (`down_revision = "0012"`). The decision now recorded here is what notifications may rely on, what they must derive themselves, and how delivery state is represented.

**Existing contract this record builds on (not changed):**

- `PaymentNotice(id, reference, recipient, kind, reason)` — `app/payment_processing/contracts.py:34-40`.
- `NotificationPort.enqueue(session, notice)` (persist only in the caller's transaction, dedupe by `notice.id`) and `history(session, reference)` — `contracts.py:115-119`.
- `NotificationOutbox` (`payment_notification_outbox`) — `app/payment_processing/models.py:118-125`.
- Kinds produced by Payment Processing (`service.py:496,532,544`) and the reason each carries today:
  - `payment.completed` → `reason = "biller confirmed"` (technical; set by the transition).
  - `payment.failed` → mapped customer-facing refusal reason, fallback `"biller refused payment"`. The notice is staged after `Failed → Refunded`; `_transition()` does not overwrite `payment.reason` for `REFUNDED`.
  - `payment.unknown` → technical strings such as `"biller timeout"`, `"biller unavailable"`, `"biller result uncertain"`, `"biller confirmation timed out"`.
- `support_details()` merges `notifications.history(session, reference)` with pending outbox rows marked `{"id", "kind", "status": "awaiting_handoff"}`, skipping history entries whose `str(id)` matches a pending `notice.id` (`records.py:63-99`).
- `config/business_rules.yaml` already has `notifications.max_retries: 3`, currently unread by any module.

| Alternative | Benefits | Trade-offs |
| --- | --- | --- |
| Pass `PaymentNotice` directly to templates/observers | No mapping layer; fastest to wire | Couples templates to Payment Processing's DTO and to the per-kind meaning of `reason`; channel, template code and contact data still have to be added outside it; any payload change breaks templates |
| Extend `PaymentNotice` with amount, biller, contact data now | Templates can show a richer receipt immediately | Forces a Payment Processing contract and outbox/schema change for fields the acceptance criteria do not require; widens the cross-module seam |
| Keep the boundary payload unchanged; Notifications maps it to its own template context and delivery state | Stable seam, pure renderer, Notifications owns channels/templates/retries/contact lookup; minimal Payment Processing impact | Notifications must resolve recipient contact through a separate read-only lookup and cannot show amount/biller in v1 |

**Decisions:**

1. **Template codes = existing payment kind strings.** Use `payment.completed`, `payment.failed` and `payment.unknown` directly as `template_code`; no separate code namespace is introduced. This reuses the stable event vocabulary already produced by Payment Processing and keeps history rows readable.
2. **Aggregate support history per notice ID.** `NotificationPort.history(session, reference)` returns one entry per `PaymentNotice.id` with per-channel delivery statuses nested inside it. The top-level `id` stays `str(notice.id)` so `support_details()` continues to suppress `awaiting_handoff` duplicates and the existing Payment Processing expectations (one entry per notice, e.g. `["payment.failed"]`) remain valid. Notifications stores per-channel rows internally but aggregates them at this boundary. Exact nested key names must be confirmed with the Payment Processing owner before coding (see open approval 2).
3. **Hide technical `reason` for `payment.unknown`.** `payment.unknown` renders customer-friendly "still being processed" wording and never exposes provider/timeout internals. `payment.completed` likewise ignores its technical reason (`"biller confirmed"`). Only `payment.failed` displays `reason`, which is already the mapped customer-facing refusal reason (US-18).
4. **Recipient = `payment.payer_id`, documented limitation.** Use the existing `PaymentNotice.recipient` (`payment.payer_id`) as the recipient account. For agent-assisted payments this is the paying agent, not necessarily the walk-in customer. This limitation is documented here and flagged for team confirmation; no new customer identifier is added to `Payment` or `PaymentNotice` in this task.
5. **Simulated Push uses the account UUID.** Push is targeted by the recipient account UUID; no device-token table or infrastructure is introduced. SMS targets the account's `phone_number`; Email targets `email`, both resolved through a read-only recipient lookup port from Accounts & Wallet. Missing phone/email contact data is a failed delivery attempt handled by the normal retry/`UNDELIVERED` policy, not an exception into the payment or broker consumer.
6. **Observer interfaces: SMS, Push, Email; all three composed.** Define `NotificationObserver` implementations for all three channels. Initially SMS and Push were prioritized and Email was interface-only; as of 2026-12-19 `EmailObserver(SimulatedEmailProvider())` is composed alongside `SmsObserver` and `PushObserver`, so payment events enqueue and dispatch one row per channel (`SMS`, `PUSH`, `EMAIL`). Real provider integration remains a production replacement task.
7. **Retry interpretation and configuration.** `notifications.max_retries = 3` means **one initial attempt plus three retries** (four total attempts), then `UNDELIVERED`. Retry delays are configurable in `config/business_rules.yaml` under the existing `notifications:` block; Notifications loads and validates that section (Payment Processing's `PaymentRules` does not read it). Default delay values remain to be confirmed (open approval 3).
8. **Message contents and language.** Templates include payment outcome, the mapped failure reason where applicable (`payment.failed` only), and the payment reference. Initial copy is English; templates are structured so localization (e.g. Arabic) can be added later without changing the payload or dispatch flow.
9. **Implementation constraints.** Reuse existing team classes and contracts (`PaymentNotice`, `NotificationPort`, `NotificationOutbox`, `PaymentWorker.deliver_notifications`, `support_details`, `Principal`/owner-port composition style). Do not duplicate existing models. Do not modify Payment Processing unless a separately approved payload/schema change is required. The local default keeps the outbox plus local transactional handoff design (ADR 002); the optional RabbitMQ bridge (`BROKER_ENABLED=true`) relays the same outbox rows as versioned events and preserves the same `PaymentNotice` boundary.

**Proposed minimal template context (Notifications-owned):**

| Field | Source | Used by template | Rationale |
| --- | --- | --- | --- |
| `template_code` | `notice.kind` (decision 1) | Yes | Selects template; stored on notification for audit/history |
| `kind` | `notice.kind` | Yes | Outcome family and wording |
| `reference` | `str(notice.reference)` | Yes | Payment correlation and support lookup; included in message text per decision 8 |
| `reason` | `notice.reason`, only for `payment.failed` | `payment.failed` only | US-18 mapped refusal reason; null/ignored otherwise (decision 3) |
| `channel` | Notifications decision: `SMS`, `PUSH`, `EMAIL` | Routing/rendering | Selects observer; not part of `PaymentNotice` |
| `recipient_account_id` | `notice.recipient` | Dispatch only | Key for contact lookup and simulated push target |
| `contact` | Read-only Accounts lookup (`phone_number`, `email`) | Dispatch only | Not carried by `PaymentNotice` |
| `notice_id` | `str(notice.id)` | Persistence/idempotency | Dedupe key per `NotificationPort` and US-17 |

Deliberately excluded from v1: amount, fee, total, currency, biller code/name, error code, event time, display name, locale. Adding amount/biller later requires extending `PaymentNotice` and `payment_notification_outbox` with Payment Processing owner approval.

**Per-kind behavior:**

| Kind / template code | Channels | Reason in message | Intent |
| --- | --- | --- | --- |
| `payment.completed` | SMS + Push + Email | No | Payment completed / receipt with reference |
| `payment.failed` | SMS + Push + Email | Yes — mapped reason | Payment failed and funds returned, with reason and reference |
| `payment.unknown` | SMS + Push + Email | No | Payment is still being processed; never implies success or failure |

Duplicate/redelivered notices with the same `notice.id` must not create duplicate channel rows. Distinct notices (e.g. `payment.unknown` followed by `payment.completed`) are separate notifications and appear as separate aggregate history entries.

**Consequences:** Notifications can be implemented without changing Payment Processing. The module must add its own schema (`0013_notifications`, `down_revision = "0012"`), a template renderer, observer interfaces and simulated providers, retry scheduling, a `NotificationPort` implementation, and a read-only recipient directory adapter. The template payload stays small; richer receipts are deferred. The existing Payment Processing integration tests remain compatible if `history()` follows decision 2. The optional broker bridge adds `0014_broker.py` (revision `0014`, `down_revision = "0013"`) for relay state on `payment_notification_outbox` and the `broker_processed_messages` inbox; it keeps this delivery contract unchanged. Unresolved items below must be confirmed before or during implementation as noted.

## Unresolved team approvals

| # | Item | Needs confirmation from | Current position / question |
| --- | --- | --- | --- |
| 1 | Agent-assisted recipient | Payment Processing owner (Elsawy) + team | Decision 4 uses `payment.payer_id` (the agent for agent-assisted payments). Confirm whether notifying the agent is acceptable or whether a customer identifier must be added later. |
| 2 | Aggregate history shape | Payment Processing owner (Elsawy) | Notifications will return one dict per `notice.id` with nested per-channel statuses and top-level `id = str(notice.id)`. Confirm exact nested field names/status roll-up (e.g. per channel `{channel, status, attempts, last_attempt_at}`) before coding. |
| 3 | Retry delay values/config schema | Mazen + team | Decision 7 makes delays configurable under `notifications:` in `config/business_rules.yaml`. Confirm exact key name, default delay sequence, and test values (A16: short delays in tests). |
| 4 | Template copy wording | Team/product | Decision 8 is English initially. Confirm wording for completion, failure ("payment failed, funds returned"), and processing messages. |
| 5 | Email dispatch scope | Team | Implemented 2026-12-19: Email is composed and dispatched for payment events via `EmailObserver(SimulatedEmailProvider())`. Confirm acceptance and real provider requirements. |
| 6 | Amount/biller in future receipts | Payment Processing owner (Elsawy) + team | Deferred from v1. If required, `PaymentNotice` and `payment_notification_outbox` need extra fields (amount/total, biller/service name), which is a Payment Processing change. |
| 7 | Push simulation acceptance | Team | Decision 5 uses account UUID as simulated push target (no device tokens). Confirm acceptable for demo/acceptance. |
| 8 | Sprint 3 broker evolution | Team (ADR 002) | Implemented as an optional RabbitMQ bridge (`BROKER_ENABLED=true`): versioned envelope, relay with publisher confirms, idempotent inbox consumer, retry headers and DLQ. Production topology/HA/TLS/monitoring and default-on decision remain for deployment review; local default stays `false`. |

## Implementation status and approval request (updated 2026-12-19)

The module, migration, tests, composition root and worker lifecycle integration are
implemented on `feature/notifications`, with Email composition and the optional RabbitMQ
bridge added on `feature/final-completion-and-broker`. These items remain subject to
explicit team approval; the current behavior is implemented as described and has not
received approval:

- **Agent-assisted recipient:** implemented using `payment.payer_id`; confirm whether notifying the paying agent is acceptable or a customer identifier is required later.
- **Notification history response structure:** implemented as one entry per notice, `{id, kind, channels: [{channel, status, attempts, last_attempt_at, last_error}]}`; Payment Processing owner must confirm exact field names and roll-up.
- **Retry delays and configuration defaults:** implemented `max_retries: 3`, `retry_delays_minutes: [1, 5, 15]`, `worker_poll_seconds: 1` and `worker_batch_size: 20`; team must confirm defaults and test values.
- **English template wording:** implemented completion, failure-with-reason and processing copy in `app/notifications/templates.py`; product/team must confirm wording and localization deferral.
- **Email dispatch scope:** `EmailObserver(SimulatedEmailProvider())` is composed and dispatched alongside SMS and Push for payment events on a clean checkout, with tests covering all three channels; real Email provider replacement and final scope sign-off remain pending.
- **Push simulation acceptance:** implemented with the account UUID as target and logging-only `SimulatedPushProvider`; team must confirm acceptance for demo/acceptance.
- **Broker bridge:** implemented in `app/broker/` with `0014_broker.py` (revision `0014`), unit tests with an in-memory transport, an opt-in RabbitMQ integration test and Compose/CI RabbitMQ wiring; Compose enables it while the local default remains the outbox handoff. Live RabbitMQ/Compose execution in this environment was not possible and remains to be verified by CI/team.

Deferred item 6 (amount/biller in receipts, requiring a Payment Processing contract/outbox change) remains future work. Item 8 (broker evolution) is now implemented as the optional RabbitMQ bridge described above; remaining production topology/operations decisions are covered in [`deployment-comparison.md`](../deployment-comparison.md).

See [`002-module-communication.md`](002-module-communication.md), [`003-data-ownership.md`](003-data-ownership.md), [`contracts.py`](../../app/payment_processing/contracts.py), [`retries.py`](../../app/payment_processing/retries.py), [`records.py`](../../app/payment_processing/records.py) and [`docs/requirements.md`](../requirements.md) (US-16, US-17, US-18, US-27, US-28, A15, A16).
