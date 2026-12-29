"""Rates of a bid. Two kinds of answer are kept apart on purpose:

* `/rates` and `/past-prices` are for everyone and never mention cost, margin, floor or ceiling.
* `/costs`, `/auction` and `/cost-settings` need VIEW_COSTS.
"""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import audit, workflow
from app.alerts import Kind, notify
from app.bids import lock_bid, not_hidden
from app.catalogue import alike, bid_facts, lines_fingerprint, lines_of, words
from app.db import get_db, utcnow
from app.errors import Conflict, NotFound
from app.models import (
    Bid,
    BidCost,
    BidLine,
    BidLineCost,
    CatalogueCost,
    CostSettings,
    PastPrice,
    RateVersion,
    User,
)
from app.permissions import Permission
from app.pricing import COST_PARTS, MIN_SAMPLES, Inputs, auction_steps, collect, figures, money, price_range
from app.reading import squash
from app.routes.catalogue import (
    MAX_ROWS,
    ImportResult,
    Money,
    Quantity,
    csv_file,
    problem,
    table_rows,
    text_of,
    tidy,
)
from app.routes.documents import uploaded
from app.security import require
from app.sources.manual import UnreadableFile, parse_date, parse_number

router = APIRouter(prefix="/api", tags=["pricing"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Decider = Annotated[User, Depends(require(Permission.DECIDE_BIDS))]
Coster = Annotated[User, Depends(require(Permission.VIEW_COSTS))]
Db = Annotated[Session, Depends(get_db)]
CAN_PROPOSE = ("PREPARING", "RATE_PENDING")
Rate = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=3)]


def _bid(db: Session, user: User, bid_id: int) -> Bid:
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    return bid


def _versions(db: Session, bid_id: int) -> list[RateVersion]:
    query = select(RateVersion).where(RateVersion.bid_id == bid_id).order_by(RateVersion.version_no.desc())
    return list(db.scalars(query))


def _notify(db: Session, bid: Bid, user_ids: set[int | None], message: str, actor: User) -> None:
    """Never put a cost, margin or limit in a message: anyone may be the reader."""
    notify(db, bid.company_id, user_ids - {actor.id}, Kind.UPDATE, message, bid=bid)


# --- rates: for everyone ---------------------------------------------------------------------------


class VersionOut(BaseModel):
    id: int
    version_no: int
    lines: list[dict[str, Any]]
    total: Decimal
    note: str | None
    created_by: str
    created_at: datetime
    decision: str | None  # approved | rejected | null = waiting
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None


class RateLine(BaseModel):
    id: int
    title: str
    product: str | None
    quantity: Decimal | None
    unit: str | None
    differences: list[str]  # where our product is not what was asked


class RatesOut(BaseModel):
    lines: list[RateLine]
    versions: list[VersionOut]
    approved: bool
    blocked: str | None  # why a rate cannot be proposed now
    outdated: bool  # the items changed after the latest rates were proposed
    above_estimate: bool  # the latest total is more than the buyer's own estimate


def _blocked(bid: Bid) -> str | None:
    if bid.status not in CAN_PROPOSE:
        if bid.status == "READY_TO_SUBMIT":
            return "The rate is approved. A manager can send the bid back to change it."
        return "Rates are proposed after the bid is approved for preparation."
    if bid.catalogue_ready_at is None:
        return "First complete the match on the Catalogue tab."
    return None


def _rates_out(db: Session, bid: Bid) -> RatesOut:
    lines, versions = lines_of(db, bid.id), _versions(db, bid.id)
    latest = versions[0] if versions else None
    return RatesOut(
        lines=[
            RateLine(
                id=ln.id,
                title=ln.title,
                product=ln.item.name if ln.item else None,
                quantity=ln.quantity,
                unit=ln.unit,
                differences=[
                    c["name"] for c in ln.comparison or [] if c["result"] in ("deviates", "unknown")
                ],
            )
            for ln in lines
        ],
        versions=[
            VersionOut(
                **{
                    k: getattr(v, k)
                    for k in (
                        "id", "version_no", "lines", "total", "note", "created_at", "decision", "decided_at",
                        "decision_note",
                    )
                },
                created_by=v.creator.name,
                decided_by=v.decider.name if v.decider else None,
            )
            for v in versions
        ],
        approved=bid.rate_approved_at is not None,
        blocked=_blocked(bid),
        outdated=latest is not None and latest.fingerprint != lines_fingerprint(lines),
        above_estimate=bool(latest and bid.estimated_value and latest.total > bid.estimated_value),
    )  # fmt: skip


