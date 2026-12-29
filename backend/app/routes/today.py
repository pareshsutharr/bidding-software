"""The Today screen and the notification list."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from app.bids import not_hidden
from app.db import get_db, utcnow
from app.models import Bid, Notification, UploadItem, User
from app.permissions import Permission, permissions_for
from app.routes.bids import BidRow
from app.security import require
from app.workflow import CAN_BE_MISSED, Status

router = APIRouter(prefix="/api", tags=["today"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Db = Annotated[Session, Depends(get_db)]


class BidGroup(BaseModel):
    items: list[BidRow]
    total: int


class TodayOut(BaseModel):
    approvals: BidGroup | None  # null for people who cannot approve
    mine: BidGroup
    uploads_waiting: int
    unowned: int


@router.get("/today")
def today(user: Viewer, db: Db) -> TodayOut:
    allowed = permissions_for(user.roles)

    def group(*where) -> BidGroup:
        where = (Bid.company_id == user.company_id, not_hidden(), *where)
        rows = db.scalars(
            select(Bid)
            .options(joinedload(Bid.owner), joinedload(Bid.score))
            .where(*where)
            .order_by(Bid.closes_at.asc().nulls_last(), Bid.id)
            .limit(50)
        ).all()
        return BidGroup(items=rows, total=db.scalar(select(func.count()).select_from(Bid).where(*where)) or 0)

    waiting = (Status.GO_PENDING, Status.RATE_PENDING)
    my_work = (Status.SHORTLISTED, Status.PREPARING, Status.READY_TO_SUBMIT)
    uploads = (
        select(func.count())
        .select_from(UploadItem)
        .where(
            UploadItem.company_id == user.company_id, UploadItem.status.in_(("needs_bid_number", "failed"))
        )
    )
    unowned = (
        select(func.count())
        .select_from(Bid)
        .where(
            Bid.company_id == user.company_id,
            Bid.owner_id.is_(None),
            Bid.status.in_(CAN_BE_MISSED),
            not_hidden(),
        )
    )
    return TodayOut(
        approvals=group(Bid.status.in_(waiting)) if Permission.DECIDE_BIDS in allowed else None,
        mine=group(Bid.owner_id == user.id, Bid.status.in_(my_work)),
        uploads_waiting=(db.scalar(uploads) or 0) if Permission.WORK_BIDS in allowed else 0,
        unowned=db.scalar(unowned) or 0,
    )


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    bid_id: int | None
    link: str | None
    message: str
    read_at: datetime | None
    created_at: datetime


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    unread: int


@router.get("/notifications")
def notifications(user: Viewer, db: Db) -> NotificationPage:
    hidden = select(Bid.id).where(Bid.company_id == user.company_id, ~not_hidden())
    mine = and_(
        Notification.user_id == user.id,
        or_(Notification.bid_id.is_(None), Notification.bid_id.not_in(hidden)),
    )
    items = db.scalars(select(Notification).where(mine).order_by(Notification.id.desc()).limit(30)).all()
    unread = db.scalar(
        select(func.count()).select_from(Notification).where(mine, Notification.read_at.is_(None))
    )
    return NotificationPage(items=items, unread=unread or 0)


@router.post("/notifications/read", status_code=204)
def mark_read(user: Viewer, db: Db) -> None:
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    db.commit()
