from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text

from rankwise.db.models import SCHEMA_REVISION, Base
from tests.integration.conftest import make_alembic_config

# Autogenerate ignores CHECK constraints, generated columns and index options,
# so the two schemas are also compared through the PostgreSQL catalog.
_CATALOG_QUERIES = (
    """
    SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
           a.attidentity, a.attgenerated, pg_get_expr(d.adbin, d.adrelid)
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid AND c.relkind = 'r'
    LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
    WHERE c.relnamespace = 'public'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
      AND c.relname <> 'alembic_version'
    """,
    """
    SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
    FROM pg_constraint
    WHERE connamespace = 'public'::regnamespace
      AND conrelid <> 0 AND conrelid::regclass::text <> 'alembic_version'
    """,
    """
    SELECT tablename, indexname, indexdef FROM pg_indexes
    WHERE schemaname = 'public' AND tablename <> 'alembic_version'
    """,
)


def _catalog(engine: Engine) -> list[set[tuple[object, ...]]]:
    with engine.connect() as connection:
        return [{tuple(row) for row in connection.execute(text(q))} for q in _CATALOG_QUERIES]


def test_models_name_the_migration_head() -> None:
    script = ScriptDirectory.from_config(make_alembic_config(""))
    assert script.get_heads() == [SCHEMA_REVISION]


def test_upgrade_downgrade_upgrade(empty_database_url: str) -> None:
    config = make_alembic_config(empty_database_url)
    engine = create_engine(empty_database_url)
    try:
        command.upgrade(config, "head")
        first = _catalog(engine)
        assert set(inspect(engine).get_table_names()) == {"alembic_version", *Base.metadata.tables}

        command.downgrade(config, "base")
        assert inspect(engine).get_table_names() == ["alembic_version"]

        command.upgrade(config, "head")
        assert _catalog(engine) == first
    finally:
        engine.dispose()


def test_autogenerate_finds_no_difference(database_url: str) -> None:
    command.check(make_alembic_config(database_url))


def test_migrations_build_the_same_catalog_as_the_models(
    database_url: str, empty_database_url: str
) -> None:
    migrated = create_engine(database_url)
    declared = create_engine(empty_database_url)
    try:
        with declared.begin() as connection:
            connection.execute(text("CREATE EXTENSION vector"))
            Base.metadata.create_all(connection)
        assert _catalog(migrated) == _catalog(declared)
    finally:
        migrated.dispose()
        declared.dispose()
