from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings


def connection_options(settings: Settings) -> dict:
    options: dict = {}
    if make_url(settings.database_url).port == 6543:
        # Supabase's "transaction mode" gives every transaction another connection, so nothing prepared stays.
        options["prepare_threshold"] = None
    if settings.vercel:  # encrypted, and only to a server that proves it is Supabase
        options["sslmode"] = "verify-full"
        options["sslrootcert"] = str(Path(__file__).with_name("supabase-ca.crt"))
    return options


# Without hide_parameters, a database error would write costs or password hashes to the log.
_most = get_settings().db_connections
_kept = min(_most, 4)  # the others are closed after use: Supabase allows 15 for everything together
engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    pool_size=_kept,
    max_overflow=_most - _kept,
    hide_parameters=True,
    connect_args=connection_options(get_settings()),
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """One transaction per request. Routes commit explicitly; anything uncommitted is rolled back."""
    with SessionLocal() as session:
        yield session


def utcnow() -> datetime:
    return datetime.now(UTC)
