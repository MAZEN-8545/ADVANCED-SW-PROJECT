"""Keep the hard-case map aligned with the actual automated tests."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

HARD_CASES = {
    "tests/integration/test_payment_processing.py": {
        "test_hard_case_1_concurrent_identical_requests_return_same_payment",
        "test_1000_randomized_concurrent_and_duplicate_requests",
        "test_hard_case_2_electroco_12_second_payment_is_unknown",
        "test_refusal_then_release_is_auditable_and_notifications_retry",
    },
    "tests/integration/test_hc4_payment_concurrency.py": {
        "test_hc4_two_simultaneous_payments_from_one_wallet_never_overdraw",
        "test_hc4_real_fraud_and_fees_adapters_never_overdraw",
    },
    "tests/integration/test_notifications_integration.py": {
        "test_hard_case_5_sms_provider_down_keeps_payment_completed_and_retries",
    },
    "tests/integration/test_biller_callbacks.py": {
        "test_duplicate_is_ignored_logged_and_counted",
    },
    "tests/unit/reconciliation/test_reconciliation_service.py": {
        "test_hard_case_7_failed_payment_listed_as_success_is_only_flagged",
    },
    "tests/hard_cases/test_hc8_add_biller.py": {
        "test_hc8_factory_and_gateway_build_new_biller_from_registry_and_yaml_only",
        "test_hc8_gateway_exposes_all_biller_port_operations_for_new_biller",
        "test_hc8_new_biller_requires_fee_rule_and_reaches_payment_path",
    },
}


def _test_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }


def test_every_hard_case_has_named_automated_evidence():
    for relative, expected in HARD_CASES.items():
        path = ROOT / relative
        assert path.exists(), relative
        missing = expected - _test_names(path)
        assert not missing, f"{relative} missing {sorted(missing)}"


def test_hard_case_map_lists_all_eight_cases():
    text = (ROOT / "tests" / "hard_cases" / "README.md").read_text(encoding="utf-8")
    for number in range(1, 9):
        assert f"| HC-{number} " in text
