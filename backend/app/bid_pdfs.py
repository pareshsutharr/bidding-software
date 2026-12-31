"""Which open bids still need their PDF.

"Fetch bids" brings what Apify read from the bid document. The specifications, the consignees and the
buyer's added terms are only in the PDF. GeM gives it to a person's browser and not to programs like ours, so
"Fetch bids" and "Read all PDFs" let the browser download them, and downloads.py takes them in. Nothing here
contacts GeM.
"""

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.details import APIFY, PDF
from app.models import Bid, BidDocument, BidScore, BidSourceDetails
from app.scoring import OURS_FIRST
from app.workflow import CAN_BE_MISSED, Status

# The browser is sent to this address, so nothing else is let through.
ON_GEM = re.compile(r"https://bidplus\.gem\.gov\.in/showbidDocument/\d+")


def _useful(company_id: int) -> tuple[ColumnElement[bool], ...]:
    """Bids that can still be won: open, and nobody said no to them."""
    return (
        Bid.company_id == company_id,
        Bid.is_mock.is_(False),
        Bid.status.in_((Status.NEW, *CAN_BE_MISSED)),
        Bid.closes_at > utcnow(),
    )


def _has_pdf() -> ColumnElement[bool]:
    read = select(BidSourceDetails.id).where(
        BidSourceDetails.bid_id == Bid.id, BidSourceDetails.source == PDF
    )
    filed = select(BidDocument.id).where(BidDocument.bid_id == Bid.id)
    return or_(filed.correlate(Bid).exists(), read.correlate(Bid).exists())


def waiting(db: Session, company_id: int) -> list[dict[str, Any]]:
    """Bids that people work on come first, then as in the list of new bids. A person can stop at any time."""
    address = BidSourceDetails.data["document_url"].astext
    query = (
        select(Bid.id, Bid.bid_number, address)
        .join(BidSourceDetails, (BidSourceDetails.bid_id == Bid.id) & (BidSourceDetails.source == APIFY))
        .outerjoin(BidScore, BidScore.bid_id == Bid.id)
        .where(*_useful(company_id), ~_has_pdf(), address.is_not(None))
        .order_by(Bid.status == Status.NEW, *OURS_FIRST)
    )
    return [
        {"bid_id": bid_id, "bid_number": number, "url": url}
        for bid_id, number, url in db.execute(query)
        if ON_GEM.fullmatch(url)
    ]


def count_read(db: Session, company_id: int) -> int:
    return db.scalar(select(func.count(Bid.id)).where(*_useful(company_id), _has_pdf())) or 0


def arrived(db: Session, company_id: int, ids: Iterable[int]) -> list[int]:
    query = select(Bid.id).where(Bid.company_id == company_id, Bid.id.in_(list(ids)), _has_pdf())
    return list(db.scalars(query.order_by(Bid.id)))
