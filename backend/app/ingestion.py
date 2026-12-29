"""Reading bids from sources: uploads and scheduled syncs. These run in the worker."""

import logging
from collections import Counter
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import jobs
from app.bids import FIELD_LABELS, BidRecord, apply_record, attach_document
from app.config import get_settings
from app.db import utcnow
from app.details import save_details
from app.errors import AppError, Conflict
from app.gem_pdf import scan_file
from app.jobs import PermanentError
from app.models import Bid, DataSource, DocumentRead, StoredFile, SyncRun, UploadItem, User
from app.reading import queue_read
from app.sources.base import BidSource
from app.sources.manual import BidNumberNotFound, ManualListSource, ManualPdfSource
from app.sources.mock import MockSource
from app.storage import get_storage

log = logging.getLogger("ingestion")
BATCH = 200
MAX_REPORTED_ERRORS = 50

# Scheduled sources by kind. ApiSource is added here in Phase 7, once its documentation is confirmed.
SOURCE_KINDS: dict[str, Callable[[dict[str, Any]], BidSource]] = {"mock": MockSource}


def explain(exc: ValidationError) -> str:
    """Turn a validation error into something a person can act on."""
    parts = []
    for error in exc.errors():
        field = str(error["loc"][0]) if error["loc"] else ""
        if field == "bid_number":
            text = "Bid number is missing" if error["type"] == "missing" else "Bid number is not valid"
            parts.append(f"{text} (expected a form like GEM/2026/B/1234567)")
        else:
            parts.append(f"{FIELD_LABELS.get(field, field)}: '{str(error['input'])[:60]}' is not valid")
    return "; ".join(parts)


def ingest(
    db: Session, source: BidSource, company_id: int, actor: User | None, first_row: int = 1
) -> tuple[Counter[str], list[str]]:
    """Save every valid record. A bad record is reported and does not stop the others."""
    counts: Counter[str] = Counter()
    errors: list[str] = []
    for index, raw in enumerate(source.fetch()):
        try:
            extra = raw.pop("details", None)
            record = BidRecord.model_validate(raw)
            with db.begin_nested():
                bid, outcome = apply_record(
                    db,
                    company_id=company_id,
                    record=record,
                    source=source.key,
                    actor=actor,
                    is_mock=source.is_mock,
                )
                if extra:
                    save_details(db, bid, source.key, extra)
            counts[outcome] += 1
        except ValidationError as exc:
            counts["failed"] += 1
            if len(errors) < MAX_REPORTED_ERRORS:
                errors.append(f"Row {index + first_row}: {explain(exc)}")
        except Exception:
            log.exception("could not save record %s from %s", index + first_row, source.key)
            counts["failed"] += 1
            if len(errors) < MAX_REPORTED_ERRORS:
                errors.append(f"Row {index + first_row}: could not be saved")
        if (index + 1) % BATCH == 0:
            db.commit()
            db.expunge_all()  # keep memory flat on large lists
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()
    return counts, errors


def process_upload(db: Session, payload: dict[str, Any], attempt: int, last: bool) -> None:
    item = db.get(UploadItem, payload["upload_id"])
    if item is None or item.status not in ("queued", "processing"):
        return
    item.status = "processing"
    db.commit()
    item_id = item.id
    try:
        _read_upload(db, item)
    except BidNumberNotFound as exc:
        _finish(db, item_id, "needs_bid_number", exc.message)
    except AppError as exc:
        _finish(db, item_id, "failed", exc.message)
    except Exception:
        if last:
            _finish(db, item_id, "failed", "Something went wrong while reading this file. Try again.")
        raise


def _finish(db: Session, item_id: int, status: str, error: str | None) -> None:
    db.rollback()
    item = db.get_one(UploadItem, item_id)
    item.status, item.error = status, error
    db.commit()


