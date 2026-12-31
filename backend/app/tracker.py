"""The tender tracker: at which stage GeM is with every bid we took part in.

An update asks for one bid at a time, through Apify. It runs every morning, and when someone presses
"Update Status". The button only makes a list (`tracker_checks`); the worker goes through it in small steps,
so no page ever waits for Apify. Everything is saved before Apify is asked, so a restart loses nothing, and
a result that is taken in twice changes nothing.

GeM's stage is kept apart from the bid's own status. "Awarded" does not say to whom, so a person still
records whether we won.
"""

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from apify_client.errors import ApifyApiError
from impit import ConnectError
from sqlalchemy import ColumnElement, and_, case, func, or_, select, update
from sqlalchemy.orm import Session

from app import audit
from app.alerts import Kind, notify, people_with
from app.apify import connected
from app.bids import not_hidden
from app.db import utcnow
from app.errors import Conflict
from app.models import Bid, Company, TenderStage, TrackerCheck, TrackerRun, TrackerSettings, User
from app.permissions import Permission
from app.sources.gem_stage import (
    Answer,
    Stage,
    StageGateway,
    StageSource,
    UnknownStage,
    question,
    read_answer,
)
from app.timezone import IST
from app.workflow import CAN_BE_MISSED

log = logging.getLogger("tracker")
DAILY_HOUR = 9  # in India, after the daily fetch of new bids
AT_ONCE = 3  # questions open at Apify at the same time, for all companies together
MOST_ATTEMPTS = 3
LEASE = timedelta(minutes=5)  # how long one worker has a row for itself
LOOK_AGAIN = timedelta(seconds=4)
RUN_TIMEOUT = timedelta(minutes=5)
GIVE_UP = timedelta(minutes=30)  # when Apify does not say how a question went
SAME_BID_AFTER = timedelta(minutes=15)  # a second press soon after costs nothing
STALLED = timedelta(minutes=10)
# One bid without its document costs $0.005 + $0.001 (prices of 31 Dec 2026). The maximum leaves some room.
USUAL_COST, MOST_COST = Decimal("0.006"), Decimal("0.02")
OPEN_CHECK = ("waiting", "starting", "asked")
NO_TOKEN = "The Apify token is missing. Put it after APIFY_TOKEN= in the .env file, then restart the app."  # noqa: S105
NOTHING = "No submitted bid needs a check. Checks go from the closing time until the order is awarded."


class Category(StrEnum):
    PREPARING = "preparing"
    SUBMITTED = "submitted"
    AWAITING = "awaiting"
    TECHNICAL = "technical"
    FINANCIAL = "financial"
    AWARDED = "awarded"
    CANCELLED = "cancelled"


PARTICIPATED = (
    Category.SUBMITTED, Category.AWAITING, Category.TECHNICAL, Category.FINANCIAL, Category.AWARDED,
)  # fmt: skip


def make_gateway() -> StageSource:
    return StageGateway()


# --- where every bid stands ---------------------------------------------------------------------------


def category() -> ColumnElement[str]:
    """The one category of a bid, or null if it is not in the tracker. Needs an outer join to TenderStage.

    It is worked out when it is read, so a bid that was just submitted or closed is right at once."""
    took_part, stage = Bid.submission_recorded_at.is_not(None), TenderStage.stage
    return case(
        (
            and_(took_part, or_(Bid.status == "CANCELLED", stage == Stage.CANCELLED)),
            Category.CANCELLED.value,
        ),
        (and_(took_part, stage.in_((Stage.TECHNICAL, Stage.FINANCIAL, Stage.AWARDED))), stage),
        (
            # Not the closing time alone: GeM may have extended the bid, and the check found it open.
            and_(took_part, or_(Bid.closes_at > func.now(), Bid.closes_at.is_(None), stage == Stage.OPEN)),
            case(
                (and_(Bid.closes_at.is_(None), stage == Stage.AWAITING), Category.AWAITING.value),
                else_=Category.SUBMITTED.value,
            ),
        ),
        (took_part, Category.AWAITING.value),
        (Bid.status.in_(CAN_BE_MISSED), Category.PREPARING.value),
        else_=None,
    )


