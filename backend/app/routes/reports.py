"""Counts of our own tenders over a period, and the same tenders as a CSV file."""

import csv
import io
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.bids import not_hidden
from app.config import get_settings
from app.db import get_db, utcnow
from app.llm import get_llm
from app.models import AuditEvent, Bid, BidResult, DocumentRead, Submission, User
from app.permissions import Permission
from app.pricing import MIN_SAMPLES
from app.reading import reads_today
from app.results import DISQUALIFIED_REASONS, FINISHED, LOSS_REASONS, bidders_of, gap_percent, lowest
from app.results import ours as our_place
from app.routes.bids import VIEWS
from app.routes.submissions import WAITING
from app.security import require
from app.sources.manual import IST
from app.timezone import only_date_known
from app.workflow import CAN_BE_MISSED, TAKEN_OVER, Status

router = APIRouter(prefix="/api", tags=["reports"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Db = Annotated[Session, Depends(get_db)]
Period = Literal["30", "90", "365", "all"]
MOVES = {
    "accepted": "bid.shortlist",
    "approved": "bid.approve_go",
}
TURNED_DOWN = ("bid.exclude", "bid.reject")
SENT = Bid.submission_recorded_at.is_not(None)


class PersonCount(BaseModel):
    name: str
    open: int  # to prepare and submit
    due_soon: int  # of those, closing in the next 7 days
    waiting: int  # submitted, no final result yet
    submitted: int
    won: int


class Reason(BaseModel):
    reason: str
    tenders: int


class Report(BaseModel):
    added: int
    accepted: int
    turned_down: int
    approved: int
    submitted: int
    won: int
    lost: int
    missed: int
    disqualified: int
    won_value: Decimal | None  # total order value of bids won; null if none is known
    won_value_unknown: int
    reasons: list[Reason]
    people: list[PersonCount]


def _since(period: str) -> datetime | None:
    return None if period == "all" else utcnow() - timedelta(days=int(period))


@router.get("/reports")
def report(user: Viewer, db: Db, period: Period = "90") -> Report:
    since = _since(period)
    ours = (Bid.company_id == user.company_id, not_hidden())
    added = select(func.count()).select_from(Bid).where(*ours)
    events = (
        select(AuditEvent.bid_id, AuditEvent.action, AuditEvent.reason)
        .join(Bid, Bid.id == AuditEvent.bid_id)
        .where(*ours, AuditEvent.is_commercial.is_(False))
        .where(AuditEvent.action.in_((*MOVES.values(), *TURNED_DOWN)))
        .order_by(AuditEvent.id)
    )
    if since:
        added = added.where(Bid.created_at >= since)
        events = events.where(AuditEvent.created_at >= since)
    # A bid is counted once for each step, however many times it took that step.
    steps: dict[str, set[int]] = {}
    why: dict[int, str] = {}
    for bid_id, action, reason in db.execute(events):
        steps.setdefault(action, set()).add(bid_id)
        if action in TURNED_DOWN and reason:
            why[bid_id] = " ".join(reason.split())
    for bid_id, action, reason in _taken_over(db, ours, since):
        steps.setdefault(action, set()).add(bid_id)
        if action in TURNED_DOWN and reason:
            why.setdefault(bid_id, " ".join(reason.split()))
    counts = {name: len(steps.get(action, ())) for name, action in MOVES.items()}

    # Submissions and results are counted from their records, so a corrected mistake is not counted.
    sent = select(Bid.id).outerjoin(Submission, Submission.bid_id == Bid.id).where(*ours, SENT)
    missed = (
        select(func.count(AuditEvent.bid_id.distinct()))
        .join(Bid, Bid.id == AuditEvent.bid_id)
        .where(*ours, Bid.status == Status.MISSED, AuditEvent.action == "bid.miss")
    )
    if since:
        sent = sent.where(func.coalesce(Submission.submitted_at, Bid.submission_recorded_at) >= since)
        missed = missed.where(AuditEvent.created_at >= since)
    submitted = set(db.scalars(sent))
    results = db.execute(_finished(ours, since)).all()
    won = {b.id: r.order_value for b, r in results if b.status == Status.WON}
    known = [v for v in won.values() if v is not None]

    reasons: dict[str, list[Any]] = {}
    for text in why.values():
        reasons.setdefault(text.casefold(), [text, 0])[1] += 1

    owners: dict[str, PersonCount] = {}
    rows = db.execute(
        select(Bid.id, Bid.status, Bid.closes_at, User.name)
        .join(User, User.id == Bid.owner_id)
        .where(*ours, VIEWS["mine"])
    )
    soon = utcnow() + timedelta(days=7)
    for bid_id, status, closes_at, name in rows:
        person = owners.setdefault(
            name, PersonCount(name=name, open=0, due_soon=0, waiting=0, submitted=0, won=0)
        )
        person.open += status in CAN_BE_MISSED
        person.due_soon += status in CAN_BE_MISSED and closes_at is not None and closes_at <= soon
        person.waiting += status in WAITING
        person.submitted += bid_id in submitted
        person.won += bid_id in won
    return Report(
        added=db.scalar(added) or 0,
        turned_down=len(set().union(*(steps.get(a, set()) for a in TURNED_DOWN))),
        **counts,
        submitted=len(submitted),
        won=len(won),
        lost=sum(b.status == Status.LOST for b, _ in results),
        disqualified=sum(b.status == Status.DISQUALIFIED for b, _ in results),
        missed=db.scalar(missed) or 0,
        won_value=sum(known, Decimal(0)) if known else None,
        won_value_unknown=len(won) - len(known),
        reasons=[Reason(reason=t, tenders=n) for t, n in sorted(reasons.values(), key=lambda r: -r[1])[:10]],
        people=sorted(owners.values(), key=lambda p: (-p.open, -p.waiting, p.name)),
    )


def _taken_over(
    db: Session, ours: tuple[Any, ...], since: datetime | None
) -> Iterator[tuple[int, str, str | None]]:
    """The steps people took in the app used before this one, on the day they took them."""
    query = (
        select(AuditEvent.bid_id, AuditEvent.reason, AuditEvent.details)
        .join(Bid, Bid.id == AuditEvent.bid_id)
        .where(*ours, AuditEvent.action == TAKEN_OVER)
    )
    for bid_id, reason, d in db.execute(query):
        if d["kept"]:
            continue
        steps = {"bid.exclude": d["at"] if d["to"] == Status.FILTERED_OUT else None}
        if d["to"] == Status.SUBMITTED:  # nothing was submitted there without a person's approval
            steps |= dict.fromkeys(MOVES.values(), d["approved_at"])
        for action, at in steps.items():
            if at and (since is None or datetime.fromisoformat(at) >= since):
                yield bid_id, action, reason


def _finished(ours: tuple[Any, ...], since: datetime | None) -> Select[tuple[Bid, BidResult]]:
    """Bids won, lost or disqualified, by the date of that result."""
    decided_on = func.coalesce(BidResult.result_on, BidResult.technical_on)
    query = (
        select(Bid, BidResult)
        .join(BidResult, BidResult.bid_id == Bid.id)
        .where(*ours, Bid.status.in_(FINISHED))
    )
    return query.where(decided_on >= since.astimezone(IST).date()) if since else query


class WinRate(BaseModel):
    name: str | None  # null = not known on the bid
    won: int
    finished: int  # won, lost and disqualified
    percent: int | None  # null = too few results to mean anything


class Analytics(BaseModel):
    funnel: list[tuple[str, int]]  # of the tenders added in the period, how many got this far
    needed: int  # results needed before a win rate is given
    overall: WinRate
    by_category: list[WinRate]
    by_buyer: list[WinRate]
    loss_reasons: list[Reason]
    disqualified_reasons: list[Reason]
    gap_percent: Decimal | None  # average distance to L1 where we were ranked but not L1
    gap_bids: int
    gap_unknown: int  # lost bids for which a price is missing


def _win_rate(name: str | None, statuses: list[str]) -> WinRate:
    won, total = statuses.count(Status.WON), len(statuses)
    enough = total >= MIN_SAMPLES
    return WinRate(name=name, won=won, finished=total, percent=round(won * 100 / total) if enough else None)


def _win_rates(results: list[Any], field: str) -> list[WinRate]:
    groups: dict[str, tuple[str | None, list[str]]] = {}
    for bid, _ in results:
        name = " ".join((getattr(bid, field) or "").split()) or None
        groups.setdefault((name or "").casefold(), (name, []))[1].append(bid.status)
    rates = [_win_rate(name, statuses) for name, statuses in groups.values()]
    return sorted(rates, key=lambda r: (-r.finished, -r.won, r.name or "~"))[:15]


def _count_reasons(keys: list[str | None], names: dict[str, str]) -> list[Reason]:
    return [Reason(reason=names[k], tenders=n) for k, n in Counter(k for k in keys if k).most_common()]


@router.get("/reports/results")
def analytics(user: Viewer, db: Db, period: Period = "365") -> Analytics:
    since = _since(period)
    ours = (Bid.company_id == user.company_id, not_hidden())
    results = [tuple(r) for r in db.execute(_finished(ours, since))]
    bidders = bidders_of(db, [b.id for b, _ in results])
    gaps, unknown = [], 0
    for bid, _ in results:
        us = our_place(bidders[bid.id])
        if bid.status == Status.DISQUALIFIED or (us and us.rank == 1):
            continue
        gap = gap_percent(bidders[bid.id])
        if gap is not None and us and us.rank:
            gaps.append(gap)
        elif bid.status == Status.LOST:
            unknown += 1

    found = select(Bid.id).where(*ours)
    if since:
        found = found.where(Bid.created_at >= since)

    def reached(*where: Any) -> int:
        return db.scalar(select(func.count()).select_from(Bid).where(Bid.id.in_(found), *where)) or 0

    def did(action: str) -> Any:
        here = exists().where(AuditEvent.bid_id == Bid.id, AuditEvent.action == action)
        return or_(here, and_(SENT, ~exists().where(Submission.bid_id == Bid.id)))  # approved elsewhere

    qualified = exists().where(BidResult.bid_id == Bid.id, BidResult.qualified)
    return Analytics(
        funnel=[
            ("Found", reached()),
            ("Accepted", reached(did(MOVES["accepted"]))),
            ("Approved", reached(did(MOVES["approved"]))),
            ("Submitted", reached(SENT)),
            ("Technically qualified", reached(qualified)),
            ("Won", reached(Bid.status == Status.WON)),
        ],
        needed=MIN_SAMPLES,
        overall=_win_rate(None, [b.status for b, _ in results]),
        by_category=_win_rates(results, "category"),
        by_buyer=_win_rates(results, "organisation"),
        loss_reasons=_count_reasons([r.loss_reason for _, r in results], LOSS_REASONS),
        disqualified_reasons=_count_reasons(
            [r.technical_reason for b, r in results if b.status == Status.DISQUALIFIED], DISQUALIFIED_REASONS
        ),
        gap_percent=(sum(gaps, Decimal(0)) / len(gaps)).quantize(Decimal("0.1")) if gaps else None,
        gap_bids=len(gaps),
        gap_unknown=unknown,
    )


def _cell(value: Any) -> str:
    """Text for a spreadsheet. A leading = + - @ would run as a formula, so it is made plain text."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(IST).strftime("%d-%m-%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d-%m-%Y")
    text = format(value.normalize(), "f") if isinstance(value, Decimal) else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/reports/tenders.csv")
def tenders_csv(
    user: Viewer, db: Db, period: Period = "90", view: Annotated[Literal["mine", "all"], Query()] = "mine"
) -> Response:
    query = (
        select(Bid)
        .options(joinedload(Bid.owner), joinedload(Bid.score))
        .where(Bid.company_id == user.company_id, not_hidden())
        .order_by(Bid.closes_at.asc().nulls_last(), Bid.id)
    )
    if view == "mine":
        query = query.where(VIEWS["mine"])
    if since := _since(period):
        query = query.where(Bid.created_at >= since)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "Bid number",
            "Items",
            "Organisation",
            "State",
            "Quantity",
            "Estimated value",
            "EMD",
            "Closing time (IST)",
        ]
        + ["Status", "Owner", "Score", "Submitted at (IST)", "GeM reference", "Our price", "Our rank"]
        + ["L1 price", "Result date", "Reason"]
    )
    bids = list(db.scalars(query))
    company = user.company_id
    sent = {s.bid_id: s for s in db.scalars(select(Submission).where(Submission.company_id == company))}
    results = {r.bid_id: r for r in db.scalars(select(BidResult).where(BidResult.company_id == company))}
    bidders = bidders_of(db, list(results))
    for b in bids:
        owner, score = b.owner.name if b.owner else None, b.score.total if b.score else None
        values = [b.bid_number, b.title, b.organisation, b.state, b.quantity, b.estimated_value, b.emd_amount]
        status = b.status.replace("_", " ").capitalize()
        ours, first = our_place(bidders.get(b.id, [])), lowest(bidders.get(b.id, []))
        s, r = sent.get(b.id), results.get(b.id)
        price = ours.total if ours and ours.total is not None else s.total if s else None
        reason = None
        if r and (key := r.loss_reason or r.technical_reason):
            reason = (LOSS_REASONS if r.loss_reason else DISQUALIFIED_REASONS)[key]
        outcome = [
            s.submitted_at if s else None,
            s.reference if s else None,
            price,
            f"L{ours.rank}" if ours and ours.rank else None,
            first.total if first else None,
            (r.result_on or r.technical_on) if r and b.status in FINISHED else None,
            reason,
        ]
        closes: datetime | date | None = b.closes_at
        if b.closes_at and only_date_known(b.closes_at):
            closes = b.closes_at.astimezone(IST).date()
        writer.writerow([_cell(v) for v in (*values, closes, status, owner, score, *outcome)])
    return Response(
        out.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="tenders.csv"'},
    )


class ReaderStatus(BaseModel):
    ready: bool
    is_mock: bool
    model: str
    today: int
    limit: int
    month_reads: int
    month_cost_usd: Decimal  # estimated from the tokens used


@router.get("/reader")
def reader_status(admin: Admin, db: Db) -> ReaderStatus:
    settings = get_settings()
    month = utcnow().astimezone(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    reads, cost = db.execute(
        select(func.count(), func.coalesce(func.sum(DocumentRead.cost_usd), 0)).where(
            DocumentRead.company_id == admin.company_id, DocumentRead.created_at >= month
        )
    ).one()
    return ReaderStatus(
        ready=get_llm() is not None,
        is_mock=settings.llm_provider == "mock",
        model=settings.llm_model,
        today=reads_today(db, admin.company_id),
        limit=settings.ai_reads_per_day,
        month_reads=reads,
        month_cost_usd=cost,
    )