@router.get("/bids/{bid_id}/rates")
def bid_rates(bid_id: int, user: Viewer, db: Db) -> RatesOut:
    return _rates_out(db, _bid(db, user, bid_id))


class LineRate(BaseModel):
    line_id: int
    rate: Rate


class ProposeIn(BaseModel):
    rates: list[LineRate] = Field(min_length=1, max_length=300)
    note: str | None = Field(None, max_length=2000)

    _tidy = field_validator("note", mode="before")(tidy)


@router.post("/bids/{bid_id}/rates", status_code=201)
def propose(bid_id: int, body: ProposeIn, user: Worker, db: Db) -> RatesOut:
    bid = lock_bid(db, user.company_id, bid_id)
    if blocked := _blocked(bid):
        raise Conflict(blocked)
    lines = lines_of(db, bid.id)
    rates = {r.line_id: r.rate for r in body.rates}
    if len(rates) != len(body.rates) or set(rates) != {ln.id for ln in lines}:
        raise Conflict("Give one rate for every item. Refresh to see the current items.")
    rows = [
        {
            "line_id": ln.id,
            "title": ln.title,
            "product": ln.item.name if ln.item else None,
            "quantity": format(ln.quantity.normalize(), "f"),
            "unit": ln.unit,
            "rate": str(money(rates[ln.id])),
            "amount": str(money(ln.quantity * rates[ln.id])),
        }
        for ln in lines
    ]
    last = db.scalar(select(func.max(RateVersion.version_no)).where(RateVersion.bid_id == bid.id)) or 0
    version = RateVersion(
        company_id=bid.company_id,
        bid_id=bid.id,
        version_no=last + 1,
        lines=rows,
        total=sum(Decimal(r["amount"]) for r in rows),
        note=body.note,
        fingerprint=lines_fingerprint(lines),
        created_by=user.id,
    )
    db.add(version)
    bid.rate_approved_at = None
    _log(db, user, bid, "rate.proposed", version=version.version_no, total=str(version.total))
    if bid.status == "RATE_PENDING":
        workflow.ask_for_approval(db, bid, user.id)
    db.commit()
    return _rates_out(db, bid)


def _log(
    db: Session, user: User, bid: Bid, action: str, reason: str | None = None, secret: bool = False, **d: Any
) -> None:
    audit.record(
        db,
        company_id=bid.company_id,
        actor_id=user.id,
        action=action,
        bid_id=bid.id,
        reason=reason,
        details=d,
        is_commercial=secret,
    )


def _latest(db: Session, bid: Bid, version_id: int) -> RateVersion:
    versions = _versions(db, bid.id)
    if not versions or versions[0].id != version_id:
        raise Conflict("Newer rates were proposed. Refresh to see them.")
    if bid.status != "RATE_PENDING":
        raise Conflict("This bid is not waiting for a rate decision.")
    return versions[0]


class ApproveIn(BaseModel):
    override_reason: str | None = Field(None, max_length=2000)  # commercial: only managers see it

    _tidy = field_validator("override_reason", mode="before")(tidy)