def counts(db: Session, company_id: int) -> dict[str, int]:
    group = category().label("category")
    rows = db.execute(
        select(group, func.count())
        .select_from(Bid)
        .outerjoin(TenderStage, TenderStage.bid_id == Bid.id)
        .where(Bid.company_id == company_id, not_hidden())
        .group_by(group)
    )
    found = {name: n for name, n in rows if name}
    return {c.value: found.get(c, 0) for c in Category}


def _to_check(company_id: int) -> list[ColumnElement[bool]]:
    """Submitted bids that are closed on our side, and not finished on GeM's. No invented bids."""
    return [
        Bid.company_id == company_id,
        Bid.is_mock.is_(False),
        Bid.submission_recorded_at.is_not(None),
        Bid.status != "CANCELLED",
        or_(Bid.closes_at <= func.now(), Bid.closes_at.is_(None)),
        or_(TenderStage.stage.is_(None), TenderStage.stage.not_in((Stage.AWARDED, Stage.CANCELLED))),
    ]


def waiting_for_check(db: Session, company_id: int) -> int:
    query = select(func.count()).select_from(Bid).outerjoin(TenderStage, TenderStage.bid_id == Bid.id)
    return db.scalar(query.where(*_to_check(company_id))) or 0


# --- settings and money -------------------------------------------------------------------------------


def settings_of(db: Session, company_id: int, lock: bool = False) -> TrackerSettings:
    if lock:
        db.execute(select(func.pg_advisory_xact_lock(727004, company_id)))
    query = select(TrackerSettings).where(TrackerSettings.company_id == company_id)
    row = db.scalar(query.execution_options(populate_existing=True))
    if row is None:
        row = TrackerSettings(
            company_id=company_id, daily=True, daily_limit_usd=Decimal(1), monthly_limit_usd=Decimal(5)
        )
        if lock:
            db.add(row)
            db.flush()
    return row


def change_settings(db: Session, admin: User, daily: bool, day: Decimal, month: Decimal) -> None:
    row = settings_of(db, admin.company_id, lock=True)
    now = utcnow().astimezone(IST)
    if daily and not row.daily and now.hour >= DAILY_HOUR:
        row.daily_on = now.date()  # it begins tomorrow: the switch itself never spends money
    row.daily, row.daily_limit_usd, row.monthly_limit_usd = daily, day, month
    details = {"daily": daily, "daily_limit_usd": str(day), "monthly_limit_usd": str(month)}
    audit.record(
        db,
        company_id=admin.company_id,
        actor_id=admin.id,
        action="tracker.settings_changed",
        details=details,
    )


def spent(db: Session, company_id: int) -> tuple[Decimal, Decimal]:
    """Today's and this month's spending in IST, by the start of the update."""
    day = utcnow().astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)

    def since(start: datetime) -> Decimal:
        query = (
            select(func.sum(TrackerCheck.cost_usd + TrackerCheck.reserved_usd))
            .join(TrackerRun, TrackerRun.id == TrackerCheck.run_id)
            .where(TrackerRun.company_id == company_id, TrackerRun.started_at >= start)
        )
        return db.scalar(query) or Decimal(0)

    return since(day), since(day.replace(day=1))


def _over_limit(db: Session, company_id: int) -> str | None:
    limits, (today, month) = settings_of(db, company_id), spent(db, company_id)
    for left, when in (
        (limits.monthly_limit_usd - month, "this month"),
        (limits.daily_limit_usd - today, "today"),
    ):
        if left < MOST_COST:
            return (
                f"The tracker's spending limit for {when} is reached. An admin can change it in Update log."
            )
    return None


# --- starting an update -------------------------------------------------------------------------------


