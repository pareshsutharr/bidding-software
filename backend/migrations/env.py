from alembic import context

from app.db import engine
from app.models import Base


def run() -> None:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            # Two containers starting together must not migrate at the same time.
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(727000)")
            context.run_migrations()


run()
