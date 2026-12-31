"""AI reads bid documents in the background: those a person asked for and, with AI mode on, by itself.

The table document_reads is the queue. A document that cannot be read now is not refused. It waits, the pages
say why, and it goes on without anyone. AI mode only reads: it never accepts, prices or submits a bid.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Select, and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import jobs
from app.bid_files import GONE, read_in_full
from app.bids import lock_bid, not_hidden
from app.db import SessionLocal, utcnow
from app.errors import AppError, Conflict
from app.llm import AiBusy, AiError, get_llm
from app.models import (
    Bid,
    BidDocument,
    Company,
    DocumentRead,
    StoredFile,
    UploadItem,
    User,
    WorkerBeat,
)
from app.reading import SYSTEM, Pages, Reading, apply_reading, links_of, question
from app.storage import get_storage
from app.timezone import IST
from app.workflow import Status as S

log = logging.getLogger("ai_reader")
LOOK_SECONDS = 4
TRIES = 6
OFF_AFTER = timedelta(minutes=5)  # the worker gives a sign of life about twice a minute
AT_WORK = (S.SHORTLISTED, S.GO_PENDING, S.PREPARING, S.RATE_PENDING)
WAITS = DocumentRead.status == "queued"


# --- how much was read, and why nothing is read now --------------------------------------------------


@dataclass(frozen=True)
class Wait:
    """Why no document is read at the moment, and how it goes on without anyone."""

    cause: str  # computer | key | month | day | claude
    why: str
    then: str


def _today() -> datetime:
    return utcnow().astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def reads_today(db: Session, company_id: int) -> int:
    """What went to the AI today, or is about to."""
    counts = or_(DocumentRead.started_at >= _today(), DocumentRead.status == "running")
    return db.scalar(select(func.count()).where(DocumentRead.company_id == company_id, counts)) or 0


def this_month(db: Session, company_id: int) -> tuple[int, Decimal]:
    """How many readings, and about how many US dollars."""
    query = select(func.count(), func.coalesce(func.sum(DocumentRead.cost_usd), 0)).where(
        DocumentRead.company_id == company_id, DocumentRead.started_at >= _today().replace(day=1)
    )
    count, cost = db.execute(query).one()
    return count, Decimal(cost)


def _clock(moment: datetime) -> str:
    local = moment.astimezone(IST)
    return f"{local:%H:%M} IST" if local.date() == _today().date() else f"{local:%d %b %Y, %H:%M} IST"


def _hold(db: Session, company: Company) -> Wait | None:
    """What the worker goes by before each document."""
    if this_month(db, company.id)[1] >= company.ai_usd_per_month:
        first = (_today().replace(day=1) + timedelta(days=32)).replace(day=1)
        return Wait(
            "month",
            f"The limit of ${company.ai_usd_per_month:,.2f} for AI this month is used up.",
            f"It starts again by itself on {first.day} {first:%B}, or when an admin raises the limit.",
        )
    if reads_today(db, company.id) >= company.ai_reads_per_day:
        return Wait(
            "day",
            f"Today's limit of {company.ai_reads_per_day} AI readings is used up.",
            "It starts again by itself at midnight, or when an admin raises the limit.",
        )
    if company.ai_paused_until and company.ai_paused_until > utcnow():
        again = f"It is tried again by itself at {_clock(company.ai_paused_until)}."
        return Wait("claude", company.ai_pause_reason or "Claude is not available right now.", again)
    return None


def _beat(db: Session) -> WorkerBeat | None:
    return db.get(WorkerBeat, 1)


def beat(db: Session) -> None:
    """The worker's sign of life. A second worker without a key does not speak over one that can read."""
    now, llm = utcnow(), get_llm()
    values = {"seen_at": now, "reader": llm.model if llm else None}
    may = None if llm else or_(WorkerBeat.reader.is_(None), WorkerBeat.seen_at < now - OFF_AFTER)
    new = insert(WorkerBeat).values(id=1, **values)
    db.execute(new.on_conflict_do_update(index_elements=["id"], set_=values, where=may))
    db.commit()


def model_in_use(db: Session) -> str | None:
    """The model that reads, or None without a key. Only the worker needs the key, so it is the one to say."""
    if (last := _beat(db)) is not None:
        return last.reader
    llm = get_llm()
    return llm.model if llm else None


def why_waiting(db: Session, company_id: int) -> Wait | None:
    """For the pages: why documents wait at the moment, if they do."""
    last = _beat(db)
    if last is not None and last.seen_at < utcnow() - OFF_AFTER:
        return Wait(
            "computer",
            f"The computer that reads the documents is off or asleep since {_clock(last.seen_at)}.",
            "It goes on by itself as soon as that computer is on again.",
        )
    if model_in_use(db) is None:
        return Wait(
            "key",
            "The AI reader has no key.",
            "It starts by itself once ANTHROPIC_API_KEY is in the .env file and the app is started again.",
        )
    return _hold(db, db.get_one(Company, company_id))