def running(db: Session, company_id: int) -> TrackerRun | None:
    query = select(TrackerRun).where(TrackerRun.company_id == company_id, TrackerRun.status == "running")
    return db.scalar(query)


def _begin(db: Session, company_id: int, user: User | None) -> TrackerRun:
    """Makes the list for the worker. The caller holds the settings lock and commits."""
    recent = utcnow() - SAME_BID_AFTER
    where = [
        *_to_check(company_id),
        or_(TenderStage.checked_at.is_(None), TenderStage.checked_at < recent),
    ]
    query = select(Bid.id).outerjoin(TenderStage, TenderStage.bid_id == Bid.id).where(*where)
    ids = list(db.scalars(query.order_by(Bid.closes_at, Bid.id)))
    if user and not ids:
        raise Conflict(
            "Every bid was checked in the last 15 minutes." if waiting_for_check(db, company_id) else NOTHING
        )
    now = utcnow()
    run = TrackerRun(
        company_id=company_id,
        daily=user is None,
        started_by=user.id if user else None,
        status="running",
        started_at=now,
        progress_at=now,
    )
    db.add(run)
    db.flush()
    db.add_all([TrackerCheck(run_id=run.id, bid_id=bid_id, next_at=now) for bid_id in ids])
    db.flush()
    return run


def start(db: Session, user: User) -> None:
    """The button. If an update is running already, that one is enough. The caller commits."""
    settings_of(db, user.company_id, lock=True)
    if running(db, user.company_id):
        return
    if not connected():
        raise Conflict(NO_TOKEN)
    if problem := _over_limit(db, user.company_id):
        raise Conflict(problem)
    run = _begin(db, user.company_id, user)
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action="tracker.update_started",
        details={"run": run.id},
    )


def start_daily(db: Session) -> int:
    """Once a day. If this computer was off in the morning, as soon as the app runs again that day."""
    now, started = utcnow().astimezone(IST), 0
    if now.hour < DAILY_HOUR:
        return 0
    today: date = now.date()
    done = select(TrackerSettings.company_id).where(
        or_(TrackerSettings.daily.is_(False), TrackerSettings.daily_on == today)
    )
    companies = list(db.scalars(select(Company.id).where(Company.id.not_in(done)).order_by(Company.id)))
    db.commit()
    for company_id in companies:
        settings = settings_of(db, company_id, lock=True)
        if settings.daily and settings.daily_on != today and not running(db, company_id):
            settings.daily_on = today
            run = _begin(db, company_id, None)
            started += 1
            if db.scalar(select(TrackerCheck.bid_id).where(TrackerCheck.run_id == run.id).limit(1)) is None:
                _finish(db, run)
            elif problem := (None if connected() else NO_TOKEN) or _over_limit(db, company_id):
                _finish(db, run, problem)
        db.commit()
    return started


# --- the worker ---------------------------------------------------------------------------------------


def advance(db: Session) -> bool:
    """One small step: one question, or one look at an answer. Returns whether there was something to do."""
    claimed = _claim(db)
    if claimed is None:
        return False
    check, number = claimed
    if check.status == "waiting":
        _ask(db, check, number)
    elif check.status == "asked":
        _look(db, check, number)
    else:
        # We stopped between asking and saving the answer. The question counts at its maximum.
        _again(db, check, "It is unclear whether Apify got the question.", check.reserved_usd)
    return True


