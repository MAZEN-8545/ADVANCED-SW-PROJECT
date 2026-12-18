# Design pack (source files, not screenshots)

| File | Diagram | Owner | Reviewer |
| --- | --- | --- | --- |
| `use-case.puml` | Use-case diagram | Elsawy (with Mokhtar) | Mokhtar |
| `Domain-classes.puml` | Domain class diagram (wallet has available + held balance) | Mokhtar | Elsawy |
| `pay-a-bill-main.puml` | Pay a bill (brief 2.2, steps 1 to 8) | Mokhtar | Elsawy |
| `pay-a-bill-unknown-callback.puml` | Unknown re-query and TopUpNet callback flow | Mokhtar | Elsawy |
| `refund-failed-payment.puml` | Refund a failed payment | Mokhtar | Elsawy |
| `paymentlifecycle.puml` | Payment state diagram (exactly brief 2.5) | Yasser | Mokhtar |
| `erdaigram.puml` | ER diagram, at least 10 tables | Yasser | Mokhtar |
| `Monolithic-architecture.puml` | High-level monolithic architecture (modules, shared database, external billers) | Mazen | Yasser |

Rendered exports are kept next to the sources where available (`use-case.png`,
`PayABill_Part1_MainFlow.png`, `PayABill_Part2_UnknownAndCallback.png`,
`RefundFailedPayment.png`, `Monolithic-architecture.png` and PDFs). Names of classes,
states and tables must match across all diagrams and the requirements pack.

## Phase 2

- Architecture decisions: [layered modular monolith](../adr/001-layered-modular-monolith.md),
  [module communication](../adr/002-module-communication.md),
  [data ownership](../adr/003-data-ownership.md),
  [audit trail](../adr/004-audit-trail.md) and
  [notifications contract](../adr/005-notifications-template-and-delivery-contract.md).
- [Architecture analysis](payment-architecture-analysis.md) and
  [pattern notes with TDD evidence](payment-patterns.md).
- [Payment API and owner integration contracts](../payment-api.md),
  [Accounts & Wallet API](../accounts-wallet-api.md),
  [Biller Catalog API](../catalog-api.md) and
  [mock biller contracts](../mock-billers.md).
- [Deployment and rollback guide](../deployment.md) and
  [Phase 2 final report](../phase-2-final-report.md).
