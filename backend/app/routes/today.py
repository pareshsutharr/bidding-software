"""The notification list."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.bids import not_hidden
from app.db import get_db, utcnow
from app.models import Bid, Notification, User
from app.permissions import Permission
from app.security import require

router = APIRouter(prefix="/api", tags=["today"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Db = Annotated[Session, Depends(get_db)]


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
