from collections.abc import Iterator
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

# Without hide_parameters, a database error would write costs or password hashes to the log.
_most = get_settings().db_connections
_kept = min(_most, 10)
engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    pool_size=_kept,
    max_overflow=_most - _kept,
    hide_parameters=True,
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """One transaction per request. Routes commit explicitly; anything uncommitted is rolled back."""
    with SessionLocal() as session:
        yield session


def utcnow() -> datetime:
    return datetime.now(UTC)
