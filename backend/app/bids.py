"""Creating and changing bids. Every source (upload, mock, API, manual edit) uses `apply_record`."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import audit
from app.alerts import Kind, notify
from app.errors import NotFound
from app.models import Bid, BidDocument, BidVersion, DataSource, StoredFile, User
from app.workflow import APPROVED, CAN_BE_MISSED, IN_PROGRESS, transition

# Assumed from published GeM bid documents, e.g. GEM/2026/B/1234567. GEM/MOCK/... is our own test data.
BID_NUMBER = re.compile(r"GEM/(?:20\d\d|MOCK)/[A-Z]{1,3}/\d{4,10}")
MANUAL_EDIT = "manual_edit"


def _clean_text(value: Any) -> Any:
    if isinstance(value, str):
        # Control characters (including NUL, which PostgreSQL rejects) carry no meaning here.
        value = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
        return re.sub(r" {2,}", " ", value).strip() or None
    return value


def _clean_bid_number(value: Any) -> Any:
    return re.sub(r"\s+", "", value).upper() if isinstance(value, str) else value


Text = Annotated[Annotated[str, Field(max_length=2000)] | None, BeforeValidator(_clean_text)]
ShortText = Annotated[Annotated[str, Field(max_length=80)] | None, BeforeValidator(_clean_text)]
Money = Annotated[Decimal | None, Field(ge=0, max_digits=18, decimal_places=2)]


class BidFields(BaseModel):
    """What we know about a bid. None always means "unknown", never "no"."""

    model_config = ConfigDict(extra="forbid")

    title: Text = None
    category: Text = None
    ministry: Text = None
    department: Text = None
    organisation: Text = None
    state: ShortText = None
    city: ShortText = None
    quantity: Annotated[Decimal | None, Field(gt=0, max_digits=18, decimal_places=3)] = None
    estimated_value: Money = None
    emd_amount: Money = None
    bid_type: Literal["product", "service", "boq"] | None = None
    reverse_auction: bool | None = None
    published_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None


class BidRecord(BidFields):
    bid_number: Annotated[str, BeforeValidator(_clean_bid_number), Field(pattern=f"^{BID_NUMBER.pattern}$")]


FIELDS = tuple(BidFields.model_fields)
MATERIAL = {"quantity", "estimated_value", "emd_amount", "category", "bid_type", "reverse_auction"}

FIELD_LABELS = {
    "title": "Item",
    "category": "Category",
    "ministry": "Ministry",
    "department": "Department",
    "organisation": "Organisation",
    "state": "State",
    "city": "City",
    "quantity": "Quantity",
    "estimated_value": "Estimated value",
    "emd_amount": "EMD",
    "bid_type": "Bid type",
    "reverse_auction": "Reverse auction",
    "published_at": "Published",
    "closes_at": "Closing time",
}


def canonical(value: Any) -> Any:
    """A JSON-safe form in which equal values compare equal (500 == 500.000, IST == UTC)."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value


def is_material_change(field: str, old: Any, new: Any) -> bool:
    """Changing a known term is material. Learning an unknown one, or extending a deadline, is not."""
    if old is None:
        return False
    if field == "closes_at":
        return new is None or new < old
    return field in MATERIAL


def lock_bid(db: Session, company_id: int, bid_id: int) -> Bid:
    # Read again after waiting: an object this session already holds is not refreshed by itself.
    query = select(Bid).where(Bid.id == bid_id, Bid.company_id == company_id).with_for_update()
    bid = db.scalar(query.execution_options(populate_existing=True))
    if bid is None:
        raise NotFound("Bid not found.")
    return bid


Outcome = Literal["created", "updated", "unchanged"]


