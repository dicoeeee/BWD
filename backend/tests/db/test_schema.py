"""Compare PostgreSQL's parsed definitions, including expression indexes and defaults."""

from collections import Counter

import pytest
from sqlalchemy import Connection, Engine, inspect

from bwd.kernel.settings import ROOT

SCHEMAS = ("public", "legacy_eval")


def catalog(conn: Connection) -> dict:
    inspector = inspect(conn)
    tables = {
        (schema, table)
        for schema in SCHEMAS
        for table in inspector.get_table_names(schema=schema)
        if table != "alembic_version"
    }
    assert Counter(schema for schema, _ in tables) == {"public": 23, "legacy_eval": 4}
    result = {key: {"columns": [], "constraints": [], "indexes": []} for key in tables}
    for key, query in {
        "columns": """
            SELECT n.nspname, t.relname, a.attname, format_type(a.atttypid, a.atttypmod),
                   a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
            FROM pg_attribute a JOIN pg_class t ON t.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            LEFT JOIN pg_attrdef d ON d.adrelid = t.oid AND d.adnum = a.attnum
            WHERE a.attnum > 0 AND NOT a.attisdropped AND t.relkind = 'r'
              AND n.nspname IN ('public','legacy_eval')
            ORDER BY a.attnum
        """,
        "constraints": """
            SELECT n.nspname, t.relname, c.conname, pg_get_constraintdef(c.oid), c.convalidated
            FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname IN ('public','legacy_eval') ORDER BY c.conname
        """,
        "indexes": """
            SELECT schemaname, tablename, indexname, indexdef FROM pg_indexes
            WHERE schemaname IN ('public','legacy_eval') ORDER BY indexname
        """,
    }.items():
        for schema, table, *definition in conn.exec_driver_sql(query):
            if (schema, table) in result:
                result[schema, table][key].append(tuple(definition))
    assert (
        conn.exec_driver_sql("""
        SELECT COUNT(*) FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid JOIN pg_class p ON p.oid = c.confrelid
        WHERE c.contype = 'f' AND t.relnamespace <> p.relnamespace
    """).scalar_one()
        == 0
    )
    assert ("summary_embedding", "vector(512)", False, None) in result["public", "kb_blobs"][
        "columns"
    ]
    return result


@pytest.fixture(scope="module")
def reference(db_factory) -> dict:
    with db_factory() as engine, engine.begin() as conn:
        conn.exec_driver_sql((ROOT / "contracts/db/schema.sql").read_text())
        return catalog(conn)


def compare(expected: dict, actual: dict) -> None:
    assert actual.keys() == expected.keys()
    for table, components in expected.items():
        for name, rows in components.items():
            assert actual[table][name] == rows, (table, name)
    counts = {
        field: sum(len(table[field]) for table in actual.values())
        for field in ("columns", "constraints", "indexes")
    }
    print(f"Catalog matches: 23 public + 4 legacy_eval, 0 cross-schema FKs, vector(512), {counts}")


def test_migration_matches_27_table_contract(reference: dict, migrated: Engine) -> None:
    with migrated.connect() as conn:
        compare(reference, catalog(conn))


def test_orm_matches_27_table_contract(reference: dict, db_factory) -> None:
    from bwd.kernel.db import Base

    assert {
        (m.local_table.schema or "public", m.local_table.name) for m in Base.registry.mappers
    } == reference.keys()
    with db_factory() as engine, engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE EXTENSION vector; CREATE EXTENSION pg_trgm; CREATE SCHEMA legacy_eval"
        )
        Base.metadata.create_all(conn)
        compare(reference, catalog(conn))
