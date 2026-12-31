"""A small PostgreSQL job queue.

Jobs are enqueued in the caller's transaction, so a job exists only if the change that needed it
was saved. Workers claim with SKIP LOCKED and hold a lease; if a worker dies, the lease runs out and
another worker picks the job up. Handlers must therefore be safe to run twice.
"""

import logging
import random
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Update, and_, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import SessionLocal, utcnow
from app.models import Job

log = logging.getLogger("jobs")
LEASE = timedelta(minutes=3)
HEARTBEAT_SECONDS = 45

# handler(db, payload, attempt, is_last_attempt)
Handler = Callable[[Session, dict[str, Any], int, bool], None]


class PermanentError(Exception):
    """Retrying will not help."""


def enqueue(
    db: Session,
    kind: str,
    payload: dict[str, Any],
    dedupe_key: str | None = None,
    run_at: datetime | None = None,
) -> bool:
    """Returns False if a job with the same dedupe_key is already waiting or running."""
    result = db.execute(
        insert(Job)
        .values(kind=kind, payload=payload, dedupe_key=dedupe_key, run_at=run_at or utcnow())
        .on_conflict_do_nothing(
            index_elements=["dedupe_key"], index_where=text("status IN ('queued','running')")
        )
        .returning(Job.id)
    )
    return result.first() is not None


def backoff(attempt: int) -> timedelta:
    """About 30 s, 1 min, 2 min, 4 min, capped at 30 min, with jitter."""
    return timedelta(seconds=min(30 * 2 ** (attempt - 1), 1800) * random.uniform(0.8, 1.2))  # noqa: S311


def claim(db: Session) -> Job | None:
    now = utcnow()
    job = db.scalar(
        select(Job)
        .where(
            or_(
                and_(Job.status == "queued", Job.run_at <= now),
                and_(Job.status == "running", Job.lease_until < now),
            )
        )
        .order_by(Job.run_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job:
        job.status = "running"
        job.attempts += 1
        job.lease_until = now + LEASE
    db.commit()
    return job


@contextmanager
def keep_lease(extend: Callable[[datetime], Update]) -> Iterator[None]:
    """While the work inside goes on, move its lease forward, so that no other worker takes it over."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with SessionLocal.begin() as db:
                    db.execute(extend(utcnow() + LEASE))
            except Exception:
                log.exception("could not extend a lease")

    threading.Thread(target=beat, daemon=True).start()
    try:
        yield
    finally:
        stop.set()


def run_next(handlers: dict[str, Handler], session_factory: Callable[[], Session] = SessionLocal) -> bool:
    """Run one job if any is due. Returns whether a job was run."""
    with session_factory() as db:
        job = claim(db)
        if job is None:
            return False
        job_id, kind, payload = job.id, job.kind, job.payload
        attempt, max_attempts = job.attempts, job.max_attempts

    last = attempt >= max_attempts
    lease = update(Job).where(Job.id == job_id)
    values: dict[str, Any] = {"status": "succeeded", "last_error": None}
    try:
        if attempt > max_attempts:
            raise PermanentError("The worker stopped repeatedly while running this job.")
        # The handler has its own session, which it may commit, roll back or clear as it needs.
        with keep_lease(lambda until: lease.values(lease_until=until)), session_factory() as db:
            handlers[kind](db, payload, attempt, last)
    except Exception as exc:
        log.warning("job %s (%s) attempt %s failed: %s", job_id, kind, attempt, type(exc).__name__)
        values["last_error"] = f"{type(exc).__name__}: {exc}"[:1000]
        if last or isinstance(exc, PermanentError):
            values["status"] = "failed"
        else:
            values |= {"status": "queued", "run_at": utcnow() + backoff(attempt)}
    if values["status"] != "queued":
        values["finished_at"] = utcnow()
    with session_factory() as db:
        db.execute(update(Job).where(Job.id == job_id).values(lease_until=None, **values))
        db.commit()
    return True