def apply_record(
    db: Session,
    *,
    company_id: int,
    record: BidRecord,
    source: str,
    actor: User | None = None,
    is_mock: bool = False,
    reason: str | None = None,
) -> tuple[Bid, Outcome]:
    """Create the bid, or apply what this source has changed. Safe to repeat. The caller commits."""
    values = {f: getattr(record, f) for f in FIELDS}
    find = (
        select(Bid)
        .where(Bid.company_id == company_id, Bid.bid_number == record.bid_number)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    bid = db.scalar(find)
    if bid is None:
        new_id = db.scalar(
            insert(Bid)
            .values(
                company_id=company_id,
                bid_number=record.bid_number,
                is_mock=is_mock,
                source_values={source: {f: canonical(v) for f, v in values.items() if v is not None}},
                **values,
            )
            .on_conflict_do_nothing(index_elements=["company_id", "bid_number"])
            .returning(Bid.id)
        )
        bid = db.scalars(find).one()
        if new_id is not None:
            _add_version(db, bid, {}, False, source, actor, reason)
            return bid, "created"

    if source == MANUAL_EDIT:
        # A person sees the current values, so what they enter (including a blank) is what they mean.
        incoming = {f: values[f] for f in record.model_fields_set if f in values}
    else:
        seen = bid.source_values.get(source, {})
        incoming = {f: v for f, v in values.items() if v is not None and seen.get(f) != canonical(v)}
        if incoming:
            seen = {**seen, **{f: canonical(v) for f, v in incoming.items()}}
            bid.source_values = {**bid.source_values, source: seen}

    changed = {f: v for f, v in incoming.items() if canonical(getattr(bid, f)) != canonical(v)}
    if not changed:
        return bid, "unchanged"

    material = any(is_material_change(f, getattr(bid, f), v) for f, v in changed.items())
    diff = {f: {"old": canonical(getattr(bid, f)), "new": canonical(v)} for f, v in changed.items()}
    for field, value in changed.items():
        setattr(bid, field, value)
    bid.version_no += 1
    _add_version(db, bid, diff, material, source, actor, reason)
    audit.record(
        db,
        company_id=company_id,
        actor_id=actor.id if actor else None,
        action="bid.changed",
        bid_id=bid.id,
        reason=reason,
        details={"version": bid.version_no, "changes": diff, "material": material, "source": source},
    )

    if bid.status in IN_PROGRESS:
        needs_approval = material and bid.status in APPROVED
        if material:
            bid.changed_since_approval = True
        if needs_approval:
            transition(db, bid, "material_change", None, f"Terms changed in version {bid.version_no}.")
        _alert_owner(db, bid, diff, needs_approval, actor)
    return bid, "updated"


def _add_version(
    db: Session,
    bid: Bid,
    changes: dict[str, Any],
    material: bool,
    source: str,
    actor: User | None,
    reason: str | None,
) -> None:
    db.add(
        BidVersion(
            company_id=bid.company_id,
            bid_id=bid.id,
            version_no=bid.version_no,
            data={f: canonical(getattr(bid, f)) for f in FIELDS},
            changes=changes,
            is_material=material,
            source=source,
            reason=reason,
            created_by=actor.id if actor else None,
        )
    )


def _alert_owner(
    db: Session, bid: Bid, diff: dict[str, Any], needs_approval: bool, actor: User | None
) -> None:
    if bid.owner_id is None or (actor and actor.id == bid.owner_id and not needs_approval):
        return
    what = ", ".join(FIELD_LABELS[f].lower() for f in diff)
    message = f"{bid.bid_number} changed: {what}."
    if needs_approval:
        message += " It needs manager approval again."
    notify(db, bid.company_id, [bid.owner_id], Kind.CHANGE, message, bid=bid)


def attach_document(db: Session, bid: Bid, file: StoredFile) -> bool:
    """Link an original file to a bid. Returns False if it was already attached."""
    result = db.execute(
        insert(BidDocument)
        .values(company_id=bid.company_id, bid_id=bid.id, file_id=file.id)
        .on_conflict_do_nothing()
        .returning(BidDocument.id)
    )
    return result.first() is not None


def not_hidden() -> ColumnElement[bool]:
    """Mock bids are kept but shown nowhere while the mock source is turned off in Settings."""
    off = select(DataSource.company_id).where(DataSource.kind == "mock", DataSource.enabled.is_(False))
    return or_(Bid.is_mock.is_(False), Bid.company_id.not_in(off))


def mark_missed_bids(db: Session, now: datetime) -> int:
    """Move bids we were working on, but did not submit before the deadline, to MISSED."""
    bids = db.scalars(
        select(Bid)
        .where(Bid.status.in_(CAN_BE_MISSED), Bid.closes_at <= now - timedelta(seconds=1), not_hidden())
        .with_for_update(skip_locked=True)
    ).all()
    for bid in bids:
        transition(db, bid, "miss", None, "The deadline passed before a submission was recorded.")
        if bid.owner_id:
            notify(
                db,
                bid.company_id,
                [bid.owner_id],
                Kind.DEADLINE,
                f"{bid.bid_number} passed its deadline without a recorded submission.",
                bid=bid,
            )
    db.commit()
    return len(bids)
