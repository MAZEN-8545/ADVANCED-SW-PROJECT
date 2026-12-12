# ADR 002 — Module calls for financial decisions, events for delivery

**Status:** Adopted for this implementation; team review pending · **Author:** Elsawy · **Date:** 2026-12-06

**Context:** Payment needs a synchronous answer about account, fraud, fees and funds before calling a biller. Notifications must survive failure without delaying or reversing a completed payment. Settlement arrives asynchronously.

| Alternative | Benefits | Trade-offs |
| --- | --- | --- |
| Synchronous calls for everything | Straightforward call stack and immediate results | Delivery service latency/failure reaches the payment path, or a post-commit crash loses an inline notification |
| Event-driven communication for everything | Temporal decoupling and independently scalable consumers | Confirming a hold becomes an asynchronous workflow; introduces delivery and consistency problems at financial decision points |
| Typed transaction-aware calls plus durable events | Atomic local decisions and recoverable follow-up; no broker prerequisite | Contract coordination and a maintained outbox/worker are necessary; delivery is eventual |

**Decision:** Use synchronous ports for settlement and validation; async normalized calls for biller I/O. Commit notification intent with the outcome, then hand it to Notifications in a separate local transaction. The consumer owns delivery and retry policy. Reconciliation submits validated evidence through the same locked result handler as callbacks. See [`contracts.py`](../../app/payment_processing/contracts.py) and [`retries.py`](../../app/payment_processing/retries.py).

**Evolution:** Keep stable event IDs when replacing local enqueue with a RabbitMQ or Redis bridge. A broker publisher needs durable acknowledgement, at-least-once delivery, consumer deduplication and operational monitoring; publication and a database acknowledgement cannot share a transaction across those systems. Broker choice, message versioning, ordering per payment, and dead-letter handling remain team decisions.
