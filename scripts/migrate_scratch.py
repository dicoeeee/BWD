"""Round-trip on a dedicated mock database. Only postgres and bwd_migrate_test are opened."""

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from bwd.kernel.db import Base
from bwd.kernel.settings import ROOT, Settings

SCRATCH = "bwd_migrate_test"


def round_trip(settings: Settings) -> None:
    working = settings.local_database()
    if working in (SCRATCH, "postgres"):
        raise ValueError(f"The working database must be distinct from {SCRATCH} and postgres")
    with psycopg.connect(settings.postgres_dsn, dbname="postgres", autocommit=True) as admin:
        admin.execute("SELECT pg_advisory_lock(hashtext('bwd:migrate:scratch'))")
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (SCRATCH,)).fetchone():
            admin.execute("CREATE DATABASE bwd_migrate_test TEMPLATE template0")

        engine = create_engine(
            "postgresql+psycopg://",
            creator=lambda: psycopg.connect(settings.postgres_dsn, dbname=SCRATCH),
        )
        try:
            with engine.connect() as connection:
                if connection.scalar(text("SELECT current_database()")) != SCRATCH:
                    raise RuntimeError("Scratch database identity check failed")
                connection.commit()
                config = Config(ROOT / "backend/alembic.ini")
                config.attributes["connection"] = connection
                for operation, revision in (
                    (command.upgrade, "head"),
                    (command.downgrade, "base"),
                    (command.upgrade, "head"),
                ):
                    operation(config, revision)
                    inspector = inspect(connection)
                    public = set(inspector.get_table_names(schema="public")) - {"alembic_version"}
                    legacy = set(inspector.get_table_names(schema="legacy_eval"))
                    actual = public | {f"legacy_eval.{t}" for t in legacy}
                    expected = set(Base.metadata.tables) if revision == "head" else set()
                    if actual != expected:
                        raise RuntimeError(
                            f"Unexpected scratch schema at {revision}: {sorted(actual ^ expected)}"
                        )
                    connection.commit()
                    print(
                        f"{SCRATCH}: {operation.__name__} {revision} OK "
                        f"(public={len(public)}, legacy_eval={len(legacy)})"
                    )
        finally:
            engine.dispose()


if __name__ == "__main__":
    round_trip(Settings())
