"""Static checks for the additive migration chain (no database is touched)."""

import ast
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[3] / "migrations" / "versions"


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


def _revisions() -> dict[str, dict[str, object]]:
    result = {}
    for path in sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py")):
        info = _revision_info(path)
        result[str(info["revision"])] = info
    return result


def _upgrade_calls(path: Path) -> list[tuple[str, str | None, str | None]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    upgrade = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
    )
    calls: list[tuple[str, str | None, str | None]] = []
    for node in ast.walk(upgrade):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op"
        ):
            continue
        first = second = None
        if node.args and isinstance(node.args[0], ast.Constant):
            first = node.args[0].value
        if len(node.args) > 1:
            second_arg = node.args[1]
            if isinstance(second_arg, ast.Constant):
                second = second_arg.value
            elif (
                isinstance(second_arg, ast.Call)
                and isinstance(second_arg.func, ast.Attribute)
                and second_arg.func.attr == "Column"
                and second_arg.args
                and isinstance(second_arg.args[0], ast.Constant)
            ):
                second = second_arg.args[0].value
        calls.append((node.func.attr, first, second))
    return calls


def test_migration_chain_is_linear_with_0017_as_the_only_head():
    revisions = _revisions()

    assert set(revisions) == {
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
        "0010",
        "0011",
        "0012",
        "0013",
        "0014",
        "0015",
        "0016",
        "0017",
    }
    assert revisions["0005"]["down_revision"] == "0004"
    assert revisions["0006"]["down_revision"] == "0005"
    assert revisions["0007"]["down_revision"] == "0006"
    assert revisions["0008"]["down_revision"] == "0007"
    assert revisions["0009"]["down_revision"] == "0008"
    assert revisions["0010"]["down_revision"] == "0009"
    assert revisions["0011"]["down_revision"] == "0010"
    assert revisions["0012"]["down_revision"] == "0011"
    assert revisions["0013"]["down_revision"] == "0012"
    assert revisions["0014"]["down_revision"] == "0013"
    assert revisions["0015"]["down_revision"] == "0014"
    assert revisions["0016"]["down_revision"] == "0015"
    assert revisions["0017"]["down_revision"] == "0016"

    down_revisions = {info["down_revision"] for info in revisions.values() if info["down_revision"]}
    heads = set(revisions) - down_revisions
    assert heads == {"0017"}


def test_migration_0009_seeds_the_fixed_platform_account_and_wallet():
    text = (VERSIONS / "0009_platform_account.py").read_text(encoding="utf-8")

    assert "00000000-0000-0000-0000-000000000001" in text
    assert "00000000-0000-0000-0000-000000000002" in text
    assert "PLATFORM" in text
    assert "ON CONFLICT" in text


def test_migration_0005_upgrade_is_additive_only():
    path = VERSIONS / "0005_agents_wallet_topups.py"
    calls = _upgrade_calls(path)

    methods = {method for method, _, _ in calls}
    assert methods <= {"add_column", "create_table", "create_index", "create_check_constraint"}
    assert not any(method.startswith(("drop_", "alter_")) for method in methods)

    added_columns = {(table, column) for method, table, column in calls if method == "add_column"}
    assert added_columns == {
        ("accounts", "terminal_code"),
        ("accounts", "shop_name"),
        ("accounts", "shop_address"),
    }

    created_tables = {table for method, table, _ in calls if method == "create_table"}
    assert created_tables == {"wallet_top_ups"}

    check_constraints = {
        (name, table) for method, name, table in calls if method == "create_check_constraint"
    }
    assert check_constraints == {("ck_accounts_agent_shop_details", "accounts")}
