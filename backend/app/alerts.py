"""Alerts: who is told what, and when.

`notify` writes the alert for the app itself and queues it for each outside channel the person uses.
The checks below run every half minute in the worker. An alert with a key reaches a person once only.
Never put a cost, margin or limit in a message: anyone may read it.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import jobs
from app.channels import CHANNELS, Message
from app.config import get_settings
from app.db import utcnow
from app.models import (
    AlertDelivery,
    Bid,
    BidScore,
    Clarification,
    CompanyDocument,
    DataSource,
    Notification,
    User,
)
from app.permissions import ROLE_PERMISSIONS, Permission
from app.timezone import IST, only_date_known

DEADLINE_HOURS = (6, 24, 72)
EXPIRY_DAYS = (0, 7, 30)  # 0 = it has expired


class Kind(StrEnum):
    NEW_BID = "new_bid"
    APPROVAL = "approval"
    DEADLINE = "deadline"
    CHANGE = "change"
    QUESTION = "question"
    DOCUMENT = "document"
    UPDATE = "update"
    SYSTEM = "system"


LABELS = {
    Kind.NEW_BID: "New tenders with a high score",
    Kind.APPROVAL: "Approvals waiting for me",
    Kind.DEADLINE: "Bids closing in 72, 24 and 6 hours",
    Kind.CHANGE: "Changes to my bids",
    Kind.QUESTION: "Questions from buyers, and when the answer is due",
    Kind.DOCUMENT: "Company documents that expire",
    Kind.UPDATE: "Rate decisions, submissions and results",
    Kind.SYSTEM: "Backups that failed, and logins that look unsafe",
}


def people_with(db: Session, company_id: int, permission: Permission) -> set[int]:
    roles = [r.value for r, allowed in ROLE_PERMISSIONS.items() if permission in allowed]
    return set(
        db.scalars(
            select(User.id).where(User.company_id == company_id, User.is_active, User.roles.overlap(roles))
        )
    )


def notify(
    db: Session,
    company_id: int,
    user_ids: Iterable[int | None],
    kind: Kind,
    message: str,
    *,
    bid: Bid | None = None,
    link: str | None = None,
    key: str | None = None,
    outside: bool = True,
) -> int:
    """Tell these people. Returns how many had not been told before. The caller commits."""
    wanted = {i for i in user_ids if i is not None}
    if not wanted:
        return 0
    people = db.scalars(
        select(User).where(User.id.in_(wanted), User.company_id == company_id, User.is_active)
    )
    told = 0
    for user in people:
        new_id = db.scalar(
            insert(Notification)
            .values(
                company_id=company_id,
                user_id=user.id,
                bid_id=bid.id if bid else None,
                kind=kind,
                message=" ".join(message.split()),
                link=link,
                dedupe_key=key,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "dedupe_key"])
            .returning(Notification.id)
        )
        if new_id is None:
            continue
        told += 1
        if outside and not (bid and bid.is_mock):
            for name, channel in CHANNELS.items():
                if channel.ready() and channel.reaches(user) and kind not in user.muted_alerts.get(name, []):
                    db.add(AlertDelivery(notification_id=new_id, user_id=user.id, channel=name))
    return told


# --- checks made by the worker ----------------------------------------------------------------------


def _shown() -> object:
    """Mock bids raise no alert while they are turned off."""
    off = select(DataSource.company_id).where(DataSource.kind == "mock", DataSource.enabled.is_(False))
    return or_(Bid.is_mock.is_(False), Bid.company_id.not_in(off))


def _left(until: datetime, now: datetime) -> str:
    minutes = max(1, round((until - now).total_seconds() / 60))
    if minutes < 90:
        return f"{minutes} minutes"
    return f"{round(minutes / 60)} hours"


def _when(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def _closes(at: datetime, now: datetime) -> str:
    if only_date_known(at):
        return f"closes on {at.astimezone(IST):%d %b %Y}. The time is not known here, so check it on GeM."
    return f"closes in {_left(at, now)} ({_when(at)})."


def _step(until: datetime, now: datetime) -> int | None:
    """The closest warning that is due. Earlier ones that were never sent are not sent late."""
    hours = (until - now).total_seconds() / 3600
    return next((h for h in DEADLINE_HOURS if hours <= h), None)


def new_high_bids(db: Session, now: datetime | None = None) -> int:
    """One alert for everything found since the last look, so that a big import is one message."""
    now = now or utcnow()
    rows = db.execute(
        select(BidScore, Bid)
        .join(Bid, Bid.id == BidScore.bid_id)
        .where(
            BidScore.level == "high",
            BidScore.stale.is_(False),
            BidScore.high_alerted_at.is_(None),
            Bid.status == "NEW",
            Bid.bid_number.not_like("GEM/%/R/%"),
            or_(Bid.closes_at.is_(None), Bid.closes_at > now),
            _shown(),
        )
        .order_by(BidScore.total.desc(), Bid.closes_at.asc().nulls_last(), Bid.id)
        .with_for_update(of=BidScore, skip_locked=True)
    ).all()
    found: dict[int, list[tuple[BidScore, Bid]]] = {}
    for score, bid in rows:
        score.high_alerted_at = now
        found.setdefault(bid.company_id, []).append((score, bid))
    for company_id, group in found.items():
        score, best = group[0]
        name = f"{best.bid_number}, {(best.title or 'item not known')[:120]} ({score.total}/100)"
        if len(group) == 1:
            text, link = f"New tender with a high score: {name}.", None
        else:
            text, link = f"{len(group)} new tenders with a high score. The best is {name}.", "/inbox"
        notify(
            db,
            company_id,
            people_with(db, company_id, Permission.WORK_BIDS),
            Kind.NEW_BID,
            text,
            bid=best if len(group) == 1 else None,
            link=link,
            outside=not all(b.is_mock for _, b in group),
        )
    db.commit()
    return len(rows)


def bid_deadlines(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    open_statuses = {
        "SHORTLISTED": "It is not sent for approval yet.",
        "GO_PENDING": "It is waiting for approval.",
        "PREPARING": "It is still being prepared.",
        "RATE_PENDING": "The rate is waiting for approval.",
        "READY_TO_SUBMIT": "It is ready. Submit it on GeM.",
    }
    bids = db.scalars(
        select(Bid).where(
            Bid.status.in_(open_statuses),
            Bid.closes_at > now,
            Bid.closes_at <= now + timedelta(hours=max(DEADLINE_HOURS)),
            _shown(),
        )
    ).all()
    told = 0
    for bid in bids:
        if bid.closes_at is None or (step := _step(bid.closes_at, now)) is None:
            continue
        people: set[int | None] = {bid.owner_id}
        if bid.owner_id is None:
            people = {*people_with(db, bid.company_id, Permission.WORK_BIDS)}
        elif bid.status in ("GO_PENDING", "RATE_PENDING"):
            people |= people_with(db, bid.company_id, Permission.DECIDE_BIDS)
        told += notify(
            db,
            bid.company_id,
            people,
            Kind.DEADLINE,
            f"{bid.bid_number} {_closes(bid.closes_at, now)} {open_statuses[bid.status]}",
            bid=bid,
            key=f"deadline:{bid.id}:{bid.closes_at.timestamp():.0f}:{step}",
        )
    db.commit()
    return told


def question_deadlines(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    rows = db.execute(
        select(Clarification, Bid)
        .join(Bid, Bid.id == Clarification.bid_id)
        .where(
            Bid.status.in_(("SUBMITTED", "TECHNICAL_EVALUATION", "FINANCIAL_EVALUATION")),
            Clarification.answered_at.is_(None),
            Clarification.due_at <= now + timedelta(hours=max(DEADLINE_HOURS)),
            _shown(),
        )
    ).all()
    told = 0
    for row, bid in rows:
        late = row.due_at <= now
        step = 0 if late else _step(row.due_at, now)
        what = (
            f"the answer to the buyer was due on {_when(row.due_at)} and is not marked as given."
            if late
            else f"answer the buyer in {_left(row.due_at, now)} ({_when(row.due_at)})."
        )
        people: set[int | None] = {*people_with(db, bid.company_id, Permission.DECIDE_BIDS), bid.owner_id}
        told += notify(
            db,
            bid.company_id,
            people,
            Kind.QUESTION,
            f"{bid.bid_number}: {what}",
            bid=bid,
            link=f"/bids/{bid.id}?tab=results",
            key=f"question:{row.id}:{row.due_at.timestamp():.0f}:{step}",
        )
    db.commit()
    return told


def expiring_documents(db: Session, now: datetime | None = None) -> int:
    """Papers of the shared library. One that expired long before it was added raises no alert."""
    today = (now or utcnow()).astimezone(IST).date()
    rows = db.scalars(
        select(CompanyDocument).where(
            CompanyDocument.archived_at.is_(None),
            CompanyDocument.bid_id.is_(None),
            CompanyDocument.no_expiry.is_(False),
            CompanyDocument.expires_on.between(
                today - timedelta(days=7), today + timedelta(days=max(EXPIRY_DAYS))
            ),
        )
    ).all()
    told = 0
    for row in rows:
        if row.expires_on is None:
            continue
        days = (row.expires_on - today).days
        step = 0 if days < 0 else next(d for d in EXPIRY_DAYS[1:] if days <= d)
        date = row.expires_on.strftime("%d %b %Y")
        if days < 0:
            text = f"{row.title} expired on {date}. Upload the renewed one."
        else:
            when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            text = f"{row.title} expires {when} ({date})."
        told += notify(
            db,
            row.company_id,
            people_with(db, row.company_id, Permission.WORK_BIDS),
            Kind.DOCUMENT,
            text,
            link="/documents",
            key=f"document:{row.id}:{row.expires_on.isoformat()}:{step}",
        )
    db.commit()
    return told


# --- sending outside the app ------------------------------------------------------------------------


def queue_deliveries(db: Session) -> int:
    """One job for each person and channel with something to send."""
    waiting = db.execute(
        select(AlertDelivery.user_id, AlertDelivery.channel)
        .where(AlertDelivery.status == "waiting")
        .distinct()
    ).all()
    queued = 0
    for user_id, channel in waiting:
        payload = {"user_id": user_id, "channel": channel}
        queued += jobs.enqueue(db, "send_alerts", payload, dedupe_key=f"alerts:{channel}:{user_id}")
    db.commit()
    return queued


def send_alerts(db: Session, payload: dict[str, object], attempt: int, last: bool) -> None:
    """Send all that waits for one person as one message.

    It is marked as sent after the channel accepted it. If the worker dies in between, the person may get
    it twice, which is better than never hearing of a deadline.
    """
    user = db.get(User, payload["user_id"])
    channel = CHANNELS.get(str(payload["channel"]))
    rows = db.execute(
        select(AlertDelivery, Notification)
        .join(Notification, Notification.id == AlertDelivery.notification_id)
        .where(
            AlertDelivery.user_id == payload["user_id"],
            AlertDelivery.channel == payload["channel"],
            AlertDelivery.status == "waiting",
        )
        .order_by(Notification.id)
        .with_for_update(of=AlertDelivery, skip_locked=True)
    ).all()
    if not rows:
        return

    def finish(status: str, error: str | None = None) -> None:
        ids = [d.id for d, _ in rows]
        values = {"status": status, "error": error, "finished_at": utcnow()}
        db.execute(update(AlertDelivery).where(AlertDelivery.id.in_(ids)).values(**values))
        db.commit()

    if user is None or not user.is_active or channel is None:
        finish("failed", "This person can no longer log in.")
        return
    base = get_settings().app_url.rstrip("/")
    messages = [
        Message(n.message, f"{base}{n.link or (f'/bids/{n.bid_id}' if n.bid_id else '/')}") for _, n in rows
    ]
    try:
        channel.send(user, messages)
    except Exception as exc:
        if last or isinstance(exc, jobs.PermanentError):
            finish("failed", channel.explain(exc))
        raise
    finish("sent")


def delivery_counts(db: Session, company_id: int, since: datetime) -> dict[str, int]:
    rows = db.execute(
        select(AlertDelivery.status, func.count())
        .join(User, User.id == AlertDelivery.user_id)
        .where(User.company_id == company_id, AlertDelivery.created_at >= since)
        .group_by(AlertDelivery.status)
    )
    return {status: n for status, n in rows}
