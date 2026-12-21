"""Static checks for the Notifications migration 0013 (no database is touched)."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.notifications.models import Notification

ROOT = Path(__file__).resolve().parents[3]
VERSIONS = ROOT / "migrations" / "versions"
MIGRATION = VERSIONS / "0013_notifications.py"
DIALECT = postgresql.dialect()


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


class _MigrationRecorder:
    """Capture the operations a migration asks Alembic to run."""

    def __init__(self) -> None:
        self.metadata = sa.MetaData()
        self.tables: dict[str, sa.Table] = {}
        self.indexes: list[tuple[str, str, tuple[str, ...], bool]] = []
        self.events: list[tuple[str, str]] = []

    def create_table(self, name: str, *items: object, **kwargs: object) -> None:
        self.tables[name] = sa.Table(name, self.metadata, *items, **kwargs)
        self.events.append(("create_table", name))

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[str],
        unique: bool = False,
        **kwargs: object,
    ) -> None:
        self.indexes.append((name, table_name, tuple(columns), unique))
        self.events.append(("create_index", name))

    def drop_index(self, name: str, *, table_name: str, **kwargs: object) -> None:
        self.events.append(("drop_index", name))

    def drop_table(self, name: str, **kwargs: object) -> None:
        self.events.append(("drop_table", name))


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("notifications_migration_0013", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _column_signature(column: sa.Column) -> tuple[object, ...]:
    default = column.server_default
    if default is None:
        default_text = None
    else:
        argument = default.arg
        default_text = (
            str(argument.compile(dialect=DIALECT))
            if isinstance(argument, sa.sql.ClauseElement)
            else str(argument)
        )
    return (
        column.name,
        column.type.compile(dialect=DIALECT),
        getattr(column.type, "native_enum", None),
        tuple(getattr(column.type, "enums", ()) or ()),
        column.nullable,
        default_text,
    )


def _table_signature(table: sa.Table) -> tuple[object, ...]:
    constraints: list[tuple[object, ...]] = []
    for constraint in table.constraints:
        if isinstance(constraint, sa.CheckConstraint):
            constraints.append(
                ("check", constraint.name, " ".join(str(constraint.sqltext).split()))
            )
        elif isinstance(constraint, sa.UniqueConstraint):
            constraints.append(
                ("unique", constraint.name, tuple(col.name for col in constraint.columns))
            )
        elif isinstance(constraint, sa.ForeignKeyConstraint):
            constraints.append(
                (
                    "foreign_key",
                    constraint.name,
                    tuple(col.name for col in constraint.columns),
                    tuple(element.target_fullname for element in constraint.elements),
                )
            )
    return (
        tuple(_column_signature(column) for column in table.columns),
        tuple(column.name for column in table.primary_key.columns),
        tuple(sorted(constraints, key=repr)),
    )


@pytest.fixture()
def recorder(monkeypatch) -> _MigrationRecorder:
    recorder = _MigrationRecorder()
    monkeypatch.setattr(op, "create_table", recorder.create_table)
    monkeypatch.setattr(op, "create_index", recorder.create_index)
    monkeypatch.setattr(op, "drop_index", recorder.drop_index)
    monkeypatch.setattr(op, "drop_table", recorder.drop_table)
    return recorder


@pytest.fixture()
def migration_module(recorder: _MigrationRecorder) -> ModuleType:
    return _load_migration()


@pytest.fixture()
def upgraded(
    recorder: _MigrationRecorder, migration_module: ModuleType
) -> tuple[ModuleType, _MigrationRecorder]:
    migration_module.upgrade()
    return migration_module, recorder


def test_notifications_migration_exists_and_follows_0012_in_chain():
    assert MIGRATION.exists(), f"missing migration: {MIGRATION}"
    assert _revision_info(MIGRATION) == {
        "revision": "0013",
        "down_revision": "0012",
    }

    revisions = {
        str(_revision_info(path)["revision"]): _revision_info(path)
        for path in sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py"))
    }
    assert revisions["0013"]["down_revision"] == "0012"
    assert revisions["0014"]["down_revision"] == "0013"

    down_revisions = {info["down_revision"] for info in revisions.values() if info["down_revision"]}
    heads = set(revisions) - down_revisions
    assert heads == {"0017"}


def test_alembic_env_registers_notification_models():
    env = (ROOT / "migrations" / "env.py").read_text(encoding="utf-8")

    assert "from app.notifications import models" in env


def test_upgrade_creates_notifications_table_matching_the_model(
    upgraded: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded

    assert list(recorder.tables) == ["notifications"]
    assert _table_signature(recorder.tables["notifications"]) == _table_signature(
        Notification.__table__
    )


def test_upgrade_creates_expected_unique_constraint(
    upgraded: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded
    table = recorder.tables["notifications"]
    unique_constraints = [
        (constraint.name, tuple(column.name for column in constraint.columns))
        for constraint in table.constraints
        if isinstance(constraint, sa.UniqueConstraint)
    ]

    assert unique_constraints == [("uq_notifications_notice_channel", ("notice_id", "channel"))]


def test_upgrade_creates_expected_indexes(upgraded: tuple[ModuleType, _MigrationRecorder]):
    _, recorder = upgraded

    assert set(recorder.indexes) == {
        ("ix_notifications_reference", "notifications", ("reference",), False),
        (
            "ix_notifications_status_next_retry",
            "notifications",
            ("status", "next_retry_at"),
            False,
        ),
    }


def test_downgrade_removes_expected_indexes_and_table(
    upgraded: tuple[ModuleType, _MigrationRecorder],
):
    migration_module, recorder = upgraded
    recorder.events.clear()

    migration_module.downgrade()

    assert len(recorder.events) == 3
    assert set(recorder.events) == {
        ("drop_index", "ix_notifications_reference"),
        ("drop_index", "ix_notifications_status_next_retry"),
        ("drop_table", "notifications"),
    }
    assert recorder.events[-1] == ("drop_table", "notifications")
