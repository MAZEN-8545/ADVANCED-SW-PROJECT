# Hard-case test map

The brief defines eight hard cases (section 2.7). Each has at least one automated
test; most live with the module that owns the behavior so they also run in the
normal unit or PostgreSQL integration suites.

| Hard case | Story | Primary automated evidence |
| --- | --- | --- |
| HC-1 duplicate request returns one payment | US-13 | `tests/integration/test_payment_processing.py::test_hard_case_1_concurrent_identical_requests_return_same_payment` and `test_1000_randomized_concurrent_and_duplicate_requests` |
| HC-2 ElectroCo takes 12 s, payment becomes `Unknown` with funds held | US-16 | `tests/integration/test_payment_processing.py::test_hard_case_2_electroco_12_second_payment_is_unknown` |
| HC-3 AquaCo refusal releases funds and is retried/audited | US-18 | `tests/integration/test_payment_processing.py::test_refusal_then_release_is_auditable_and_notifications_retry` |
| HC-4 concurrent payments never overdraw | US-34 | `tests/integration/test_hc4_payment_concurrency.py::test_hc4_two_simultaneous_payments_from_one_wallet_never_overdraw` and `test_hc4_real_fraud_and_fees_adapters_never_overdraw` |
| HC-5 SMS provider down does not block completion and retries delivery | US-27 | `tests/integration/test_notifications_integration.py::test_hard_case_5_sms_provider_down_keeps_payment_completed_and_retries` |
| HC-6 duplicate TopUpNet callback is ignored and counted | US-17 | `tests/integration/test_biller_callbacks.py::test_duplicate_is_ignored_logged_and_counted` (plus conflicting/unknown/invalid callback tests in the same file) |
| HC-7 settlement lists a Failed payment as SUCCESS, flagged only | US-31 | `tests/unit/reconciliation/test_reconciliation_service.py::test_hard_case_7_failed_payment_listed_as_success_is_only_flagged` |
| HC-8 add a biller without changing existing modules | US-35 | `tests/hard_cases/test_hc8_add_biller.py` (`test_hc8_factory_and_gateway_build_new_biller_from_registry_and_yaml_only`, `test_hc8_gateway_exposes_all_biller_port_operations_for_new_biller`, `test_hc8_new_biller_requires_fee_rule_and_reaches_payment_path`) |

The PostgreSQL integration/concurrency tests skip when `PAYLINK_TEST_DATABASE_URL` is
not configured; CI sets it and runs the full suite. Unit/HTTP/in-process mock tests
run on in-memory SQLite. The HC-8 payment-path test also requires PostgreSQL.

`tests/unit/test_hard_case_inventory.py` checks that every file and test named above
still exists, so this map cannot silently drift from the implementation.
