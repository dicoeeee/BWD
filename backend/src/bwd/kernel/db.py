"""No connections or sessions are created at import time."""

from sqlalchemy import Engine, create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from bwd.kernel.models import Base as Base
from bwd.kernel.settings import Settings


def create_db_engine(settings: Settings) -> Engine:
    url = make_url(settings.postgres_dsn).set(drivername="postgresql+psycopg")
    return create_engine(url, pool_pre_ping=True)


def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Use factory.begin() for commit on success and rollback on exception."""
    return sessionmaker(bind=engine, expire_on_commit=False)
