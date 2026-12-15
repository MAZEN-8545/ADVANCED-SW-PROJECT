"""Static checks for the additive fee-configuration migration 0008.

No database is touched. The migration chain must stay linear and the newest
migration must only add the two configuration tables.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VERSIONS = ROOT / "migrations" / "versions"
MIGRATION = VERSIONS / "0008_fees_commissions_config.py"


def _revision_info(path: Path) -> dict[str, object]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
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


def test_0008_follows_0007():
    assert _revision_info(MIGRATION) == {
        "revision": "0008",
        "down_revision": "0007",
    }


def test_upgrade_creates_only_the_two_configuration_tables():
    calls = _calls("upgrade")

    methods = {method for method, _ in calls}
    assert methods <= {"create_table", "create_check_constraint"}
    assert not any(method.startswith(("drop_", "alter_")) for method in methods)

    created_tables = {table for method, table in calls if method == "create_table"}
    assert created_tables == {"fee_config", "fee_config_audit"}


def test_downgrade_drops_only_the_two_configuration_tables():
    calls = _calls("downgrade")

    methods = {method for method, _ in calls}
    assert methods <= {"drop_table"}

    dropped_tables = {table for method, table in calls if method == "drop_table"}
    assert dropped_tables == {"fee_config", "fee_config_audit"}


def test_alembic_env_registers_the_fee_models():
    env = (ROOT / "migrations" / "env.py").read_text(encoding="utf-8")

    assert "from app.fees_commissions import models" in env