def count_waiting(db: Session, company_id: int, wait: Wait | None) -> int:
    """How many documents wait for that reason."""
    if wait is None:
        return 0
    reads = select(func.count()).where(DocumentRead.company_id == company_id, WAITS)
    waiting = db.scalar(reads) or 0
    if wait.cause == "computer":  # then nothing at all is read
        uploads = select(func.count()).where(
            UploadItem.company_id == company_id, UploadItem.status.in_(("queued", "processing"))
        )
        waiting += db.scalar(uploads) or 0
    return waiting


# --- the queue ---------------------------------------------------------------------------------------


def queue_read(db: Session, bid: Bid, file: StoredFile, user: User) -> DocumentRead:
    """A person asks for a reading. The caller commits."""
    if model_in_use(db) is None:
        raise Conflict("The AI reader is not set up. Add ANTHROPIC_API_KEY to the .env file and restart.")
    values = {"company_id": bid.company_id, "bid_id": bid.id, "file_id": file.id, "created_by": user.id}
    read = db.scalar(insert(DocumentRead).values(**values).on_conflict_do_nothing().returning(DocumentRead))
    if read is None:
        raise Conflict("This document is already waiting for AI, or being read.")
    return read


def _wanted() -> Select[tuple[int, int, int]]:
    """(company, bid, file) of what AI mode reads: every PDF of a bid that somebody works on, and of a new bid
    only what the app could not read well itself. All other PDFs are read by the app, at no cost."""
    return (
        select(BidDocument.company_id, BidDocument.bid_id, BidDocument.file_id)
        .join(Bid, Bid.id == BidDocument.bid_id)
        .join(StoredFile, StoredFile.id == BidDocument.file_id)
        .where(
            StoredFile.removed_at.is_(None),
            or_(Bid.closes_at.is_(None), Bid.closes_at > utcnow()),
            or_(
                and_(Bid.status.in_(AT_WORK), Bid.documents_ready_at.is_(None)),
                and_(Bid.status == S.NEW, ~read_in_full().exists()),
            ),
            not_hidden(),
        )
    )


def _not_read_yet() -> Select[tuple[int, int, int]]:
    """Once is enough. What AI could not read is not paid for again unless a person asks."""
    known = select(DocumentRead.id).where(
        DocumentRead.bid_id == BidDocument.bid_id, DocumentRead.file_id == BidDocument.file_id
    )
    return _wanted().where(~known.exists())


def would_read(db: Session, company_id: int) -> int:
    """How many documents AI mode would read at once if it was turned on now."""
    found = _not_read_yet().where(BidDocument.company_id == company_id).subquery()
    return db.scalar(select(func.count()).select_from(found)) or 0


def plan(db: Session) -> None:
    """Put in the queue what AI mode should read, and take out what it no longer should. The worker does this
    twice a minute, and a page right after a change, so that it can show it at once. The caller commits."""
    db.flush()
    on = select(Company.id).where(Company.ai_mode)
    columns = ["company_id", "bid_id", "file_id"]
    new = _not_read_yet().where(BidDocument.company_id.in_(on))
    db.execute(insert(DocumentRead).from_select(columns, new).on_conflict_do_nothing())
    still = _wanted().where(
        BidDocument.company_id.in_(on),
        BidDocument.bid_id == DocumentRead.bid_id,
        BidDocument.file_id == DocumentRead.file_id,
    )
    db.execute(
        delete(DocumentRead)
        .where(DocumentRead.created_by.is_(None), WAITS, ~still.exists())
        .execution_options(synchronize_session=False)
    )


def change(db: Session, admin: User, on: bool, per_day: int, per_month: Decimal) -> dict[str, object]:
    """The admin's switch and limits. Returns what is different now. The caller commits."""
    company = db.get_one(Company, admin.company_id, with_for_update={"key_share": True})
    new = {"ai_mode": on, "ai_reads_per_day": per_day, "ai_usd_per_month": per_month}
    changed = {k: v for k, v in new.items() if getattr(company, k) != v}
    if changed.get("ai_mode") and model_in_use(db) is None:
        raise Conflict("AI mode needs a key first. Put ANTHROPIC_API_KEY in the .env file and restart.")
    for name, value in changed.items():
        setattr(company, name, value)
    plan(db)
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in changed.items()}


def try_now(db: Session, company_id: int) -> None:
    """Do not wait for the next try. The caller commits."""
    db.get_one(Company, company_id, with_for_update={"key_share": True}).ai_paused_until = None
    waiting = update(DocumentRead).where(DocumentRead.company_id == company_id, WAITS)
    db.execute(waiting.values(next_at=None, error=None).execution_options(synchronize_session=False))


# --- the work ------------------------------------------------------------------------------------------


def run(stop: threading.Event) -> None:
    """In a thread of its own, until the worker stops: a reading can take minutes."""
    while not stop.is_set():
        try:
            worked = read_next()
        except Exception:
            log.exception("could not read a document with AI")
            worked = False
        if not worked:
            stop.wait(LOOK_SECONDS)


