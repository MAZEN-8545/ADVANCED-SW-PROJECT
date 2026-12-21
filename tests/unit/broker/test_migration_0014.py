"""Static checks for additive broker migration 0014.

The migration must follow 0013 linearly, only add the broker outbox/inbox
schema and leave the local outbox workflow compatible through nullable/default
columns.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VERSIONS = ROOT / "migrations" / "versions"
MIGRATION = VERSIONS / "0014_broker.py"


def _revision_info() -> dict[str, object]:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    info: dict[str, object] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in {"revision", "down_revision"}
        ):
            info[node.targets[0].id] = ast.literal_eval(node.value)
    return info


def _calls(function_name: str) -> list[tuple[str, str | None]]:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == function_name
    )
    calls: list[tuple[str, str | None]] = []
    for node in ast.walk(function):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op"
        ):
            continue
        first = None
        if node.args and isinstance(node.args[0], ast.Constant):
            first = node.args[0].value
        calls.append((node.func.attr, first))
    return calls


def test_0014_follows_0013():
    assert _revision_info() == {"revision": "0014", "down_revision": "0013"}


def test_upgrade_adds_only_outbox_columns_index_and_processed_table():
    calls = _calls("upgrade")
    methods = {method for method, _ in calls}

    assert methods <= {"add_column", "create_index", "create_table"}
    assert {table for method, table in calls if method == "create_table"} == {
        "broker_processed_messages"
    }
    assert {table for method, table in calls if method == "add_column"} == {
        "payment_notification_outbox"
    }
    assert {name for method, name in calls if method == "create_index"} == {
        "ix_payment_notification_outbox_pending_due"
    }


def test_downgrade_removes_only_broker_additions():
    calls = _calls("downgrade")
    methods = {method for method, _ in calls}

    assert methods <= {"drop_table", "drop_index", "drop_column"}
    assert {table for method, table in calls if method == "drop_table"} == {
        "broker_processed_messages"
    }
    assert {table for method, table in calls if method == "drop_column"} == {
        "payment_notification_outbox"
    }
    assert {name for method, name in calls if method == "drop_index"} == {
        "ix_payment_notification_outbox_pending_due"
    }


def test_alembic_env_registers_broker_models():
    env = (ROOT / "migrations" / "env.py").read_text(encoding="utf-8")

    assert "from app.broker import models as broker_models" in env