def _claim(db: Session) -> tuple[TrackerCheck, str] | None:
    """Take one row that is due, for this worker alone. Nothing is locked while Apify is asked."""
    now = utcnow()
    db.execute(select(func.pg_advisory_xact_lock(727005)))  # so that AT_ONCE holds with two workers
    active = select(func.count()).select_from(TrackerCheck).where(TrackerCheck.status.in_(OPEN_CHECK[1:]))
    may_ask = (db.scalar(active) or 0) < AT_ONCE
    row = db.execute(
        select(TrackerCheck, TrackerRun, Bid.bid_number)
        .join(TrackerRun, TrackerRun.id == TrackerCheck.run_id)
        .join(Bid, Bid.id == TrackerCheck.bid_id)
        .where(
            TrackerRun.status == "running",
            TrackerCheck.status.in_(OPEN_CHECK if may_ask else OPEN_CHECK[1:]),
            TrackerCheck.next_at <= now,
        )
        .order_by(TrackerCheck.next_at, TrackerCheck.run_id, TrackerCheck.bid_id)
        .limit(1)
        .execution_options(populate_existing=True)
    ).first()
    if row is None:
        db.commit()
        return None
    check, run, number = row
    run.progress_at, check.next_at = now, now + LEASE
    db.commit()
    return check, number


def _ask(db: Session, check: TrackerCheck, number: str) -> None:
    run = db.get_one(TrackerRun, check.run_id)
    problem = (None if connected() else NO_TOKEN) or _over_limit(db, run.company_id)
    if problem:
        return _stop(db, run, problem)
    # The money is reserved first, so that a crash can never hide a question that was paid for.
    check.status, check.attempts, check.reserved_usd = "starting", check.attempts + 1, MOST_COST
    db.commit()
    try:
        started = make_gateway().start(question(number), MOST_COST, RUN_TIMEOUT)
    except Exception as exc:
        log.warning("tracker question not started: %s", type(exc).__name__)
        code = exc.status_code if isinstance(exc, ApifyApiError) else None
        if code in REFUSED:
            check.status, check.reserved_usd = "waiting", Decimal(0)
            return _stop(db, run, REFUSED[code])
        # A clear no, or no connection at all, cost nothing. Otherwise it may have started.
        free = isinstance(exc, ConnectError) or (code is not None and code < 500)
        text = "Apify is busy." if code == 429 else "Apify could not be reached."
        return _again(db, check, text, Decimal(0) if free else MOST_COST)
    check.external_run_id, check.status, check.asked_at = started.id, "asked", utcnow()
    check.next_at = utcnow() + LOOK_AGAIN
    db.commit()


REFUSED = {
    401: "Apify did not accept the token. Check APIFY_TOKEN in the .env file.",
    402: "Apify says that your account has no credit left.",
    403: "Your Apify token may not run this tool, or your account has no credit left.",
}


def _look(db: Session, check: TrackerCheck, number: str) -> None:
    rows, summary = [], {}
    try:
        gateway = make_gateway()
        info = gateway.look(str(check.external_run_id))
        if info is not None and info.finished:
            rows = gateway.rows(info)
            summary = {} if rows else gateway.summary(info) or {}
    except Exception as exc:
        log.warning("tracker answer not read: %s", type(exc).__name__)
        # The answer is paid for and stays at Apify, so look again before asking again.
        if utcnow() - (check.asked_at or utcnow()) < GIVE_UP:
            check.next_at = utcnow() + timedelta(minutes=1)
            db.commit()
            return
        return _again(db, check, "Apify did not answer.", check.reserved_usd)
    if info is None:
        return _again(db, check, "Apify no longer has the answer.", check.reserved_usd)
    if not info.finished:
        check.next_at = utcnow() + LOOK_AGAIN
        db.commit()
        return
    cost = max(info.cost_usd or Decimal(0), USUAL_COST)  # Apify adds the last charges a little later
    try:
        answer = read_answer(number, rows)
    except UnknownStage as exc:
        return _close(db, check, "failed", cost, f"GeM shows a stage this app does not know: {exc}.")
    if answer:
        return _save(db, check, answer, cost)
    if summary.get("reasonCode") == "sourceBlocked" or summary.get("stopReason") == "fetchError":
        _pay(check, cost)
        check.status = "waiting"
        run = db.get_one(TrackerRun, check.run_id)
        return _stop(db, run, "GeM did not let Apify in. Try again later.")
    if info.status == "SUCCEEDED":
        return _close(db, check, "failed", cost, "GeM's search did not find this bid number.")
    _again(db, check, "The question to Apify failed.", cost)