def _take(db: Session) -> tuple[int, int] | None:
    """The next document and the number of this try. A person's wish comes first, then the closest deadline.
    A reading whose worker died is taken over when its time runs out."""
    now = utcnow()
    due = and_(
        DocumentRead.status.in_(("queued", "running")),
        or_(DocumentRead.next_at.is_(None), DocumentRead.next_at < now),
    )
    for company_id in db.scalars(select(DocumentRead.company_id).where(due).distinct()).all():
        # The lock makes two workers count one after the other, so the daily limit is exact.
        company = db.get_one(Company, company_id, with_for_update={"key_share": True}, populate_existing=True)
        if _hold(db, company):
            continue
        read = db.scalar(
            select(DocumentRead)
            .join(Bid, Bid.id == DocumentRead.bid_id)
            .where(DocumentRead.company_id == company_id, due)
            .order_by(
                DocumentRead.attempts, DocumentRead.created_by.is_(None), Bid.closes_at, DocumentRead.id
            )
            .limit(1)
            .with_for_update(skip_locked=True, of=DocumentRead)
        )
        if read is None:
            continue
        read.status, read.error = "running", None
        read.attempts += 1
        read.next_at = now + jobs.LEASE
        db.commit()
        return read.id, read.attempts
    db.rollback()
    return None


def read_next(factory: Callable[[], Session] = SessionLocal) -> bool:
    """Read one document, if one may be read now. Returns whether there was one."""
    if get_llm() is None:
        return False
    with factory() as db:
        taken = _take(db)
    if taken is None:
        return False
    read_id, attempt = taken
    lease = update(DocumentRead).where(DocumentRead.id == read_id, DocumentRead.status == "running")
    with jobs.keep_lease(lambda until: lease.values(next_at=until)), factory() as db:
        try:
            if attempt > TRIES:
                raise AiError("The reader stopped several times at this document.")
            _read(db, db.get_one(DocumentRead, read_id))
        except AiBusy as exc:
            _later(db, read_id, exc)
        except AppError as exc:
            _failed(db, read_id, exc.message)
        except Exception:
            # What AI answered is saved at once, so another try is not paid for twice.
            log.exception("could not read document %s", read_id)
            _later(db, read_id, AiBusy("Something went wrong while reading this document."))
    return True


def _failed(db: Session, read_id: int, why: str) -> None:
    db.rollback()
    read = db.get_one(DocumentRead, read_id, populate_existing=True)
    read.status, read.error, read.finished_at, read.next_at = "failed", why, utcnow(), None
    db.commit()


def _later(db: Session, read_id: int, busy: AiBusy) -> None:
    """Nothing was read, so it stays in the queue. When it is not about this document, all of them wait."""
    db.rollback()
    read = db.get_one(DocumentRead, read_id, populate_existing=True)
    if busy.minutes is None and read.attempts >= TRIES:
        return _failed(db, read_id, busy.message)
    read.status = "queued"
    if not read.result:
        read.started_at = None  # it does not count: there was no answer
    if busy.minutes is None:
        read.next_at = utcnow() + timedelta(minutes=5 * 2 ** (read.attempts - 1))
        read.error = f"{busy.message} It is tried again by itself at {_clock(read.next_at)}."
    else:
        company = db.get_one(Company, read.company_id, with_for_update={"key_share": True})
        company.ai_paused_until = utcnow() + timedelta(minutes=busy.minutes)
        company.ai_pause_reason = busy.message
        read.next_at, read.attempts = None, read.attempts - 1
    db.commit()


def _read(db: Session, read: DocumentRead) -> None:
    bid, file = db.get_one(Bid, read.bid_id), db.get_one(StoredFile, read.file_id)
    if file.removed_at:
        raise AiError(GONE)
    data = get_storage().read(file.storage_key)
    pages = Pages(data)
    if (number := pages.bid_number()) and number != bid.bid_number:
        raise AiError(f"This PDF is for {number}, not {bid.bid_number}.")
    actor = db.get_one(User, read.created_by) if read.created_by else None

    if not read.result:
        read.started_at = utcnow()
        db.commit()  # also so that no connection waits while Claude reads
        llm = get_llm()
        if llm is None:
            raise AiBusy("The AI reader has no key.", minutes=60)
        answer = llm.read_pdf(data, SYSTEM, question(), Reading)
        # Saved at once, so the cost is recorded even if something below fails.
        read.model, read.pages, read.cost_usd = answer.model, len(pages), answer.cost_usd
        read.input_tokens, read.output_tokens = answer.input_tokens, answer.output_tokens
        read.result = answer.data.model_dump()
        db.commit()

    lock_bid(db, bid.company_id, bid.id)
    apply_reading(
        db,
        bid,
        file_id=read.file_id,
        actor=actor,
        by=read.model or "AI",
        found=Reading.model_validate(read.result),
        pages=pages,
        links=links_of(data),
    )
    read.status, read.finished_at, read.next_at = "succeeded", utcnow(), None
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()
