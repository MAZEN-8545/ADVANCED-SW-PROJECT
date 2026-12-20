# Phase 2 architecture analysis — Payment Processing

**Elsawy · December 2026** · [Architecture](../adr/001-layered-modular-monolith.md) · [Communication](../adr/002-module-communication.md) · [Data ownership](../adr/003-data-ownership.md)

### Performance

Local module calls avoid inter-service round trips. PostgreSQL indexes the idempotency key, payer history and due work; the service holds a payer lock only during validation and money changes. A separate transaction records dispatch; biller I/O never holds a wallet lock or database connection. Confirmation rechecks fixed bill amounts with a read-only inquiry before attempting a charge, adding one biller round trip to that path. The async HTTP event loop delegates synchronous database calls to the thread pool. Likely bottlenecks are same-wallet serialization, platform fee/commission ledger contention, the database pool, and biller latency. The worker uses bounded batches, but a mixed backlog of slow queries and fast recovery work can delay another batch. With integrated adapters, measure per-biller p95, pool wait, lock wait and overdue work at **100 payments/s for 60 s** (NFR-2: ElectroCo p95 ≤ 1.5 s, errors < 1%). This implementation has correctness and concurrency tests; no throughput claim is made.

### Availability

Each biller call has a configured deadline. Definitive failure releases the hold atomically; an uncertain response becomes `Unknown` and retains it. Retry offsets and leases survive lost workers; callbacks and reconciliation compete under the same payment row lock. The outbox preserves notifications when handoff temporarily fails. A crash after the dispatch commit but before the HTTP send leaves an ambiguous dispatch; the scheduler marks it `Unknown`, and authoritative evidence is needed to resolve it. The monolith and PostgreSQL are shared failure domains. Test the full stack with one biller down (NFR-3), a stopped process after hold/dispatch (NFR-9), and reconnecting workers and notification consumers. The test suite simulates restart from committed states; it has no container kill/restart or comparative multi-biller availability measurement.

### Modifiability

Payment uses normalized adapters rather than ElectroCo-specific fields or AquaCo XML. Changing ElectroCo to integer piasters or replacing a provider requires the respective adapter or the consumer to change, provided the port remains stable. State rules and retry scheduling are separate from HTTP and ledger details. The trade-off is that module ports share a SQLAlchemy transaction and PostgreSQL semantics; extracting Wallet as a network service would require a new consistency design. Notification handoff uses an acknowledged outbox relay and idempotent RabbitMQ consumer
(`app/broker/`, optional via `BROKER_ENABLED=true`); local outbox handoff remains the
default without a broker. Production broker HA/TLS/monitoring remain deployment choices.
Validate NFR-4 with a new biller adapter and its registration/configuration after the
owner factory is integrated.