def _pay(check: TrackerCheck, cost: Decimal) -> None:
    check.cost_usd, check.reserved_usd = check.cost_usd + cost, Decimal(0)


def _again(db: Session, check: TrackerCheck, problem: str, cost: Decimal) -> None:
    """Try later, at longer and longer intervals, but not forever."""
    if check.attempts >= MOST_ATTEMPTS:
        return _close(db, check, "failed", cost, f"{problem} Tried {check.attempts} times.")
    _pay(check, cost)
    check.status, check.external_run_id, check.error = "waiting", None, problem
    check.next_at = utcnow() + timedelta(minutes=1) * 4 ** (check.attempts - 1)
    db.commit()


def _save(db: Session, check: TrackerCheck, answer: Answer, cost: Decimal) -> None:
    run = db.get_one(TrackerRun, check.run_id)
    now, row = utcnow(), db.get(TenderStage, check.bid_id, populate_existing=True, with_for_update=True)
    check.old_stage, check.new_stage = row.stage if row else None, answer.stage
    changed = check.old_stage != check.new_stage
    if row is None:
        row = TenderStage(bid_id=check.bid_id, company_id=run.company_id, changed_at=now)
        db.add(row)
    elif changed:
        row.changed_at = now
    row.stage, row.gem_text, row.checked_at = answer.stage, answer.text, now
    row.auction_number = answer.auction_number or row.auction_number
    _close(db, check, "changed" if changed else "unchanged", cost)


def _close(db: Session, check: TrackerCheck, status: str, cost: Decimal, error: str | None = None) -> None:
    _pay(check, cost)
    check.status, check.error, check.finished_at = status, error, utcnow()
    db.flush()
    run = db.scalars(
        select(TrackerRun).where(TrackerRun.id == check.run_id).with_for_update(of=TrackerRun)
    ).one()
    left = select(TrackerCheck.bid_id).where(
        TrackerCheck.run_id == run.id, TrackerCheck.status.in_(OPEN_CHECK)
    )
    if run.status == "running" and db.scalar(left.limit(1)) is None:
        _finish(db, run)
    db.commit()


def _stop(db: Session, run: TrackerRun, problem: str) -> None:
    """Something that would go wrong for every bid. Do not go on asking."""
    db.flush()
    _finish(db, run, problem)
    db.commit()


def _finish(db: Session, run: TrackerRun, problem: str = "") -> None:
    now = utcnow()
    open_rows = (TrackerCheck.run_id == run.id, TrackerCheck.status.in_(OPEN_CHECK))
    db.execute(
        update(TrackerCheck)
        .where(*open_rows)
        # What is still being asked is paid for, at its maximum until we know better.
        .values(
            status="skipped",
            finished_at=now,
            cost_usd=TrackerCheck.cost_usd + TrackerCheck.reserved_usd,
            reserved_usd=0,
        )
    )
    tally = dict(
        db.execute(
            select(TrackerCheck.status, func.count())
            .where(TrackerCheck.run_id == run.id)
            .group_by(TrackerCheck.status)
        ).all()
    )
    good = tally.get("changed", 0) + tally.get("unchanged", 0)
    bad = tally.get("failed", 0) + tally.get("skipped", 0)
    run.status = "succeeded" if not bad and not problem else "partial" if good else "failed"
    run.message, run.finished_at, run.progress_at = problem, now, now
    if run.status != "succeeded":
        what = problem or f"{bad} {'bid' if bad == 1 else 'bids'} could not be checked."
        admins = people_with(db, run.company_id, Permission.MANAGE_SETTINGS)
        notify(
            db,
            run.company_id,
            admins,
            Kind.SYSTEM,
            f"Tender Tracker: the update was not complete. {what}",
            link="/tender-tracker?tab=log",
            key=f"tracker:{run.id}",
        )
    db.flush()