@router.post("/bids/{bid_id}/rates/{version_id}/approve")
def approve(bid_id: int, version_id: int, body: ApproveIn, user: Decider, _: Coster, db: Db) -> RatesOut:
    """Approve the latest rates. Outside the manager's own limits this needs a reason."""
    bid = lock_bid(db, user.company_id, bid_id)
    version = _latest(db, bid, version_id)
    lines = lines_of(db, bid.id)
    if version.fingerprint != lines_fingerprint(lines):
        raise Conflict("The items changed after these rates were proposed. Propose the rates again.")
    costs = _line_costs(db, lines)
    rates = {r["line_id"]: Decimal(r["rate"]) for r in version.lines}
    outside = []
    for number, line in enumerate(lines, 1):
        cost = costs.get(line.id)
        if cost is None or cost.floor_rate is None or cost.ceiling_rate is None:
            raise Conflict(f"Set the lowest and highest rate for item {number} first.")
        if rates[line.id] < cost.floor_rate:
            outside.append(f"item {number} is below your lowest rate")
        elif rates[line.id] > cost.ceiling_rate:
            outside.append(f"item {number} is above your highest rate")
    if outside and not body.override_reason:
        raise Conflict(f"A reason is needed: {'; '.join(outside)}.")
    version.decision, version.decider, version.decided_at = "approved", user, utcnow()
    version.decision_note = None
    bid.rate_approved_at = utcnow()
    _log(db, user, bid, "rate.approved", version=version.version_no, total=str(version.total))
    workflow.transition(db, bid, "approve_rate", user)
    if outside:
        _log(
            db, user, bid, "rate.override", body.override_reason, True,
            version=version.version_no, outside=outside,
        )  # fmt: skip
    _notify(db, bid, {bid.owner_id, version.created_by}, f"{bid.bid_number}: the rate was approved.", user)
    db.commit()
    return _rates_out(db, bid)


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)

    _tidy = field_validator("reason", mode="before")(tidy)


@router.post("/bids/{bid_id}/rates/{version_id}/reject")
def reject(bid_id: int, version_id: int, body: RejectIn, user: Decider, db: Db) -> RatesOut:
    """Ask for different rates. The bid stays at the rate step."""
    bid = lock_bid(db, user.company_id, bid_id)
    version = _latest(db, bid, version_id)
    version.decision, version.decider, version.decided_at = "rejected", user, utcnow()
    version.decision_note = body.reason
    _log(db, user, bid, "rate.rejected", body.reason, version=version.version_no)
    message = f"{bid.bid_number}: new rates are needed. See the Rate tab."
    _notify(db, bid, {bid.owner_id, version.created_by}, message, user)
    db.commit()
    return _rates_out(db, bid)


class RateRow(BaseModel):
    bid_id: int
    bid_number: str
    title: str | None
    organisation: str | None
    status: str
    closes_at: datetime | None
    is_mock: bool
    estimated_value: Decimal | None
    documents_ready: bool
    catalogue_ready: bool
    version_no: int | None
    total: Decimal | None
    decision: str | None


def _decision(bid: Bid, version: RateVersion | None) -> str | None:
    if bid.rate_approved_at:
        return "approved"
    # An approval that was undone by a send-back is waiting again.
    return "rejected" if version and version.decision == "rejected" else None


@router.get("/rates")
def all_rates(user: Viewer, db: Db) -> list[RateRow]:
    """Every bid between go approval and submission, soonest deadline first."""
    newest = select(func.max(RateVersion.id)).group_by(RateVersion.bid_id)
    rows = db.execute(
        select(Bid, RateVersion)
        .outerjoin(RateVersion, (RateVersion.bid_id == Bid.id) & RateVersion.id.in_(newest))
        .where(Bid.company_id == user.company_id, Bid.status.in_(workflow.APPROVED), not_hidden())
        .order_by(Bid.closes_at.asc().nulls_last(), Bid.id)
        .limit(500)
    )
    return [
        RateRow(
            bid_id=b.id,
            **{
                k: getattr(b, k)
                for k in (
                    "bid_number", "title", "organisation", "status", "closes_at", "is_mock",
                    "estimated_value",
                )
            },
            documents_ready=b.documents_ready_at is not None,
            catalogue_ready=b.catalogue_ready_at is not None,
            version_no=v.version_no if v else None,
            total=v.total if v else None,
            decision=_decision(b, v),
        )
        for b, v in rows
    ]  # fmt: skip


# --- cost and limits: only with VIEW_COSTS ----------------------------------------------------------


class SettingsBody(BaseModel):
    overhead_percent: Percent | None = None
    finance_percent: Percent | None = None
    emd_days: int | None = Field(None, ge=0, le=3650)
    epbg_days: int | None = Field(None, ge=0, le=3650)
    portal_percent: Percent | None = None
    portal_free_up_to: Money | None = None
    portal_maximum: Money | None = None


@router.get("/cost-settings")
def cost_settings(user: Coster, db: Db) -> SettingsBody:
    row = db.get(CostSettings, user.company_id)
    return SettingsBody.model_validate(row, from_attributes=True) if row else SettingsBody()


