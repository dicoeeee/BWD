from alembic import context
from sqlalchemy.engine import Connection

from bwd.kernel.db import Base, create_db_engine
from bwd.kernel.settings import Settings


def migrate(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_schemas=True,
        version_table_schema="public",
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif (supplied := context.config.attributes.get("connection")) is not None:
    migrate(supplied)
else:
    engine = create_db_engine(Settings())
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()
