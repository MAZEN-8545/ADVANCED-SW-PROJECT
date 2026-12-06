# ADR 001 — Layered modular monolith

**Status:** Adopted for this implementation; team review pending · **Author:** Elsawy · **Date:** 2026-12-06

**Context:** PayLink coordinates eight modules. Holding, capturing and releasing funds must be atomic with the corresponding payment state. Billers remain remote and unreliable, and the project uses one FastAPI application and PostgreSQL ([Phase 1 decisions](../requirements.md#2-technical-decisions-declared-in-phase-1-fixed-afterwards)).

| Alternative | Benefits | Trade-offs |
| --- | --- | --- |
| Layered modular monolith | One deployable API, direct calls, shared local transactions; ownership boundaries remain explicit | Shared release and database; review is needed to prevent internal coupling |
| Independent microservices | Separate scaling, release cadence and process-level fault isolation | Wallet and payment would require distributed coordination or compensation; higher latency and operational cost |
| Unstructured monolith | Fastest to scaffold; direct access to all code and data | Ownership erodes; biller changes spread into payment and persistence logic |

**Decision:** Keep HTTP, domain orchestration and persistence separate inside Payment Processing and use explicit module ports. App composition supplies their implementations. Remote I/O occurs outside financial transactions; the state machine does not handle network or SQL calls. See [`api.py`](../../app/payment_processing/api.py), [`service.py`](../../app/payment_processing/service.py) and [`state.py`](../../app/payment_processing/state.py).

**Consequences:** Shared infrastructure is a failure domain even when individual billers are isolated. Move independent consumers toward event-driven communication first. Reconsider service extraction only when measured load or team independence warrants operating a distributed system.
