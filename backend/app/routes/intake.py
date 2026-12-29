"""How fresh the list of tenders is, and whether bid PDFs from GeM can be read by AI now."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.bids import not_hidden
from app.config import get_settings
from app.db import get_db
from app.llm import get_llm
from app.models import Bid, UploadItem, User
from app.permissions import Permission
from app.reading import reads_today
from app.security import require

router = APIRouter(prefix="/api/intake", tags=["intake"])


class IntakeOut(BaseModel):
    last_added: datetime | None  # the newest tender, however it came in
    last_pdf: datetime | None  # the newest bid PDF that someone brought from GeM
    readings_left: int | None  # AI readings left today; null when the AI reader is not set up


@router.get("")
def intake(
    user: Annotated[User, Depends(require(Permission.VIEW_BIDS))], db: Annotated[Session, Depends(get_db)]
) -> IntakeOut:
    company = user.company_id
    pdfs = select(func.max(UploadItem.created_at)).where(
        UploadItem.company_id == company, UploadItem.kind == "bid_pdf", UploadItem.bid_id.is_not(None)
    )
    left = max(0, get_settings().ai_reads_per_day - reads_today(db, company))
    return IntakeOut(
        last_added=db.scalar(select(func.max(Bid.created_at)).where(Bid.company_id == company, not_hidden())),
        last_pdf=db.scalar(pdfs),
        readings_left=left if get_llm() else None,
    )
