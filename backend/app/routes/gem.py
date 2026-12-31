"""Getting bids from GeM: the button "Fetch bids" with its settings, the PDFs of the bids, and this computer's
Downloads folder. Nothing here waits for Apify. The worker does the work."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import apify, bid_pdfs, downloads
from app.config import get_settings
from app.db import get_db
from app.models import SyncRun, User
from app.permissions import Permission
from app.security import require

router = APIRouter(prefix="/api", tags=["gem"])
Db = Annotated[Session, Depends(get_db)]
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]


class Counts(BaseModel):
    created: int
    updated: int
    unchanged: int
    left_out: int
    failed: int


class FetchOut(BaseModel):
    """One press of "Fetch bids": the one that is running, or the last one."""

    state: apify.State
    keyword: str | None  # the one being fetched, or where it stopped
    position: int  # of that keyword
    of: int
    counts: Counts
    message: str  # why it stopped, or that Apify does not answer right now
    notes: list[str]
    at: datetime


class FetchStatus(BaseModel):
    ready: bool  # the Apify token is there and an admin has not turned this off
    problem: str | None
    keywords: int  # active ones
    left_today: Decimal  # US dollars that may still be spent
    daily: bool  # done by itself every morning
    daily_problem: str
    fetch: FetchOut | None


def _status(db: Session, user: User) -> FetchStatus:
    source = apify.find_source(db, user.company_id)
    config = apify.read_config(source)
    problem = apify.not_ready(source)
    last = config.fetch
    return FetchStatus(
        ready=problem is None,
        problem=problem,
        keywords=len(apify.active_words(db, user.company_id)),
        left_today=max(Decimal(0), apify.room(db, user.company_id, config)[0]),
        daily=config.daily,
        daily_problem=config.daily_problem if config.daily else "",
        fetch=last
        and FetchOut(
            state=last.state,
            keyword=last.words[0] if last.words else None,
            position=min(last.of, last.of - len(last.words) + 1),
            of=last.of,
            counts=Counts(**last.counts.model_dump()),
            message=last.message or (apify.NO_ANSWER if last.state == "running" and last.misses > 3 else ""),
            notes=last.notes,
            at=last.at,
        ),
    )


@router.get("/gem/fetch")
def fetch_status(user: Viewer, db: Db) -> FetchStatus:
    return _status(db, user)


@router.post("/gem/fetch", status_code=202)
def start_fetch(user: Worker, db: Db) -> FetchStatus:
    apify.start(db, user)
    db.commit()
    return _status(db, user)


@router.post("/gem/fetch/stop", status_code=202)
def stop_fetch(user: Worker, db: Db) -> FetchStatus:
    apify.stop(db, user)
    db.commit()
    return _status(db, user)


class DailyIn(BaseModel):
    on: bool


@router.put("/gem/daily")
def change_daily(body: DailyIn, admin: Admin, db: Db) -> FetchStatus:
    apify.set_daily(db, admin, body.on)
    db.commit()
    return _status(db, admin)


class ApifyRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    error: str | None
    cost_usd: Decimal | None  # None until it is known
    max_charge_usd: Decimal | None
    started_at: datetime


class ApifyIn(BaseModel):
    enabled: bool
    daily_limit_usd: Decimal = Field(ge=0, le=100, decimal_places=2)
    monthly_limit_usd: Decimal = Field(ge=0, le=1000, decimal_places=2)


class ApifyOut(ApifyIn):
    connected: bool  # whether there is a token. The token itself is never sent.
    spent_today: Decimal
    spent_month: Decimal
    runs: list[ApifyRun]


def _settings(db: Session, admin: User) -> ApifyOut:
    source = apify.find_source(db, admin.company_id)
    config = apify.read_config(source)
    today, month = apify.spent(db, admin.company_id)
    runs = select(SyncRun).where(SyncRun.source_id == source.id) if source else None
    return ApifyOut(
        connected=apify.connected(),
        enabled=source is None or source.enabled,
        daily_limit_usd=config.daily_limit_usd,
        monthly_limit_usd=config.monthly_limit_usd,
        spent_today=today,
        spent_month=month,
        runs=[]
        if runs is None
        else [ApifyRun.model_validate(r) for r in db.scalars(runs.order_by(SyncRun.id.desc()).limit(10))],
    )


@router.get("/gem/settings")
def read_settings(admin: Admin, db: Db) -> ApifyOut:
    return _settings(db, admin)


@router.put("/gem/settings")
def change_settings(body: ApifyIn, admin: Admin, db: Db) -> ApifyOut:
    apify.change(db, admin, body.enabled, body.daily_limit_usd, body.monthly_limit_usd)
    db.commit()
    return _settings(db, admin)


class DownloadsOut(BaseModel):
    connected: bool  # whether this computer's folder is connected to the app at all
    enabled: bool
    by: str | None  # the files come in under this person's name
    taken: int  # since it was turned on
    last_at: datetime | None
    problem: str | None


class DownloadsIn(BaseModel):
    enabled: bool


def _downloads(db: Session, company_id: int) -> DownloadsOut:
    source = downloads.find_source(db, company_id)
    config = source.config if source else {}
    person = db.get(User, config["user_id"]) if "user_id" in config else None
    return DownloadsOut(
        connected=get_settings().downloads_path is not None,
        enabled=source is not None and source.enabled,
        by=person.name if person else None,
        taken=config.get("taken", 0),
        last_at=source.last_success_at if source else None,
        problem=config.get("problem"),
    )


@router.get("/gem-downloads")
def downloads_status(user: Worker, db: Db) -> DownloadsOut:
    return _downloads(db, user.company_id)


@router.put("/gem-downloads")
def switch_downloads(body: DownloadsIn, user: Worker, db: Db) -> DownloadsOut:
    downloads.switch(db, user, body.enabled)
    db.commit()
    return _downloads(db, user.company_id)


class PdfOut(BaseModel):
    bid_id: int
    bid_number: str
    url: str  # on GeM. The person's own browser opens it; the app never does


class PdfsOut(BaseModel):
    read: int  # open bids whose PDF was read
    waiting: list[PdfOut]  # open bids without their PDF, the most useful first
    folder: bool  # whether PDFs come in from the Downloads folder
    taken: int  # every PDF that came in from the folder
    fetching: bool  # "Fetch bids" is running, so more bids may come


class ArrivedOut(BaseModel):
    taken: int  # every PDF that came in from the folder, also before it is read
    bids: list[int]  # those of the asked ones that have their PDF now
    problem: str | None


@router.get("/gem/pdfs")
def bid_pdfs_status(user: Worker, db: Db) -> PdfsOut:
    source = downloads.find_source(db, user.company_id)
    # Looked at before the list, so that a fetch that ends in between leaves no bid out.
    fetch = apify.read_config(apify.find_source(db, user.company_id)).fetch
    return PdfsOut(
        read=bid_pdfs.count_read(db, user.company_id),
        waiting=[PdfOut(**row) for row in bid_pdfs.waiting(db, user.company_id)],
        folder=source is not None and source.enabled,
        taken=source.config.get("taken", 0) if source else 0,
        fetching=fetch is not None and fetch.state == "running",
    )


@router.get("/gem/pdfs/arrived")
def bid_pdfs_arrived(
    user: Worker, db: Db, bid: Annotated[list[int] | None, Query(max_length=50)] = None
) -> ArrivedOut:
    """Asked every few seconds while the PDFs come in, so it looks at no more than it must."""
    source = downloads.find_source(db, user.company_id)
    config = source.config if source else {}
    return ArrivedOut(
        taken=config.get("taken", 0),
        bids=bid_pdfs.arrived(db, user.company_id, bid or []),
        problem=config.get("problem"),
    )