def _read_upload(db: Session, item: UploadItem) -> None:
    item_id, company_id = item.id, item.company_id
    file = db.get_one(StoredFile, item.file_id)
    actor = db.get_one(User, item.created_by)
    data = get_storage().read(file.storage_key)

    if item.kind == "bid_pdf":
        save_uploaded_pdf(db, item, file, actor, _bid_number(data, item.result.get("expected")))
        db.commit()
        return

    source = ManualListSource(
        data, is_xlsx=item.filename.lower().endswith(".xlsx"), max_rows=get_settings().max_import_rows
    )
    counts, errors = ingest(db, source, company_id, actor, first_row=2)
    item = db.get_one(UploadItem, item_id)
    if not counts:
        item.status, item.error = "failed", "The list has headings but no rows."
    elif counts["failed"] == counts.total():
        item.status, item.error = "failed", "None of the rows could be read."
    else:
        item.status, item.error = "done", None
    item.result = {**counts, "errors": errors}
    db.commit()


def _bid_number(data: bytes, expected: str | None) -> str:
    """The number in the PDF. `expected` is the bid it was sent for, if that is known."""
    try:
        number = next(iter(ManualPdfSource(data).fetch()))["bid_number"]
    except BidNumberNotFound:
        if expected is None:
            raise
        return expected
    if expected and number != expected:
        raise AppError(f"This PDF is for {number}, but it came as the PDF of {expected}, so it was not used.")
    return number


def save_uploaded_pdf(db: Session, item: UploadItem, file: StoredFile, actor: User, bid_number: str) -> None:
    """Attach the PDF to its bid, creating the bid if it is new, and read all of it. The caller commits."""
    try:
        record = BidRecord(bid_number=bid_number)
    except ValidationError as exc:
        raise AppError(explain(exc)) from None
    bid, outcome = apply_record(
        db, company_id=item.company_id, record=record, source=ManualPdfSource.key, actor=actor
    )
    attached = attach_document(db, bid, file)
    scanned = scan_file(db, bid, file, actor)
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    reading = _start_reading(db, bid, file, actor) if item.result.get("read") else {}
    item.bid_id = bid.id
    item.status, item.error = "done", None
    item.result = {
        "outcome": outcome,
        "file_attached": attached,
        "bid_number": bid.bid_number,
        "scan": scanned,
        **reading,
    }


def _start_reading(db: Session, bid: Bid, file: StoredFile, actor: User) -> dict[str, Any]:
    """The person asked for this when uploading. A PDF that was read before is not paid for again."""
    known = select(DocumentRead.id).where(
        DocumentRead.bid_id == bid.id, DocumentRead.file_id == file.id, DocumentRead.status != "failed"
    )
    if read_id := db.scalar(known.order_by(DocumentRead.id.desc()).limit(1)):
        return {"read_id": read_id}
    try:
        return {"read_id": queue_read(db, bid, file, actor).id}
    except Conflict as exc:  # the file is saved in any case, so say why it was not read
        return {"read_problem": exc.message}


def sync_source(db: Session, payload: dict[str, Any], attempt: int, last: bool) -> None:
    source = db.get(DataSource, payload["source_id"])
    if source is None:
        raise PermanentError("The data source no longer exists.")
    source_id, company_id = source.id, source.company_id
    run = SyncRun(company_id=company_id, source_id=source_id, status="running", attempt=attempt)
    db.add(run)
    db.commit()
    run_id = run.id
    try:
        adapter = SOURCE_KINDS[source.kind](source.config)
        counts, errors = ingest(db, adapter, company_id, actor=None)
    except Exception as exc:
        db.rollback()
        run = db.get_one(SyncRun, run_id)
        run.status, run.finished_at = "failed", utcnow()
        # Adapter messages may contain addresses or tokens, so only AppError text is shown.
        detail = exc.message if isinstance(exc, AppError) else f"The source failed ({type(exc).__name__})."
        final = last or isinstance(exc, PermanentError)
        run.error = detail if final else f"{detail} It will be tried again."
        db.commit()
        raise
    run = db.get_one(SyncRun, run_id)
    run.created_count, run.updated_count = counts["created"], counts["updated"]
    run.unchanged_count, run.failed_count = counts["unchanged"], counts["failed"]
    run.status = "partial" if counts["failed"] else "succeeded"
    run.error = "\n".join(errors) or None
    run.finished_at = utcnow()
    db.scalars(select(DataSource).where(DataSource.id == source_id)).one().last_success_at = run.finished_at
    db.commit()
