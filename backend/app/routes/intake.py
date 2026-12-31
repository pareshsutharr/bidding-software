"""How fresh the list of tenders is, and whether documents are being read now."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import ai_reader
from app.ai_reader import Wait
from app.bids import not_hidden
from app.db import get_db
from app.models import Bid, Company, UploadItem, User
from app.permissions import Permission
from app.security import require

router = APIRouter(prefix="/api/intake", tags=["intake"])


class IntakeOut(BaseModel):
    last_added: datetime | None  # the newest tender, however it came in
    last_pdf: datetime | None  # the newest bid PDF that someone brought from GeM
    readings_left: int | None  # AI readings left today; null when the AI reader is not set up
    ai_mode: bool
    waiting: int  # documents that wait for the reason below
    wait: Wait | None  # why nothing is read now, and how it goes on


@router.get("")
def intake(
    user: Annotated[User, Depends(require(Permission.VIEW_BIDS))], db: Annotated[Session, Depends(get_db)]
) -> IntakeOut:
    company = user.company_id
    pdfs = select(func.max(UploadItem.created_at)).where(
        UploadItem.company_id == company, UploadItem.kind == "bid_pdf", UploadItem.bid_id.is_not(None)
    )
    settings = db.get_one(Company, company)
    left = max(0, settings.ai_reads_per_day - ai_reader.reads_today(db, company))
    wait = ai_reader.why_waiting(db, company)
    return IntakeOut(
        last_added=db.scalar(select(func.max(Bid.created_at)).where(Bid.company_id == company, not_hidden())),
        last_pdf=db.scalar(pdfs),
        readings_left=left if ai_reader.model_in_use(db) else None,
        ai_mode=settings.ai_mode,
        waiting=ai_reader.count_waiting(db, company, wait),
        wait=wait,
    )
