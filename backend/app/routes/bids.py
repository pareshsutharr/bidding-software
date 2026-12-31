from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, joinedload

from app import ai_reader, audit, file_texts, flow, jobs, scoring, workflow
from app.bid_files import GONE, removed_files
from app.bids import FIELD_LABELS, MANUAL_EDIT, BidFields, BidRecord, apply_record, lock_bid, not_hidden
from app.db import get_db, utcnow
from app.details import APIFY, FACTS, OCR, PDF, TENDER_IQ, compare
from app.errors import AppError, Conflict, NotFound
from app.models import AuditEvent, Bid, BidDocument, BidScore, BidSourceDetails, BidVersion, User
from app.permissions import Permission, permissions_for
from app.security import require
from app.storage import get_storage
from app.workflow import CAN_BE_MISSED, Status

router = APIRouter(prefix="/api/bids", tags=["bids"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Db = Annotated[Session, Depends(get_db)]
Priority = Literal["high", "medium", "low"]


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class BidRow(BaseModel):
    """List row. Response models name every field, so a new column is never exposed by accident."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    bid_number: str
    title: str | None
    category: str | None
    ministry: str | None
    organisation: str | None
    state: str | None
    city: str | None
    quantity: Decimal | None
    estimated_value: Decimal | None
    bid_type: str | None
    closes_at: datetime | None
    status: str
    priority: str | None
    owner: PersonOut | None
    changed_since_approval: bool
    is_mock: bool
    score_total: int | None
    score_level: str | None
    match_reasons: list[str]
    only_our_products: bool
    decision_reason: str | None = None  # why the bid was put away


class BidPage(BaseModel):
    items: list[BidRow]
    total: int
    page: int
    page_size: int


class ActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    action: str
    label: str
    to_status: str
    reason_required: bool
    blocked_reason: str | None
    form: str | None  # the tab where this is recorded; the plain move is refused


class DocumentOut(BaseModel):
    file_id: int
    filename: str
    size_bytes: int
    sha256: str
    created_at: datetime
    removed_at: datetime | None  # the app kept what it read, not the PDF


class VersionOut(BaseModel):
    version_no: int
    changes: dict[str, Any]
    is_material: bool
    source: str
    reason: str | None
    created_by: str | None
    created_at: datetime


class BidDetail(BidRow):
    department: str | None
    emd_amount: Decimal | None
    reverse_auction: bool | None
    published_at: datetime | None
    version_no: int
    created_at: datetime
    updated_at: datetime
    actions: list[ActionOut]
    documents: list[DocumentOut]
    versions: list[VersionOut]


class EventOut(BaseModel):  # no id: a gap in the numbers would show that a hidden event exists
    action: str
    actor: str | None
    reason: str | None
    details: dict[str, Any]
    created_at: datetime


SORTS = {
    "closes_at": Bid.closes_at,
    "estimated_value": Bid.estimated_value,
    "quantity": Bid.quantity,
    "created_at": Bid.created_at,
    "bid_number": Bid.bid_number,
    "score": BidScore.total,
}

# GeM numbers reverse auctions GEM/2026/R/... They have no bid document of their own.
IS_AUCTION = Bid.bid_number.like("GEM/%/R/%")
VIEWS = {
    "inbox": and_(Bid.status == Status.NEW, ~IS_AUCTION),
    "mine": Bid.status.in_(
        (
            *CAN_BE_MISSED,
            Status.SUBMITTED,
            Status.TECHNICAL_EVALUATION,
            Status.FINANCIAL_EVALUATION,
            Status.WON,
            Status.LOST,
            Status.MISSED,
            Status.DISQUALIFIED,
        )
    ),
    "rejected": or_(
        Bid.status.in_((Status.FILTERED_OUT, Status.REJECTED, Status.CANCELLED)),
        and_(Bid.status == Status.NEW, IS_AUCTION),
    ),
}


class Filters(BaseModel):
    q: str | None = Field(None, max_length=200)
    status: list[Status] = []
    state: list[str] = []
    ministry: list[str] = []
    bid_type: list[Literal["product", "service", "boq", "unknown"]] = []
    priority: list[Priority] = []
    owner: Literal["me", "none"] | None = None
    # "open" includes bids whose deadline is unknown: missing data is never treated as closed.
    closing: Literal["open", "24h", "72h", "7d", "closed", "unknown", "all"] = "open"
    mock: bool | None = None
    view: Literal["inbox", "mine", "rejected"] | None = None
    matched: bool | None = None  # true = at least one keyword matches
    level: list[Literal["high", "medium", "low"]] = []
    min_value: Decimal | None = None
    max_value: Decimal | None = None


def apply_filters(query: Select, f: Filters, user: User) -> Select:
    query = query.where(Bid.company_id == user.company_id, not_hidden())
    if f.q and (words := f.q.split()):
        # Each word is quoted, so search operators typed by a user are treated as plain text.
        prefix = " & ".join("'" + w.replace("\\", "\\\\").replace("'", "''") + "':*" for w in words)
        query = query.where(Bid.search.op("@@")(func.to_tsquery(text("'simple'"), prefix)))
    if f.status:
        query = query.where(Bid.status.in_(f.status))
    for column, chosen in ((Bid.state, f.state), (Bid.ministry, f.ministry), (Bid.priority, f.priority)):
        if chosen:
            query = query.where(column.in_(chosen))
    if f.bid_type:
        known = [t for t in f.bid_type if t != "unknown"]
        query = query.where(
            or_(Bid.bid_type.in_(known), Bid.bid_type.is_(None) if "unknown" in f.bid_type else False)
        )
    if f.owner == "me":
        query = query.where(Bid.owner_id == user.id)
    elif f.owner == "none":
        query = query.where(Bid.owner_id.is_(None))

    if f.mock is not None:
        query = query.where(Bid.is_mock.is_(f.mock))

    if f.view:
        query = query.where(VIEWS[f.view])
    if f.matched is not None or f.level:
        scores = select(BidScore.bid_id).where(BidScore.company_id == user.company_id)
        if f.level:
            query = query.where(Bid.id.in_(scores.where(BidScore.level.in_(f.level))))
        if f.matched is not None:
            hits = scores.where(func.jsonb_array_length(BidScore.matched) > 0)
            query = query.where(Bid.id.in_(hits) if f.matched else Bid.id.not_in(hits))

    now = utcnow()
    windows = {"24h": timedelta(hours=24), "72h": timedelta(hours=72), "7d": timedelta(days=7)}
    if f.closing == "open":
        query = query.where(or_(Bid.closes_at > now, Bid.closes_at.is_(None)))
    elif f.closing in windows:
        query = query.where(and_(Bid.closes_at > now, Bid.closes_at <= now + windows[f.closing]))
    elif f.closing == "closed":
        query = query.where(Bid.closes_at <= now)
    elif f.closing == "unknown":
        query = query.where(Bid.closes_at.is_(None))
    if f.min_value is not None:
        query = query.where(Bid.estimated_value >= f.min_value)
    if f.max_value is not None:
        query = query.where(Bid.estimated_value <= f.max_value)
    return query


class ListQuery(Filters):
    # "ours_first" has one fixed order, so "descending" does not change it.
    sort: Literal[
        "closes_at", "estimated_value", "quantity", "created_at", "bid_number", "score", "ours_first"
    ] = "closes_at"
    descending: bool = False
    page: int = Field(1, ge=1, le=10_000)
    page_size: int = Field(50, ge=1, le=200)


@router.get("")
def list_bids(query: Annotated[ListQuery, Query()], user: Viewer, db: Db) -> BidPage:
    total = db.scalar(apply_filters(select(func.count()).select_from(Bid), query, user)) or 0
    if query.sort == "ours_first":
        order = scoring.OURS_FIRST
    else:
        column = SORTS[query.sort]
        order = ((column.desc() if query.descending else column.asc()).nulls_last(), Bid.id)
    # Pick the page by id first: sorting whole bids with their scores is slow on the later pages.
    page = apply_filters(select(Bid.id), query, user)
    if query.sort in ("score", "ours_first"):
        page = page.outerjoin(BidScore, BidScore.bid_id == Bid.id)
    ids = db.scalars(
        page.order_by(*order).limit(query.page_size).offset((query.page - 1) * query.page_size)
    ).all()
    found = db.scalars(
        select(Bid).where(Bid.id.in_(ids)).options(joinedload(Bid.owner), joinedload(Bid.score))
    )
    by_id = {bid.id: bid for bid in found}
    rows = [by_id[i] for i in ids if i in by_id]
    items = [BidRow.model_validate(b) for b in rows]
    if query.view == "rejected":
        why = _last_reasons(db, [b.id for b in rows])
        for item in items:
            item.decision_reason = why.get(item.id)
    return BidPage(items=items, total=total, page=query.page, page_size=query.page_size)


def _last_reasons(db: Session, ids: list[int]) -> dict[int, str]:
    """What was written at the last decision on each bid. Never a manager's reason about the price limits."""
    return dict(
        db.execute(
            select(AuditEvent.bid_id, AuditEvent.reason)
            .where(AuditEvent.bid_id.in_(ids), AuditEvent.reason.is_not(None))
            .where(AuditEvent.is_commercial.is_(False))
            .ext(distinct_on(AuditEvent.bid_id))
            .order_by(AuditEvent.bid_id, AuditEvent.id.desc())
        ).all()
    )


class Facets(BaseModel):
    state: list[str]
    ministry: list[str]
    has_mock: bool


@router.post("", status_code=201)
def add_bid(body: BidRecord, user: Worker, db: Db) -> BidDetail:
    """Add one bid by hand."""
    known = select(Bid.id).where(Bid.company_id == user.company_id, Bid.bid_number == body.bid_number)
    if db.scalar(known) is not None:
        raise Conflict(f"{body.bid_number} is already here.")
    bid, _ = apply_record(
        db, company_id=user.company_id, record=body, source=MANUAL_EDIT, actor=user, reason="Added by hand"
    )
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()
    return _detail(db, bid.id, user)


@router.get("/facets")
def facets(user: Viewer, db: Db) -> Facets:
    """Values to offer in the filter menus."""

    mine = and_(Bid.company_id == user.company_id, not_hidden())

    def values(column) -> list[str]:
        return list(db.scalars(select(column).where(mine, column.is_not(None)).distinct().order_by(column)))

    mock = db.scalar(select(Bid.id).where(mine, Bid.is_mock).limit(1))
    return Facets(state=values(Bid.state), ministry=values(Bid.ministry), has_mock=mock is not None)


class BulkIn(BaseModel):
    bid_ids: list[int] = Field(min_length=1, max_length=200)
    action: Literal["accept", "shortlist", "exclude", "restore", "assign_to_me", "set_priority"]
    reason: str | None = Field(None, max_length=2000)
    priority: Priority | None = None


class BulkOut(BaseModel):
    done: int
    skipped: list[str]


@router.post("/bulk")
def bulk(body: BulkIn, user: Worker, db: Db) -> BulkOut:
    """Apply one action to many bids. Bids that cannot take the action are reported, not forced."""
    bids = db.scalars(
        select(Bid)
        .where(Bid.company_id == user.company_id, Bid.id.in_(body.bid_ids))
        .order_by(Bid.id)
        .with_for_update()
    ).all()
    done, skipped = 0, []
    for bid in bids:
        try:
            if body.action == "accept":
                flow.accept(db, bid, user, body.reason)
            elif body.action == "assign_to_me":
                _assign(db, bid, user, user)
            elif body.action == "set_priority":
                _set_priority(db, bid, body.priority, user)
            else:
                workflow.transition(db, bid, body.action, user, body.reason)
            done += 1
        except AppError as exc:
            skipped.append(f"{bid.bid_number}: {exc.message}")
    ai_reader.plan(db)
    db.commit()
    return BulkOut(done=done, skipped=skipped)


def _record(db: Session, bid: Bid, actor: User, action: str, details: dict[str, Any]) -> None:
    audit.record(
        db, company_id=bid.company_id, actor_id=actor.id, action=action, bid_id=bid.id, details=details
    )


def _assign(db: Session, bid: Bid, owner: User | None, actor: User) -> None:
    new_id = owner.id if owner else None
    if bid.owner_id == new_id:
        return
    details = {"from": bid.owner_id, "to": new_id, "to_name": owner.name if owner else None}
    bid.owner_id = new_id
    _record(db, bid, actor, "bid.assigned", details)


def _set_priority(db: Session, bid: Bid, priority: str | None, actor: User) -> None:
    if bid.priority == priority:
        return
    details = {"from": bid.priority, "to": priority}
    bid.priority = priority
    _record(db, bid, actor, "bid.priority", details)


def _detail(db: Session, bid_id: int, user: User) -> BidDetail:
    bid = db.scalar(
        select(Bid)
        .options(joinedload(Bid.owner), joinedload(Bid.score))
        .where(Bid.id == bid_id, Bid.company_id == user.company_id)
        .execution_options(populate_existing=True)
    )
    if bid is None:
        raise NotFound("Bid not found.")
    documents = db.scalars(
        select(BidDocument).where(BidDocument.bid_id == bid.id).order_by(BidDocument.id.desc())
    ).all()
    versions = db.execute(
        select(BidVersion, User.name)
        .outerjoin(User, User.id == BidVersion.created_by)
        .where(BidVersion.bid_id == bid.id)
        .order_by(BidVersion.version_no.desc())
    ).all()
    put_away = bid.status in ("FILTERED_OUT", "REJECTED", "CANCELLED")
    return BidDetail(
        **{
            **BidRow.model_validate(bid).model_dump(),
            "decision_reason": _last_reasons(db, [bid.id]).get(bid.id) if put_away else None,
        },
        department=bid.department,
        emd_amount=bid.emd_amount,
        reverse_auction=bid.reverse_auction,
        published_at=bid.published_at,
        version_no=bid.version_no,
        created_at=bid.created_at,
        updated_at=bid.updated_at,
        actions=[ActionOut.model_validate(a) for a in workflow.available_actions(bid, user)],
        documents=[
            DocumentOut(
                file_id=d.file_id,
                filename=d.file.filename,
                size_bytes=d.file.size_bytes,
                sha256=d.file.sha256,
                created_at=d.created_at,
                removed_at=d.file.removed_at,
            )
            for d in documents
        ],
        versions=[
            VersionOut(
                version_no=v.version_no,
                changes={FIELD_LABELS.get(k, k): c for k, c in v.changes.items()},
                is_material=v.is_material,
                source=v.source,
                reason=v.reason,
                created_by=name,
                created_at=v.created_at,
            )
            for v, name in versions
        ],
    )


@router.get("/{bid_id}")
def get_bid(bid_id: int, user: Viewer, db: Db) -> BidDetail:
    return _detail(db, bid_id, user)


@router.get("/{bid_id}/activity")
def activity(bid_id: int, user: Viewer, db: Db) -> list[EventOut]:
    query = (
        select(AuditEvent)
        .options(joinedload(AuditEvent.actor))
        .where(AuditEvent.bid_id == bid_id, AuditEvent.company_id == user.company_id)
        .order_by(AuditEvent.id.desc())
        .limit(500)
    )
    if Permission.VIEW_COSTS not in permissions_for(user.roles):
        query = query.where(AuditEvent.is_commercial.is_(False))
    return [
        EventOut(
            action=e.action,
            actor=e.actor.name if e.actor else None,
            reason=e.reason,
            details=e.details,
            created_at=e.created_at,
        )
        for e in db.scalars(query)
    ]


class TransitionIn(BaseModel):
    action: str = Field(max_length=40)
    from_status: Status  # what the user was looking at; a mismatch means someone else moved the bid
    reason: str | None = Field(None, max_length=2000)


@router.post("/{bid_id}/transition")
def move_bid(bid_id: int, body: TransitionIn, user: Viewer, db: Db) -> BidDetail:
    # The workflow rule checks the exact permission for each action.
    rule = workflow.RULES.get(body.action)
    if rule and rule.form:
        raise Conflict("Record this in the step for it, so that its details are saved too.")
    bid = lock_bid(db, user.company_id, bid_id)
    workflow.transition(db, bid, body.action, user, body.reason, expected_status=body.from_status)
    db.commit()
    return _detail(db, bid_id, user)


class EditIn(BidFields):
    from_version: int
    reason: str = Field(min_length=3, max_length=2000)


@router.patch("/{bid_id}")
def edit_bid(bid_id: int, body: EditIn, user: Worker, db: Db) -> BidDetail:
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.version_no != body.from_version:
        raise workflow.Conflict("This bid changed while you were editing. Refresh and try again.")
    sent = {f: getattr(body, f) for f in body.model_fields_set if f in BidFields.model_fields}
    record = BidRecord(bid_number=bid.bid_number, **sent)
    apply_record(
        db, company_id=user.company_id, record=record, source=MANUAL_EDIT, actor=user, reason=body.reason
    )
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()
    return _detail(db, bid_id, user)


class AssignIn(BaseModel):
    owner_id: int | None


@router.put("/{bid_id}/owner")
def set_owner(bid_id: int, body: AssignIn, user: Worker, db: Db) -> BidDetail:
    bid = lock_bid(db, user.company_id, bid_id)
    owner = None
    if body.owner_id is not None:
        owner = db.scalar(
            select(User).where(User.id == body.owner_id, User.company_id == user.company_id, User.is_active)
        )
        if owner is None or Permission.WORK_BIDS not in permissions_for(owner.roles):
            raise AppError("Choose an active executive or manager.")
    _assign(db, bid, owner, user)
    db.commit()
    return _detail(db, bid_id, user)


class PriorityIn(BaseModel):
    priority: Priority | None


@router.put("/{bid_id}/priority")
def set_priority(bid_id: int, body: PriorityIn, user: Worker, db: Db) -> BidDetail:
    bid = lock_bid(db, user.company_id, bid_id)
    _set_priority(db, bid, body.priority, user)
    db.commit()
    return _detail(db, bid_id, user)


@router.get("/{bid_id}/documents/{file_id}/link")
def document_link(bid_id: int, file_id: int, user: Viewer, db: Db) -> dict[str, str]:
    document = db.scalar(
        select(BidDocument).where(
            BidDocument.bid_id == bid_id,
            BidDocument.file_id == file_id,
            BidDocument.company_id == user.company_id,
        )
    )
    if document is None:
        raise NotFound("File not found.")
    if document.file.removed_at:
        raise NotFound(GONE)
    return {"url": get_storage().link(document.file)}


class FactValue(BaseModel):
    source: str
    value: Any
    # Only for values read from the PDF. checked = the quote was found in the PDF's own text.
    page: int | None = None
    quote: str | None = None
    checked: bool | None = None
    file_id: int | None = None  # empty when the PDF was removed after reading


class Fact(BaseModel):
    key: str
    section: str
    label: str
    kind: str
    values: list[FactValue]  # the first one is in use, if in_use is true
    in_use: bool
    on_bid: bool  # a main field of the bid, changed with Edit details
    differs: bool


class SourceDetailsOut(BaseModel):
    document_read_at: datetime | None  # null = the bid document has not been read yet
    document_url: str | None
    facts: list[Fact]
    more: list[dict[str, Any]] | None  # every other row of the bid PDF: label, value, page
    terms: list[dict[str, Any]] | None
    links: list[dict[str, Any]] | None
    boq: list[dict[str, Any]] | None
    boq_error: str | None
    results: dict[str, Any] | None


def _own_bid(db: Session, bid_id: int, user: User) -> Bid:
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    return bid


@router.get("/{bid_id}/source-details")
def source_details(bid_id: int, user: Viewer, db: Db) -> SourceDetailsOut:
    bid = _own_bid(db, bid_id, user)
    rows = list(db.scalars(select(BidSourceDetails).where(BidSourceDetails.bid_id == bid.id)))
    by_source = {r.source: r for r in rows}
    old, pdf = by_source.get(APIFY) or by_source.get(TENDER_IQ), by_source.get(PDF)
    # What we read from the PDF ourselves replaces the lists fetched earlier.
    data = {**(old.data if old else {}), **(pdf.data if pdf else {})}
    read_at = [r.details_at for r in (pdf, old) if r and r.details_at]
    read_by_ocr = BidSourceDetails(source=OCR, data=file_texts.bid_facts(db, bid.id))  # never saved
    facts = compare(bid, [*rows, read_by_ocr])
    values = [v for f in facts for v in f["values"]]
    gone = removed_files(db, (v.get("file_id") for v in values))
    for value in values:
        if value.get("file_id") in gone:
            value["file_id"] = None
    return SourceDetailsOut(
        document_read_at=read_at[0] if read_at else None,
        document_url=data.get("document_url"),
        facts=[Fact(**f, on_bid=FACTS[f["key"]][3] is not None) for f in facts],
        more=data.get("more"),
        terms=data.get("terms"),
        links=data.get("links"),
        boq=data.get("boq"),
        boq_error=data.get("boq_error") if not (pdf and pdf.data.get("boq")) else None,
        results=data.get("results"),
    )
