"""Background worker: runs queued jobs and time-based tasks. Start with `python -m app.worker`."""

import logging
import signal
import threading
import time
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import alerts, apify, backups, bid_files, downloads, file_texts, flow, jobs, price_sheets, scoring
from app.bids import mark_missed_bids
from app.db import SessionLocal, utcnow
from app.ingestion import process_upload, sync_source
from app.models import DataSource, Job, LoginFailure, SyncRun, UserSession
from app.reading import read_document

log = logging.getLogger("worker")
HANDLERS: dict[str, jobs.Handler] = {
    "process_upload": process_upload,
    "read_document": read_document,
    "sync_source": sync_source,
    "send_alerts": alerts.send_alerts,
    "collect_downloads": lambda db, payload, attempt, last: downloads.collect(db),
    "finish_papers": flow.finish_papers_job,
    "rescore": lambda db, payload, attempt, last: scoring.rescore(db),
}
TICK_SECONDS = 30
IDLE_SECONDS = 1.0
FETCH_SECONDS = 3  # between two looks at a running fetch of bids


def queue_sync(db: Session, source_id: int) -> bool:
    return jobs.enqueue(db, "sync_source", {"source_id": source_id}, dedupe_key=f"sync:{source_id}")


def queue_due_syncs(db: Session) -> int:
    """Queue each enabled source whose interval has passed since its last run started."""
    now = utcnow()
    last_started = (
        select(func.max(SyncRun.started_at))
        .where(SyncRun.source_id == DataSource.id)
        .correlate(DataSource)
        .scalar_subquery()
    )
    rows = db.execute(
        select(DataSource.id, DataSource.interval_minutes, last_started).where(
            DataSource.enabled, DataSource.interval_minutes.is_not(None)
        )
    ).all()
    queued = 0
    for source_id, interval, started in rows:
        if started is None or started + timedelta(minutes=interval) <= now:
            queued += queue_sync(db, source_id)
    db.commit()
    return queued


def tidy(db: Session) -> None:
    now = utcnow()
    db.execute(delete(UserSession).where(UserSession.expires_at < now))
    db.execute(delete(LoginFailure).where(LoginFailure.created_at < now - timedelta(days=1)))
    db.execute(delete(Job).where(Job.status == "succeeded", Job.finished_at < now - timedelta(days=7)))
    # A run whose worker died never finished; do not leave it showing as running.
    db.execute(
        update(SyncRun)
        .where(SyncRun.status == "running", SyncRun.started_at < now - timedelta(hours=2))
        .values(status="failed", finished_at=now, error="The worker stopped during this sync.")
    )
    db.commit()


def tick() -> None:
    for task in (
        lambda db: mark_missed_bids(db, utcnow()),
        queue_due_syncs,
        apify.start_daily,
        flow.fill_all_items,
        scoring.rescore,
        alerts.new_high_bids,
        alerts.bid_deadlines,
        alerts.question_deadlines,
        alerts.expiring_documents,
        backups.check,
        alerts.queue_deliveries,
        downloads.collect,
        bid_files.remove_read,
        apify.settle_costs,
        price_sheets.refresh_due,
        tidy,
    ):
        try:
            with SessionLocal() as db:
                task(db)
        except Exception:
            log.exception("scheduled task failed")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    log.info("worker started")
    # Next to the jobs, so that a long scan never keeps "Fetch bids" or an upload waiting.
    threading.Thread(target=file_texts.run, args=(stop,), daemon=True).start()
    next_tick = next_fetch = 0.0
    while not stop.is_set():
        if time.monotonic() >= next_tick:
            tick()
            next_tick = time.monotonic() + TICK_SECONDS
        try:
            if downloads.something_new():  # so that a PDF is here seconds after its download
                with SessionLocal() as db:
                    downloads.collect(db)
            if time.monotonic() >= next_fetch:
                with SessionLocal() as db:
                    apify.advance(db)
                next_fetch = time.monotonic() + FETCH_SECONDS
            worked = jobs.run_next(HANDLERS)
        except Exception:
            log.exception("could not run a job")
            worked = False
        if not worked:
            stop.wait(IDLE_SECONDS)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