@router.put("/cost-settings")
def save_cost_settings(body: SettingsBody, user: Coster, db: Db) -> SettingsBody:
    row = db.get(CostSettings, user.company_id, with_for_update=True) or CostSettings(
        company_id=user.company_id
    )
    db.add(row)
    changes = {
        k: {"old": str(getattr(row, k)), "new": str(v)}
        for k, v in body.model_dump().items()
        if getattr(row, k) != v
    }  # fmt: skip
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    if changes:
        audit.record(
            db,
            company_id=user.company_id,
            actor_id=user.id,
            action="cost.settings",
            details={"changes": changes},
            is_commercial=True,
        )
    db.commit()
    return cost_settings(user, db)


def _line_costs(db: Session, lines: list[BidLine]) -> dict[int, BidLineCost]:
    rows = db.scalars(select(BidLineCost).where(BidLineCost.line_id.in_([ln.id for ln in lines])))
    return {r.line_id: r for r in rows}


class LineCost(BaseModel):
    line_id: int
    purchase: Money | None = None
    freight: Money | None = None
    installation: Money | None = None
    warranty: Money | None = None
    other: Money | None = None
    floor_rate: Rate | None = None
    ceiling_rate: Rate | None = None

    @model_validator(mode="after")
    def in_order(self) -> "LineCost":
        if (
            self.floor_rate is not None
            and self.ceiling_rate is not None
            and self.floor_rate > self.ceiling_rate
        ):
            raise ValueError("The lowest rate is above the highest rate")
        return self


class LineCostOut(LineCost):
    title: str
    quantity: Decimal | None
    unit: str | None
    gst_percent: Decimal | None
    catalogue_purchase: Decimal | None  # the product's purchase price, offered when nothing is entered


class FiguresOut(BaseModel):
    model_config = {"from_attributes": True}
    total: Decimal
    before_gst: Decimal
    goods: Decimal
    overhead: Decimal
    finance: Decimal
    portal: Decimal
    cost: Decimal
    margin: Decimal
    margin_percent: Decimal | None


class CostsOut(BaseModel):
    lines: list[LineCostOut]
    emd_paid: Decimal | None
    epbg_percent: Decimal | None
    bid_emd: Decimal | None  # from the bid's own terms, used when the two above are empty
    bid_epbg_percent: Decimal | None
    missing: list[str]
    at_floor: FiguresOut | None
    at_ceiling: FiguresOut | None
    at_latest: FiguresOut | None
    outside_limits: list[str]


def _terms(db: Session, bid: Bid) -> tuple[Decimal | None, Decimal | None]:
    """EMD and ePBG % that the bid asks for. "Not required" is zero; not stated stays unknown."""
    facts = bid_facts(db, bid.id)
    emd = (
        bid.emd_amount
        if bid.emd_amount is not None
        else (Decimal(0) if facts.get("emd_required") is False else None)
    )
    percent = facts.get("epbg_percent")
    if percent is not None:
        return emd, Decimal(str(percent))
    return emd, Decimal(0) if facts.get("epbg_required") is False else None


def _inputs(db: Session, bid: Bid, lines: list[BidLine], costs: dict[int, BidLineCost]) -> Inputs:
    own, (emd, epbg) = db.get(BidCost, bid.id), _terms(db, bid)
    if own and own.emd_paid is not None:
        emd = own.emd_paid
    if own and own.epbg_percent is not None:
        epbg = own.epbg_percent
    return collect(lines, costs, db.get(CostSettings, bid.company_id), emd, epbg)


def _latest_rates(db: Session, bid: Bid, lines: list[BidLine]) -> list[Decimal | None]:
    versions = _versions(db, bid.id)
    given = {r["line_id"]: Decimal(r["rate"]) for r in versions[0].lines} if versions else {}
    return [given.get(ln.id) for ln in lines]


