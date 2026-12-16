# ADR 004 — Append-only audit log in the shared kernel

**Status:** Adopted for this implementation; team review pending · **Author:** Elsawy · **Date:** 2026-12-14

**Context:** US-30 (FR-25, Must) and NFR-5 require an audit record for every money movement and admin action with actor, role, timestamp, action and reason, immutable through the application. Payment currently emits `payment_events` for support history, and Wallet emits ledger entries, but neither is an audit log: events are module-scoped and ledger rows carry no actor or role.

| Alternative | Benefits | Trade-offs |
| --- | --- | --- |
| Derive audit from payment events and ledger entries | No new table; history already exists | No actor/role on ledger rows; admin actions elsewhere have no home; cannot prove 100% coverage |
| One audit table per module | Module isolation | Regulator query cannot see one ordered trail; US-30/NFR-5 comparison across modules is awkward |
| Shared append-only `audit_log` table | One trail for all modules; atomic with the caller's transaction; simple coverage check | All modules must agree on action names and write through one helper |

**Decision:** `app/shared/audit.py` owns the single `audit_log` table and `record_audit(...)`. Modules call it inside the transaction that changes money or administrative state, so the change and its audit row commit or roll back together. `actor_id` is the acting account and `actor_role` is one of `customer`, `agent`, `support`, `admin` or `system`; system-driven transitions (biller results, worker re-queries) use `system`. `action` is a stable reason code (for example `PAYMENT_COMPLETED`, `REFUND_APPROVED`) and `reason` is the free text from A28. ORM listeners reject updates and deletes; no route mutates or removes a row.

Payment Processing writes audit rows for every lifecycle transition and refund decision. For a payment, wallet ledger movements map to audit actions: `HOLD` → `PAYMENT_FUNDS_HELD`, `CAPTURE`/`FEE`/`COMMISSION` → `PAYMENT_COMPLETED`, `RELEASE` → `PAYMENT_REFUNDED`, `REFUND`/`FEE_REVERSAL`/`COMMISSION_REVERSAL` → `REFUND_APPROVED`. Fee and commission postings also add `FEE_INCOME_RECORDED` on completion and `FEE_INCOME_REVERSED` on an approved refund, and notification handoff adds `NOTIFICATION_QUEUED`, `NOTIFICATION_HANDED_OFF` and `NOTIFICATION_HANDOFF_FAILED`.

Accounts & Wallet writes rows at the service boundary for `ACCOUNT_REGISTERED`, `AGENT_CREATED`, `ACCOUNT_BLOCKED`, `ACCOUNT_UNBLOCKED`, `WALLET_TOP_UP_CARD`, `WALLET_TOP_UP_AGENT` and `ACCOUNT_VERIFICATION_UPGRADED`. Registration records the customer as actor, agent creation records the admin, block/unblock record the support or fraud caller, a top-up records the paying customer or agent, and a verification upgrade records the authenticated customer with the previous and new levels. A replayed idempotent top-up or an already-verified upgrade returns the original result without adding a second audit row. Support reads the payment trail at `GET /api/support/payments/{reference}/audit`.

**Consequences:** Migration `0006_audit_log` adds the table. Payment Processing, its fee/notification seams, Catalog admin writes and Accounts & Wallet now write rows in the caller's transaction. Fraud blocks and runtime fee/limit configuration (`fees_commissions` and `notifications` still hold only package stubs on this branch) must call the same `record_audit` seam when those modules are implemented. The NFR-5 test compares payment ledger entries with audit actions; a global ledger-vs-audit test waits for the remaining owner integrations. See [`audit.py`](../../app/shared/audit.py) and [`0006_audit_log.py`](../../migrations/versions/0006_audit_log.py).
