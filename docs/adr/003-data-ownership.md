# ADR 003 — Module-owned tables in one PostgreSQL database

**Status:** Adopted for this implementation; team review pending · **Author:** Elsawy · **Date:** 2026-12-06

**Context:** Phase 1 establishes PostgreSQL and Alembic. A shared database must support a wallet row lock, an idempotency constraint, and an atomic commit of status and money changes without making another module's table structure part of the payment API.

| Alternative | Benefits | Trade-offs |
| --- | --- | --- |
| Shared tables and unrestricted SQL | Easy joins and a single commit | Bypasses accounting invariants; schema changes become cross-team code changes |
| Separate database per module | Strong storage isolation and independent migrations | No local atomic wallet/payment commit; needs compensation or a distributed protocol |
| Shared physical database, exclusive logical ownership | Local transaction guarantees and module-owned writes | The team must agree on lock order, migration ordering, and stable references |

**Decision:** Payment owns inquiry snapshots, payments, chronological events, refund requests and its notification outbox. Wallet owns ledger and holds; Catalog, Fraud, Fees and Notifications own their respective data. Transactional ports receive one SQLAlchemy session, use it for their work, and never commit internally. Payment stores external account and service identifiers instead of relying on tables absent at Phase 2 checkout. Team-owned queries provide ledger and notification details for support.

**Consequences:** PostgreSQL arbitrates `(payer_id, idempotency_key)` per payment creation endpoint. The quote UUID is the canonical request fingerprint. Payment-owned foreign keys use UUIDs; cross-module foreign keys, if agreed after owner migrations exist, must respect migration order and deletion policy. See [`models.py`](../../app/payment_processing/models.py) and [`0002_payment_processing.py`](../../migrations/versions/0002_payment_processing.py).