def _costs_out(db: Session, bid: Bid) -> CostsOut:
    lines = lines_of(db, bid.id)
    costs = _line_costs(db, lines)
    inputs = _inputs(db, bid, lines, costs)
    own, (emd, epbg) = db.get(BidCost, bid.id), _terms(db, bid)
    prices = dict(
        db.execute(
            select(CatalogueCost.item_id, CatalogueCost.purchase).where(
                CatalogueCost.item_id.in_({ln.item_id for ln in lines})
            )
        ).all()
    )
    latest = _latest_rates(db, bid, lines)

    def limits(name: str) -> list[Decimal | None]:
        return [getattr(costs.get(ln.id), name, None) for ln in lines]

    floors, ceilings = limits("floor_rate"), limits("ceiling_rate")
    outside = []
    for number, (rate, low, high) in enumerate(zip(latest, floors, ceilings, strict=True), 1):
        if rate is not None and low is not None and rate < low:
            outside.append(f"Item {number} is below your lowest rate")
        if rate is not None and high is not None and rate > high:
            outside.append(f"Item {number} is above your highest rate")
    return CostsOut(
        lines=[
            LineCostOut(
                line_id=ln.id,
                title=ln.title,
                quantity=ln.quantity,
                unit=ln.unit,
                gst_percent=ln.gst_percent,
                catalogue_purchase=prices.get(ln.item_id),
                **{
                    k: getattr(costs.get(ln.id), k, None) for k in (*COST_PARTS, "floor_rate", "ceiling_rate")
                },
            )
            for ln in lines
        ],
        emd_paid=own.emd_paid if own else None,
        epbg_percent=own.epbg_percent if own else None,
        bid_emd=emd,
        bid_epbg_percent=epbg,
        missing=inputs.missing,
        at_floor=figures(inputs, floors),
        at_ceiling=figures(inputs, ceilings),
        at_latest=figures(inputs, latest),
        outside_limits=outside,
    )


@router.get("/bids/{bid_id}/costs")
def bid_costs(bid_id: int, user: Coster, db: Db) -> CostsOut:
    return _costs_out(db, _bid(db, user, bid_id))


class CostsIn(BaseModel):
    lines: list[LineCost] = Field(max_length=300)
    emd_paid: Money | None = None
    epbg_percent: Percent | None = None


@router.put("/bids/{bid_id}/costs")
def save_costs(bid_id: int, body: CostsIn, user: Coster, db: Db) -> CostsOut:
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.rate_approved_at is not None:
        raise Conflict("The rate is already approved. Send the bid back before you change its costs.")
    lines = {ln.id: ln for ln in lines_of(db, bid.id)}
    if {b.line_id for b in body.lines} != set(lines) or len(body.lines) != len(lines):
        raise Conflict("The items of this bid changed. Refresh and enter the costs again.")
    costs = _line_costs(db, list(lines.values()))
    changes: dict[str, Any] = {}
    for given in body.lines:
        row = costs.get(given.line_id)
        if row is None:
            row = BidLineCost(line_id=given.line_id, company_id=bid.company_id)
            db.add(row)
        for key, value in given.model_dump(exclude={"line_id"}).items():
            if getattr(row, key) != value:
                name = f"{lines[given.line_id].title[:80]}: {key}"
                changes[name] = {"old": str(getattr(row, key)), "new": str(value)}
                setattr(row, key, value)
    own = db.get(BidCost, bid.id)
    if own is None:
        own = BidCost(bid_id=bid.id, company_id=bid.company_id)
        db.add(own)
    for key in ("emd_paid", "epbg_percent"):
        if getattr(own, key) != getattr(body, key):
            changes[key] = {"old": str(getattr(own, key)), "new": str(getattr(body, key))}
            setattr(own, key, getattr(body, key))
    if changes:
        _log(db, user, bid, "cost.changed", secret=True, changes=changes)
    db.commit()
    return _costs_out(db, bid)


class AuctionOut(BaseModel):
    steps: list[dict[str, Any]]
    missing: list[str]


@router.get("/bids/{bid_id}/auction")
def auction(
    bid_id: int, user: Coster, db: Db, step: Annotated[Decimal, Query(gt=0, le=10**12)]
) -> AuctionOut:
    """A sheet to look at during a reverse auction. The app never bids."""
    bid = _bid(db, user, bid_id)
    lines = lines_of(db, bid.id)
    costs = _line_costs(db, lines)
    inputs = _inputs(db, bid, lines, costs)
    latest = _latest_rates(db, bid, lines)
    floors = [costs[ln.id].floor_rate if ln.id in costs else None for ln in lines]
    missing = list(inputs.missing)
    if not lines or None in latest:
        missing.append("Proposed rates for every item")
    if None in floors:
        missing.append("The lowest rate for every item")
    if missing:
        return AuctionOut(steps=[], missing=missing)
    steps = auction_steps(inputs, latest, floors, step)
    if not steps:
        missing = ["Rates above your lowest rates: the proposed total is already below them"]
    elif len(steps) > 200:
        missing = ["This step is small, so only the first 200 steps and the minimum are shown"]
    return AuctionOut(steps=steps, missing=missing)


