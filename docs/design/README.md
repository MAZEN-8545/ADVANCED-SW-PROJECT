# Design pack (source files, not screenshots)

| File | Diagram | Owner | Reviewer |
| --- | --- | --- | --- |
| `use-case.puml` | Use-case diagram | Elsawy (with Mokhtar) | Mokhtar |
| `class-diagram.puml` | Domain class diagram (wallet has available + held balance) | Mokhtar | Elsawy |
| `sequence-pay-bill.puml` | Pay a bill (brief 2.2, steps 1 to 8) | Mokhtar | Elsawy |
| `sequence-refund-failed.puml` | Refund a failed payment | Mokhtar | Elsawy |
| `state-payment.puml` | Payment state diagram (exactly brief 2.5) | Yasser | Mokhtar |
| `er-diagram.puml` | ER diagram, at least 10 tables | Yasser | Mokhtar |
| `Monolithic-architecture.puml` | High-level monolithic architecture (modules, shared database, external billers) | Mazen | Yasser |

Names of classes, states and tables must match across all diagrams and the requirements pack.

## Phase 2 — Payment Processing

- [Architecture decisions](../adr/001-layered-modular-monolith.md): [module communication](../adr/002-module-communication.md), [data ownership](../adr/003-data-ownership.md) and [audit trail](../adr/004-audit-trail.md).
- [Architecture analysis](payment-architecture-analysis.md) and [State/Command pattern notes and TDD evidence](payment-patterns.md).
- [Payment API and owner integration contracts](../payment-api.md).
