"""Static checks for the catalog migration 0007 (no database is touched).

The migration is loaded with Alembic's ``op`` functions replaced by recorders, so the
test can compare the declared tables against the ORM metadata without applying any DDL.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.biller_catalog.models import Biller, BillerService, ServiceInputField

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0007_biller_catalog.py"
DIALECT = postgresql.dialect()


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
    spec = importlib.util.spec_from_file_location("catalog_migration_0007", MIGRATION)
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
def upgraded_migration(
    recorder: _MigrationRecorder, migration_module: ModuleType
) -> tuple[ModuleType, _MigrationRecorder]:
    migration_module.upgrade()
    return migration_module, recorder


def test_catalog_migration_follows_the_audit_migration(migration_module: ModuleType):
    assert migration_module.revision == "0007"
    assert migration_module.down_revision == "0006"


def test_upgrade_creates_catalog_tables_in_dependency_order(
    upgraded_migration: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded_migration

    assert list(recorder.tables) == ["billers", "biller_services", "service_input_fields"]


def test_billers_table_matches_the_model(upgraded_migration: tuple[ModuleType, _MigrationRecorder]):
    _, recorder = upgraded_migration

    assert _table_signature(recorder.tables["billers"]) == _table_signature(Biller.__table__)


def test_biller_services_table_matches_the_model(
    upgraded_migration: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded_migration

    assert _table_signature(recorder.tables["biller_services"]) == _table_signature(
        BillerService.__table__
    )


def test_service_input_fields_table_matches_the_model(
    upgraded_migration: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded_migration

    assert _table_signature(recorder.tables["service_input_fields"]) == _table_signature(
        ServiceInputField.__table__
    )


def test_upgrade_creates_the_biller_service_lookup_index(
    upgraded_migration: tuple[ModuleType, _MigrationRecorder],
):
    _, recorder = upgraded_migration

    assert recorder.indexes == [
        ("ix_biller_services_biller_id", "biller_services", ("biller_id",), False)
    ]


def test_downgrade_drops_catalog_objects_in_reverse_dependency_order(
    upgraded_migration: tuple[ModuleType, _MigrationRecorder],
):
    migration_module, recorder = upgraded_migration
    recorder.events.clear()

    migration_module.downgrade()

    assert recorder.events == [
        ("drop_table", "service_input_fields"),
        ("drop_index", "ix_biller_services_biller_id"),
        ("drop_table", "biller_services"),
        ("drop_table", "billers"),
    ]


def test_env_registers_catalog_models_for_autogenerate():
    env = (ROOT / "migrations" / "env.py").read_text(encoding="utf-8")

    assert "from app.biller_catalog import models as catalog_models  # noqa: F401" in env