# --- past prices: published and our own rates, for everyone -----------------------------------------


class PastIn(BaseModel):
    item_name: str = Field(min_length=2, max_length=300)
    category: str | None = Field(None, max_length=200)
    organisation: str | None = Field(None, max_length=300)
    state: str | None = Field(None, max_length=80)
    bid_number: str | None = Field(None, max_length=60)
    quantity: Quantity
    our_rate: Rate | None = None
    l1_rate: Rate | None = None
    decided_on: date

    _tidy = field_validator("item_name", "category", "organisation", "state", "bid_number", mode="before")(
        tidy
    )

    @model_validator(mode="after")
    def has_a_rate(self) -> "PastIn":
        if self.our_rate is None and self.l1_rate is None:
            raise ValueError("Give our rate, the L1 rate, or both")
        if self.decided_on > utcnow().date() + timedelta(days=1):
            raise ValueError("The date is in the future")
        return self


class PastOut(PastIn):
    model_config = {"from_attributes": True}
    id: int


class PastPage(BaseModel):
    items: list[PastOut]
    total: int


@router.get("/past-prices")
def past_prices(
    user: Viewer,
    db: Db,
    q: Annotated[str, Query(max_length=200)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PastPage:
    where = [PastPrice.company_id == user.company_id]
    for word in q.split()[:10]:
        text = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
        fields = ("item_name", "category", "organisation", "state", "bid_number")
        where.append(or_(*(getattr(PastPrice, f).ilike(text) for f in fields)))
    rows = db.scalars(
        select(PastPrice)
        .where(*where)
        .order_by(PastPrice.decided_on.desc(), PastPrice.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    total = db.scalar(select(func.count()).select_from(PastPrice).where(*where)) or 0
    return PastPage(items=[PastOut.model_validate(r) for r in rows], total=total)


def _known(db: Session, user: User, body: PastIn) -> bool:
    query = select(PastPrice.id).where(PastPrice.company_id == user.company_id)
    for key, value in body.model_dump().items():
        column = getattr(PastPrice, key)
        query = query.where(column.is_(None) if value is None else column == value)
    return db.scalar(query.limit(1)) is not None


def _add_past(db: Session, user: User, body: PastIn) -> None:
    db.add(PastPrice(company_id=user.company_id, created_by=user.id, **body.model_dump()))


@router.post("/past-prices", status_code=204)
def add_past(body: PastIn, user: Worker, db: Db) -> None:
    if _known(db, user, body):
        raise Conflict("This result is already here.")
    _add_past(db, user, body)
    audit.record(
        db, company_id=user.company_id, actor_id=user.id, action="past_price.added",
        details={"item": body.item_name},
    )  # fmt: skip
    db.commit()


@router.delete("/past-prices/{past_id}", status_code=204)
def remove_past(past_id: int, user: Worker, db: Db) -> None:
    row = db.scalar(select(PastPrice).where(PastPrice.id == past_id, PastPrice.company_id == user.company_id))
    if row is None:
        raise NotFound("This result is no longer here.")
    audit.record(
        db, company_id=user.company_id, actor_id=user.id, action="past_price.removed",
        details={"item": row.item_name, "our_rate": str(row.our_rate), "l1_rate": str(row.l1_rate)},
    )  # fmt: skip
    db.delete(row)
    db.commit()


PAST_COLUMNS = {
    "item_name": ("Item", ("item", "itemname", "name", "product")),
    "category": ("Category", ("category",)),
    "organisation": ("Organisation", ("organisation", "organization", "buyer")),
    "state": ("State", ("state", "location")),
    "bid_number": ("Bid number", ("bidnumber", "bidno")),
    "quantity": ("Quantity", ("quantity", "qty")),
    "our_rate": ("Our rate", ("ourrate", "ourprice")),
    "l1_rate": ("L1 rate", ("lrate", "lprice", "l", "lowestrate")),  # digits are dropped from headings
    "decided_on": ("Date", ("date", "decidedon", "resultdate")),
}


@router.get("/past-prices-template.csv")
def past_template(user: Worker) -> Response:
    return csv_file("past-prices-template.csv", [label for label, _ in PAST_COLUMNS.values()])


@router.post("/past-prices/import")
async def import_past(request: Request, user: Worker, db: Db) -> ImportResult:
    """Rows already here are left alone, so the same file can be loaded twice."""

    def load(file: UploadFile) -> ImportResult:
        rows = iter(table_rows(file))
        aliases = {a: key for key, (_, names) in PAST_COLUMNS.items() for a in names}
        columns = [aliases.get(re.sub(r"[^a-z]", "", text_of(h).casefold())) for h in next(rows, [])]
        for needed in ("item_name", "quantity", "decided_on"):
            if columns.count(needed) != 1:
                raise UnreadableFile(f"The first row must have one '{PAST_COLUMNS[needed][0]}' column.")
        result = ImportResult()
        for number, row in enumerate(rows, 2):
            if all(not text_of(v) for v in row):
                continue
            if number > MAX_ROWS + 1:
                raise UnreadableFile(f"The file has more than {MAX_ROWS:,} rows. Split it and try again.")
            values: dict[str, Any] = {}
            for key, value in zip(columns, row, strict=False):
                if not key or not text_of(value):
                    continue
                if key == "decided_on":
                    when = parse_date(value)
                    value = when.date() if isinstance(when, datetime) else when
                elif key in ("quantity", "our_rate", "l1_rate"):
                    value = parse_number(value)
                else:
                    value = text_of(value)
                values[key] = value
            try:
                body = PastIn(**values)
            except ValidationError as exc:
                result.failed += 1
                result.errors.append(f"Row {number}: {problem(exc)}")
                continue
            if _known(db, user, body):
                result.unchanged += 1
                continue
            _add_past(db, user, body)
            db.flush()
            result.created += 1
        audit.record(
            db, company_id=user.company_id, actor_id=user.id, action="past_price.imported",
            details={"created": result.created, "failed": result.failed},
        )  # fmt: skip
        db.commit()
        result.errors = result.errors[:50]
        return result

    async with uploaded(request) as files:
        return await run_in_threadpool(load, files[0])


class Similar(PastOut):
    gap_percent: Decimal | None  # how far our rate was above (+) or below (-) L1


class HistoryOut(BaseModel):
    items: list[Similar]
    samples: int  # results with an L1 rate
    needed: int
    low: Decimal | None  # null = too few results to suggest a range
    middle: Decimal | None
    high: Decimal | None


@router.get("/lines/{line_id}/past-prices")
def history(line_id: int, user: Viewer, db: Db) -> HistoryOut:
    """Results for the same kind of item, in a similar quantity, in the last three years."""
    line = db.scalar(select(BidLine).where(BidLine.id == line_id, BidLine.company_id == user.company_id))
    if line is None:
        raise NotFound("Item not found.")
    since = utcnow().date() - timedelta(days=3 * 365)
    query = select(PastPrice).where(PastPrice.company_id == user.company_id, PastPrice.decided_on >= since)
    if line.quantity:
        query = query.where(PastPrice.quantity.between(line.quantity / 4, line.quantity * 4))
    names = [words(line.title)] + ([words(line.item.name)] if line.item else [])
    category = squash(line.item.category or "") if line.item else ""
    similar = [
        p
        for p in db.scalars(query.order_by(PastPrice.decided_on.desc(), PastPrice.id.desc()))
        if max(alike(n, words(p.item_name)) for n in names) >= 0.6
        or (category and squash(p.category or "") == category)
    ]
    rates = [p.l1_rate for p in similar if p.l1_rate is not None]
    low, middle, high = price_range(rates) or (None, None, None)
    return HistoryOut(
        items=[
            Similar(
                **PastOut.model_validate(p).model_dump(),
                gap_percent=money((p.our_rate - p.l1_rate) / p.l1_rate * 100)
                if p.our_rate and p.l1_rate
                else None,
            )
            for p in similar[:50]
        ],
        samples=len(rates),
        needed=MIN_SAMPLES,
        low=low,
        middle=middle,
        high=high,
    )
