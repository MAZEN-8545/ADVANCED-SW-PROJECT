# Phase 2 pattern notes — Elsawy

The starting checkout had an empty Payment Processing module and these designs in PlantUML. The “before” examples below are initial design sketches considered in this implementation session; there are no prior implementations or commits for them. Technical critiques are recorded for Elsawy's review.

## State — payment lifecycle

- **Problem:** Enforce the nine lifecycle edges for submit, send, callback, re-query and reconciliation. An invalid transition must leave state unchanged.
- **Before:** The natural initial sketch was a status enum and a transition dictionary checked directly in `PaymentService`; nothing in Phase 1 executable code enforced it.
- **AI refactoring prompt (Phase 2 request excerpt):** “Implement the State design pattern for payment lifecycle management. Enforce valid state transitions and reject illegal transitions (FR-11).”
- **Initial AI suggestion:** Validate `(current, next)` in the orchestrator using a map of allowed targets.
- **Technical critique:** A map alone could validate the edges but would leave the service responsible for state behavior. Copying role, wallet or biller concerns into per-state subclasses would also make transactional behavior harder to trace. The state needs one validation interface whose outcome is independent of those concerns.
- **Final:** `PaymentState` delegates `can_transition_to` and `transition_to` to the current immutable `LifecycleState`. Each of the eight instances declares its own successors. `PaymentService` applies a legal transition under a transaction and appends its event; money side effects are coordinated at that same transaction boundary. `Completed`, `Rejected` and `Refunded` have no successors. `Unknown` can only move to `Completed` or `Failed` based on definitive evidence.
- **References:** [`state.py`](../../app/payment_processing/state.py), [`service.py`](../../app/payment_processing/service.py), [`paymentlifecycle.puml`](paymentlifecycle.puml), [prompt log #18](../prompt-log.md).

### State TDD evidence (working-tree sequence)

1. **Red:** Added [`test_state.py`](../../tests/unit/payment_processing/test_state.py) with all 64 independently specified source/target pairs. `python -m pytest tests/unit/payment_processing/test_state.py` failed at collection with `ModuleNotFoundError: No module named 'app.payment_processing.state'`. This is a missing-implementation red, not an observed incorrect transition in an earlier implementation.
2. **Green:** Added the State implementation, reran the matrix, and observed **64 passed**.
3. **Refactor:** Extracted the guard as `allows()` with a shared non-mutating `can_transition_to()` check, verified that it agreed with every mutating path, and supplied a concrete parameter collection to remove a pytest deprecation warning. Reran: **64 passed**.

Git history contains no earlier Phase 2 State commits. No commits were created in this task. Evidence here is the actual execution order and test results, not a synthetic Git history.

## Command — re-query an Unknown payment

- **Problem:** Invoke the same bounded, read-only status lookup from normal polling or recovery, while allowing another worker or the callback to win safely.
- **Before:** No retry code existed. The initial sketch was one in-memory background coroutine per Unknown payment, sleeping between status checks.
- **AI refactoring prompt (Phase 2 request excerpt):** “Implement the Command design pattern for payment retry operations. Retry/re-query payments in the `Unknown` state after [1, 5, and 15 minutes].”
- **Initial AI suggestion:** A coroutine wakes for the next retry and calls the adapter, then sleeps again if it cannot resolve the payment.
- **Technical critique:** Process exit discards timers. Relative sleeps drift after slow calls and restarts. Multiple workers can overlap with each other or a callback, causing duplicate side effects if they apply results without a database guard.
- **Final:** The worker is the invoker. `RequeryPayment(reference)` is the command, and the worker/service pair claims and applies the result. The invoker discovers work by persisted due time. It uses an expiring token to claim work before any network call; result application checks the token and current state in a new row-locked transaction. The first definitive response wins. The attempt counter advances only when a claimed result is recorded; a crashed query can be repeated safely because status lookup is read-only. After the third recorded inconclusive result, funds remain held for authoritative evidence.
- **References:** [`retries.py`](../../app/payment_processing/retries.py), [`models.py`](../../app/payment_processing/models.py), [`pay-a-bill-unknown-callback.puml`](pay-a-bill-unknown-callback.puml), [prompt log #21](../prompt-log.md), [`test_payment_processing.py`](../../tests/integration/test_payment_processing.py).
