"""Exercise migrations only on the dedicated PostgreSQL scratch database."""

import psycopg
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from bwd.kernel.settings import ROOT, Settings

SCRATCH = "bwd_migrate_test"


def round_trip(settings: Settings) -> None:
    if settings.adapter_mode != "mock":
        raise ValueError("Scratch migrations require the local mock environment")
    with psycopg.connect(settings.postgres_dsn, autocommit=True) as admin:
        if admin.execute("SELECT current_database()").fetchone() == (SCRATCH,):
            raise ValueError(f"The active working database must be distinct from {SCRATCH}")
        admin.execute("SELECT pg_advisory_lock(hashtext('bwd:migrate:scratch'))")
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (SCRATCH,)).fetchone():
            admin.execute("CREATE DATABASE bwd_migrate_test")

        engine = create_engine(
            "postgresql+psycopg://",
            creator=lambda: psycopg.connect(settings.postgres_dsn, dbname=SCRATCH),
        )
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
                print(f"{SCRATCH}: {operation.__name__} {revision} OK")
        engine.dispose()


if __name__ == "__main__":
    round_trip(Settings())
