"""Settings, AI mode: the switch, its limits, what it costs, and what waits."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app import ai_reader, audit
from app.ai_reader import Wait
from app.db import get_db, utcnow
from app.models import Bid, Company, DocumentRead, StoredFile, User
from app.permissions import Permission
from app.security import require

router = APIRouter(prefix="/api/reader", tags=["reader"])
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Db = Annotated[Session, Depends(get_db)]
SHOWN = 50
FAILED_FOR = timedelta(days=7)


class ReaderIn(BaseModel):
    on: bool
    per_day: int = Field(ge=1, le=1000)
    usd_per_month: Decimal = Field(ge=0, le=1000, decimal_places=2)


class Waiting(BaseModel):
    id: int
    bid_id: int
    bid_number: str
    filename: str
    status: str  # queued | running | failed
    why: str | None  # only what is about this one document
    asked_at: datetime


class ReaderOut(ReaderIn):
    ready: bool  # whether there is a key
    is_mock: bool
    model: str | None
    today: int
    month: int
    month_usd: Decimal  # estimated from the tokens used
    would_read: int  # documents it would read at once if it was turned on now
    wait: Wait | None  # why nothing is read now
    documents: list[Waiting]


def _out(db: Session, admin: User) -> ReaderOut:
    company = db.get_one(Company, admin.company_id)
    model = ai_reader.model_in_use(db)
    count, cost = ai_reader.this_month(db, company.id)
    later = DocumentRead.__table__.alias()
    again = select(later.c.id).where(
        later.c.bid_id == DocumentRead.bid_id, later.c.file_id == DocumentRead.file_id,
        later.c.id > DocumentRead.id,
    )  # fmt: skip
    failed = and_(
        DocumentRead.status == "failed", DocumentRead.finished_at > utcnow() - FAILED_FOR, ~again.exists()
    )
    rows = db.execute(
        select(DocumentRead, Bid.bid_number, StoredFile.filename)
        .join(Bid, Bid.id == DocumentRead.bid_id)
        .join(StoredFile, StoredFile.id == DocumentRead.file_id)
        .where(
            DocumentRead.company_id == company.id, or_(DocumentRead.status.in_(("queued", "running")), failed)
        )
        .order_by(DocumentRead.status.desc(), DocumentRead.id)
        .limit(SHOWN)
    ).all()
    return ReaderOut(
        on=company.ai_mode,
        per_day=company.ai_reads_per_day,
        usd_per_month=company.ai_usd_per_month,
        ready=model is not None,
        is_mock=model == "mock",
        model=model,
        today=ai_reader.reads_today(db, company.id),
        month=count,
        month_usd=cost,
        would_read=0 if company.ai_mode else ai_reader.would_read(db, company.id),
        wait=ai_reader.why_waiting(db, company.id),
        documents=[
            Waiting(
                id=read.id, bid_id=read.bid_id, bid_number=number, filename=filename, status=read.status,
                why=read.error, asked_at=read.created_at,
            )
            for read, number, filename in rows
        ],
    )  # fmt: skip


@router.get("")
def reader(admin: Admin, db: Db) -> ReaderOut:
    return _out(db, admin)


@router.put("")
def change(body: ReaderIn, admin: Admin, db: Db) -> ReaderOut:
    changed = ai_reader.change(db, admin, body.on, body.per_day, body.usd_per_month)
    if changed:
        audit.record(
            db, company_id=admin.company_id, actor_id=admin.id, action="ai_mode.changed", details=changed
        )
    db.commit()
    return _out(db, admin)


@router.post("/try")
def try_now(admin: Admin, db: Db) -> ReaderOut:
    """Somebody added credit or corrected the key, so do not wait for the next try."""
    ai_reader.try_now(db, admin.company_id)
    db.commit()
    return _out(db, admin)
