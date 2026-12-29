"""Which alerts a person gets by email, and for admins whether the emails go out."""

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.alerts import LABELS, Kind, delivery_counts
from app.channels import CHANNELS, Message
from app.config import get_settings
from app.db import get_db, utcnow
from app.errors import AppError
from app.models import AlertDelivery, User
from app.permissions import Permission, permissions_for
from app.security import require

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Db = Annotated[Session, Depends(get_db)]
WORKERS_ONLY = {Kind.NEW_BID, Kind.DEADLINE, Kind.CHANGE, Kind.QUESTION, Kind.DOCUMENT, Kind.UPDATE}


class KindOut(BaseModel):
    kind: Kind
    label: str
    muted: list[str]  # channels this person turned off for it


class PreferencesOut(BaseModel):
    channels: dict[str, str]  # those that are set up: key and name
    address: str
    reachable: bool
    kinds: list[KindOut]


def _relevant(user: User) -> list[Kind]:
    allowed = permissions_for(user.roles)
    return [
        k
        for k in LABELS
        if (k in WORKERS_ONLY and Permission.WORK_BIDS in allowed)
        or (k == Kind.APPROVAL and Permission.DECIDE_BIDS in allowed)
        or (k == Kind.SYSTEM and Permission.MANAGE_SETTINGS in allowed)
    ]


@router.get("/preferences")
def preferences(user: Viewer) -> PreferencesOut:
    return PreferencesOut(
        channels={name: c.label for name, c in CHANNELS.items() if c.ready()},
        address=user.email,
        reachable=CHANNELS["email"].reaches(user),
        kinds=[
            KindOut(kind=k, label=LABELS[k], muted=[c for c in CHANNELS if k in user.muted_alerts.get(c, [])])
            for k in _relevant(user)
        ],
    )


class PreferencesIn(BaseModel):
    muted: dict[str, list[Kind]]


@router.put("/preferences")
def save_preferences(body: PreferencesIn, user: Viewer, db: Db) -> PreferencesOut:
    if set(body.muted) - set(CHANNELS):
        raise AppError("There is no such way to send alerts.")
    user.muted_alerts = {c: sorted(set(kinds)) for c, kinds in body.muted.items() if kinds}
    db.commit()
    return preferences(user)


class Failure(BaseModel):
    person: str
    error: str | None
    at: datetime


class StatusOut(BaseModel):
    email_ready: bool
    server: str | None
    sender: str | None
    app_url: str
    sent: int  # in the last 7 days
    waiting: int
    failed: int
    failures: list[Failure]


@router.get("/status")
def status(admin: Admin, db: Db) -> StatusOut:
    settings, ready = get_settings(), CHANNELS["email"].ready()
    since = utcnow() - timedelta(days=7)
    counts = delivery_counts(db, admin.company_id, since)
    failures = db.execute(
        select(User.name, AlertDelivery.error, AlertDelivery.finished_at)
        .join(User, User.id == AlertDelivery.user_id)
        .where(
            User.company_id == admin.company_id,
            AlertDelivery.status == "failed",
            AlertDelivery.created_at >= since,
        )
        .order_by(AlertDelivery.id.desc())
        .limit(10)
    )
    return StatusOut(
        email_ready=ready,
        server=f"{settings.smtp_host}:{settings.smtp_port}" if ready else None,
        sender=settings.email_from if ready else None,
        app_url=settings.app_url,
        sent=counts.get("sent", 0),
        waiting=counts.get("waiting", 0),
        failed=counts.get("failed", 0),
        failures=[Failure(person=n, error=e, at=at) for n, e, at in failures],
    )


@router.post("/test", status_code=204)
def send_test(admin: Admin, db: Db) -> None:
    """Sends one email to the admin who asks, and to nobody else."""
    channel = CHANNELS["email"]
    if not channel.ready():
        raise AppError("Email is not set up. Fill in SMTP_HOST and EMAIL_FROM in the .env file first.")
    if not channel.reaches(admin):
        raise AppError("Your login uses a demo address that cannot receive email.")
    message = Message("This is a test. Alerts by email work.", get_settings().app_url)
    try:
        channel.send(admin, [message])
    except Exception as exc:
        raise AppError(channel.explain(exc)) from exc
    audit.record(db, company_id=admin.company_id, actor_id=admin.id, action="alerts.tested")
    db.commit()
