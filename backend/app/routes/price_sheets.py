"""The two price sheets, and what they say about the items of a bid. Every route needs VIEW_COSTS."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import price_help, price_sheets
from app.catalogue import bid_facts, lines_of
from app.db import get_db, utcnow
from app.errors import NotFound
from app.google_sheets import link_of
from app.models import Bid, BidLine, FloorPrice, MarketPrice, PriceSheet, User
from app.permissions import Permission
from app.security import require
from app.timezone import IST

router = APIRouter(prefix="/api", tags=["price sheets"])
Coster = Annotated[User, Depends(require(Permission.VIEW_COSTS))]
Db = Annotated[Session, Depends(get_db)]
Kind = Literal["floor", "ceiling"]


class Group(BaseModel):
    name: str
    prices: int


class SheetOut(BaseModel):
    kind: Kind
    link: str | None  # null = nothing is connected
    prices: int
    groups: list[Group]
    unread: int  # rows with a price that could not be understood
    read_at: datetime | None  # the prices are from then
    checked_at: datetime | None
    error: str | None  # why the last try failed; the prices from before are still used


class LinkIn(BaseModel):
    link: str = Field(min_length=1, max_length=500)


@router.get("/price-sheets")
def sheets(user: Coster, db: Db) -> list[SheetOut]:
    rows = {s.kind: s for s in db.scalars(select(PriceSheet).where(PriceSheet.company_id == user.company_id))}
    out = []
    for kind in price_sheets.KINDS:
        row = rows.get(kind)
        summary: dict[str, Any] = row.summary if row else {"groups": [], "unread": 0}
        out.append(
            SheetOut(
                kind=kind,
                link=link_of(row.sheet_id) if row else None,
                prices=sum(g["prices"] for g in summary["groups"]),
                groups=summary["groups"],
                unread=summary["unread"],
                read_at=row.read_at if row else None,
                checked_at=row.checked_at if row else None,
                error=row.error if row else None,
            )
        )
    return out


@router.put("/price-sheets/{kind}")
def connect(kind: Kind, body: LinkIn, user: Coster, db: Db) -> list[SheetOut]:
    """Reads the sheet and keeps its prices. When that fails, everything stays as it was."""
    price_sheets.connect(db, company_id=user.company_id, user_id=user.id, kind=kind, link=body.link)
    return sheets(user, db)


@router.post("/price-sheets/{kind}/read")
def read_again(kind: Kind, user: Coster, db: Db) -> list[SheetOut]:
    price_sheets.refresh(db, user.company_id, kind)
    return sheets(user, db)


class FloorChoiceOut(BaseModel):
    model_config = {"from_attributes": True}
    id: int
    name: str
    facts: str
    rate: Decimal | None
    slab: str | None
    differs: list[str]
    extra_percent: Decimal | None
    extra_when: str | None
    checked_on: date | None


class FloorHelpOut(BaseModel):
    model_config = {"from_attributes": True}
    choices: list[FloorChoiceOut]
    picked: int | None
    unsure: list[str]


class MarketRow(BaseModel):
    model_config = {"from_attributes": True}
    id: int
    bid_number: str
    category: str | None
    summary: str | None
    organisation: str | None
    quantity: Decimal
    rate: Decimal
    ended_on: date | None


class MarketHelpOut(BaseModel):
    model_config = {"from_attributes": True}
    rows: list[MarketRow]
    samples: int
    same: list[str]
    low: Decimal | None
    middle: Decimal | None
    high: Decimal | None
    wide: bool


class LineHelp(BaseModel):
    line_id: int
    floor: FloorHelpOut | None  # null = nothing in the sheet fits
    ceiling: MarketHelpOut | None


class HelpOut(BaseModel):
    floor: bool  # is this sheet connected
    ceiling: bool
    guarantee: bool | None  # does the bid ask for an ePBG; null = not stated
    lines: list[LineHelp]


def _wants_brand(bid: Bid, line: BidLine, facts: dict[str, Any]) -> bool:
    asked = str(facts.get("brand_required") or "").casefold()
    return "pac only" in f"{bid.title} {line.title}".casefold() or asked not in ("", "no", "none", "any")


@router.get("/bids/{bid_id}/price-help")
def price_help_for(bid_id: int, user: Coster, db: Db) -> HelpOut:
    """The prices of both sheets that belong to each item of this bid."""
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    company = user.company_id
    kinds = set(db.scalars(select(PriceSheet.kind).where(PriceSheet.company_id == company)))
    lines, facts = lines_of(db, bid.id), bid_facts(db, bid.id)
    floors, results = [], []
    if lines:
        order = select(FloorPrice).where(FloorPrice.company_id == company).order_by(FloorPrice.id)
        floors = list(db.scalars(order))
        results = list(db.scalars(select(MarketPrice).where(MarketPrice.company_id == company)))
    today = utcnow().astimezone(IST).date()
    return HelpOut(
        floor="floor" in kinds,
        ceiling="ceiling" in kinds,
        guarantee=facts.get("epbg_required"),
        lines=[
            LineHelp(
                line_id=line.id,
                floor=price_help.floor_help(line, floors),
                ceiling=price_help.market_help(
                    line, results, today=today, branded=_wants_brand(bid, line, facts)
                ),
            )
            for line in lines
        ],
    )
