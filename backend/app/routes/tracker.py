"""The page "Tender Tracker". Nothing here waits for Apify: the worker does the checks."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app import tracker
from app.bids import not_hidden
from app.db import get_db, utcnow
from app.errors import NotFound
from app.models import Bid, Submission, TenderStage, TrackerCheck, TrackerRun, User
from app.permissions import Permission
from app.security import require
from app.tracker import Category

router = APIRouter(prefix="/api/tender-tracker", tags=["tracker"])
Db = Annotated[Session, Depends(get_db)]
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
MOST_PROBLEMS = 20


class Problem(BaseModel):
    bid_id: int
    bid_number: str
    error: str


class RunOut(BaseModel):
    id: int
    daily: bool
    started_by: str | None
    status: str
    message: str
    started_at: datetime
    finished_at: datetime | None
    total: int
    checked: int
    changed: int
    unchanged: int
    failed: int
    skipped: int
    cost_usd: Decimal  # with the most that open questions may cost
    problems: list[Problem]


def _runs(db: Session, rows: list[TrackerRun]) -> list[RunOut]:
    ids = [r.id for r in rows]
    tally: dict[int, dict[str, int]] = {i: {} for i in ids}
    cost: dict[int, Decimal] = dict.fromkeys(ids, Decimal(0))
    grouped = (
        select(
            TrackerCheck.run_id,
            TrackerCheck.status,
            func.count(),
            func.sum(TrackerCheck.cost_usd + TrackerCheck.reserved_usd),
        )
        .where(TrackerCheck.run_id.in_(ids))
        .group_by(TrackerCheck.run_id, TrackerCheck.status)
    )
    for run_id, status, n, usd in db.execute(grouped):
        tally[run_id][status] = n
        cost[run_id] += usd
    problems: dict[int, list[Problem]] = {i: [] for i in ids}
    failed = (
        select(TrackerCheck.run_id, Bid.id, Bid.bid_number, TrackerCheck.error)
        .join(Bid, Bid.id == TrackerCheck.bid_id)
        .where(TrackerCheck.run_id.in_(ids), TrackerCheck.status == "failed")
        .order_by(TrackerCheck.run_id, Bid.id)
    )
    for run_id, bid_id, number, error in db.execute(failed):
        if len(problems[run_id]) < MOST_PROBLEMS:
            problems[run_id].append(Problem(bid_id=bid_id, bid_number=number, error=error or ""))
    out = []
    for run in rows:
        n = tally[run.id]
        done = {k: n.get(k, 0) for k in ("changed", "unchanged", "failed", "skipped")}
        out.append(
            RunOut(
                **{
                    k: getattr(run, k)
                    for k in ("id", "daily", "status", "message", "started_at", "finished_at")
                },
                started_by=run.starter.name if run.starter else None,
                total=sum(n.values()),
                checked=done["changed"] + done["unchanged"],
                cost_usd=cost[run.id],
                problems=problems[run.id],
                **done,
            )
        )
    return out


class SettingsIn(BaseModel):
    daily: bool
    daily_limit_usd: Decimal = Field(ge=0, le=100, decimal_places=2)
    monthly_limit_usd: Decimal = Field(ge=0, le=1000, decimal_places=2)


class SettingsOut(SettingsIn):
    spent_today: Decimal
    spent_month: Decimal


class TrackerOut(BaseModel):
    counts: dict[Category, int]
    participated: int
    to_check: int  # how many bids an update would ask about
    last: RunOut | None  # the last update that ended
    running: RunOut | None
    stalled: bool  # an update is running, but the worker has not touched it for a while
    settings: SettingsOut


def _out(db: Session, user: User) -> TrackerOut:
    company = user.company_id
    counts = tracker.counts(db, company)
    now_running = tracker.running(db, company)
    last = db.scalar(
        select(TrackerRun)
        .where(TrackerRun.company_id == company, TrackerRun.status != "running")
        .order_by(TrackerRun.id.desc())
        .limit(1)
    )
    shown = {r.id: r for r in _runs(db, [r for r in (now_running, last) if r])}
    settings, (today, month) = tracker.settings_of(db, company), tracker.spent(db, company)
    return TrackerOut(
        counts=counts,
        participated=sum(counts[c] for c in tracker.PARTICIPATED),
        to_check=tracker.waiting_for_check(db, company),
        last=shown[last.id] if last else None,
        running=shown[now_running.id] if now_running else None,
        stalled=now_running is not None and utcnow() - now_running.progress_at > tracker.STALLED,
        settings=SettingsOut(
            daily=settings.daily,
            daily_limit_usd=settings.daily_limit_usd,
            monthly_limit_usd=settings.monthly_limit_usd,
            spent_today=today,
            spent_month=month,
        ),
    )


@router.get("")
def summary(user: Viewer, db: Db) -> TrackerOut:
    return _out(db, user)


@router.post("/update", status_code=202)
def update_status(user: Worker, db: Db) -> TrackerOut:
    tracker.start(db, user)
    db.commit()
    return _out(db, user)


@router.put("/settings")
def change_settings(body: SettingsIn, admin: Admin, db: Db) -> TrackerOut:
    tracker.change_settings(db, admin, body.daily, body.daily_limit_usd, body.monthly_limit_usd)
    db.commit()
    return _out(db, admin)


class TrackedBid(BaseModel):
    id: int
    bid_number: str
    title: str | None
    buyer: str | None
    is_mock: bool
    status: str  # in this app, next to GeM's stage
    category: Category
    closes_at: datetime | None
    submitted_at: datetime | None
    auction_number: str | None
    gem_text: str | None
    stage_since: datetime | None  # when the app first saw this stage
    checked_at: datetime | None
    error: str | None  # why the latest check failed


class TrackedPage(BaseModel):
    items: list[TrackedBid]
    total: int


@router.get("/bids")
def tracked_bids(
    user: Viewer,
    db: Db,
    category: Category | None = None,
    participated: bool = False,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> TrackedPage:
    group = tracker.category()
    where = [Bid.company_id == user.company_id, not_hidden(), group.is_not(None)]
    if category:
        where.append(group == category.value)
    if participated:
        where.append(group.in_([c.value for c in tracker.PARTICIPATED]))
    joined = select(func.count()).select_from(Bid).outerjoin(TenderStage, TenderStage.bid_id == Bid.id)
    total = db.scalar(joined.where(*where)) or 0
    rows = db.execute(
        select(Bid, TenderStage, group, func.coalesce(Submission.submitted_at, Bid.submission_recorded_at))
        .outerjoin(TenderStage, TenderStage.bid_id == Bid.id)
        .outerjoin(Submission, Submission.bid_id == Bid.id)
        .where(*where)
        .order_by(Bid.closes_at.desc().nulls_last(), Bid.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    # Only the latest check that ended counts: a later success takes the problem away.
    latest = (
        select(TrackerCheck.bid_id, TrackerCheck.status, TrackerCheck.error)
        .where(
            TrackerCheck.bid_id.in_([bid.id for bid, *_ in rows]),
            TrackerCheck.status.in_(("changed", "unchanged", "failed")),
        )
        .ext(distinct_on(TrackerCheck.bid_id))
        .order_by(TrackerCheck.bid_id, TrackerCheck.run_id.desc())
    )
    errors = {bid_id: error for bid_id, status, error in db.execute(latest) if status == "failed"}
    return TrackedPage(
        total=total,
        items=[
            TrackedBid(
                id=bid.id,
                bid_number=bid.bid_number,
                title=bid.title,
                buyer=bid.organisation or bid.ministry,
                is_mock=bid.is_mock,
                status=bid.status,
                category=name,
                closes_at=bid.closes_at,
                submitted_at=submitted,
                auction_number=stage.auction_number if stage else None,
                gem_text=stage.gem_text if stage else None,
                stage_since=stage.changed_at if stage else None,
                checked_at=stage.checked_at if stage else None,
                error=errors.get(bid.id),
            )
            for bid, stage, name, submitted in rows
        ],
    )


class StageChange(BaseModel):
    old: str | None  # null = the first check
    new: str
    at: datetime
    daily: bool


@router.get("/bids/{bid_id}/history")
def stage_history(bid_id: int, user: Viewer, db: Db) -> list[StageChange]:
    """Every change of stage, newest first. The day is when the app saw it, not when GeM did it."""
    if db.scalar(select(Bid.id).where(Bid.id == bid_id, Bid.company_id == user.company_id)) is None:
        raise NotFound("Bid not found.")
    rows = db.execute(
        select(TrackerCheck, TrackerRun.daily)
        .join(TrackerRun, TrackerRun.id == TrackerCheck.run_id)
        .where(TrackerCheck.bid_id == bid_id, TrackerCheck.status == "changed")
        .order_by(TrackerCheck.finished_at.desc())
        .limit(100)
    )
    return [StageChange(old=c.old_stage, new=c.new_stage, at=c.finished_at, daily=d) for c, d in rows]


class RunPage(BaseModel):
    items: list[RunOut]
    total: int


@router.get("/runs")
def update_log(
    user: Viewer,
    db: Db,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunPage:
    mine = TrackerRun.company_id == user.company_id
    query = select(TrackerRun).where(mine).order_by(TrackerRun.id.desc())
    rows = db.scalars(query.limit(page_size).offset((page - 1) * page_size)).all()
    total = db.scalar(select(func.count()).select_from(TrackerRun).where(mine)) or 0
    return RunPage(items=_runs(db, list(rows)), total=total)
