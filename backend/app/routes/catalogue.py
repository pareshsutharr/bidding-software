"""Our product catalogue, and the product a person confirms for each item of a bid."""

import csv
import io
import re
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import audit
from app.bids import lock_bid
from app.catalogue import (
    Result,
    bid_facts,
    compare,
    fingerprint,
    item_changed,
    line_state,
    lines_of,
    suggest,
)
from app.db import get_db, utcnow
from app.details import PDF
from app.errors import AppError, Conflict, NotFound
from app.models import Bid, BidLine, BidSourceDetails, CatalogueCost, CatalogueItem, User
from app.permissions import Permission, permissions_for
from app.routes.documents import read_upload, uploaded
from app.routes.uploads import CSV, detect_type  # noqa: I001
from app.routes.uploads import PDF as PDF_FILE
from app.security import require
from app.sources.manual import UnreadableFile, csv_rows, parse_number, xlsx_rows

router = APIRouter(prefix="/api", tags=["catalogue"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Coster = Annotated[User, Depends(require(Permission.VIEW_COSTS))]
Db = Annotated[Session, Depends(get_db)]
MAX_ROWS = 10_000
MAX_LINES = 300
CAN_MATCH = ("SHORTLISTED", "GO_PENDING", "PREPARING", "RATE_PENDING")
Gst = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)]


def tidy(value: Any) -> Any:
    return (" ".join(value.split()) or None) if isinstance(value, str) else value


class Spec(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=500)

    _tidy = field_validator("*", mode="before")(tidy)


_MONEY = re.compile(
    r"\b(costs?|costing|prices?|pricing|purchases?|buying|margin|mark ?up|profit|landed|landing|dealer"
    r"|distributor|discount|mrp|nlc|rs|inr)\b|₹|^rates?$"
    r"|\b(floor|ceiling|lowest|highest|min|minimum|max|maximum|net|nett|basic|our|unit)"
    r" rates?\b"
)


def about_money(name: str) -> bool:
    """Product details are shown to everyone, so a price must not be kept as one."""
    return bool(_MONEY.search(re.sub(r"[^a-z₹]+", " ", name.casefold()).strip()))


class ItemIn(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=2, max_length=300)
    category: str | None = Field(None, max_length=200)
    brand: str | None = Field(None, max_length=120)
    model: str | None = Field(None, max_length=120)
    gem_id: str | None = Field(None, max_length=120)
    unit: str | None = Field(None, max_length=30)
    gst_percent: Gst | None = None
    specs: list[Spec] = Field(default_factory=list, max_length=100)

    _tidy = field_validator("code", "name", "category", "brand", "model", "gem_id", "unit", mode="before")(
        tidy
    )

    @field_validator("specs")
    @classmethod
    def _no_prices(cls, specs: list[Spec]) -> list[Spec]:
        if bad := [s.name for s in specs if about_money(s.name)]:
            raise ValueError(f"'{bad[0]}' looks like a price. Everyone sees specifications, so leave it out")
        return specs


class ItemOut(ItemIn):
    model_config = {"from_attributes": True}
    id: int
    updated_at: datetime


class ItemPage(BaseModel):
    items: list[ItemOut]
    total: int
    in_catalogue: int


def _search(user: User, q: str) -> list[Any]:
    where = [CatalogueItem.company_id == user.company_id, CatalogueItem.archived_at.is_(None)]
    for word in q.split()[:10]:
        text = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
        fields = ("code", "name", "category", "brand", "model", "gem_id")
        where.append(or_(*(getattr(CatalogueItem, f).ilike(text) for f in fields)))
    return where


@router.get("/catalogue")
def list_items(
    user: Viewer,
    db: Db,
    q: Annotated[str, Query(max_length=200)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ItemPage:
    where = _search(user, q)
    rows = db.scalars(
        select(CatalogueItem)
        .where(*where)
        .order_by(CatalogueItem.name, CatalogueItem.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    count = select(func.count()).select_from(CatalogueItem)
    return ItemPage(
        items=[ItemOut.model_validate(r) for r in rows],
        total=db.scalar(count.where(*where)) or 0,
        in_catalogue=db.scalar(count.where(*_search(user, ""))) or 0,
    )


def _item(db: Session, user: User, item_id: int, lock: bool = False) -> CatalogueItem:
    query = select(CatalogueItem).where(
        CatalogueItem.id == item_id,
        CatalogueItem.company_id == user.company_id,
        CatalogueItem.archived_at.is_(None),
    )
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise NotFound("This product is no longer in the catalogue.")
    return item


def _by_code(db: Session, user: User, code: str) -> CatalogueItem | None:
    return db.scalar(
        select(CatalogueItem).where(CatalogueItem.company_id == user.company_id, CatalogueItem.code == code)
    )


def _log(db: Session, user: User, action: str, bid_id: int | None = None, **details: Any) -> None:
    audit.record(
        db, company_id=user.company_id, actor_id=user.id, action=action, bid_id=bid_id, details=details
    )


def _save(db: Session, user: User, item: CatalogueItem | None, values: dict[str, Any]) -> str:
    """created | updated | unchanged. A product removed earlier comes back when its code is used again."""
    if item is None:
        db.add(CatalogueItem(company_id=user.company_id, created_by=user.id, **values))
        db.flush()
        return "created"
    before = fingerprint(item)
    changed = {k for k, v in values.items() if getattr(item, k) != v}
    back = item.archived_at is not None
    if not changed and not back:
        return "unchanged"
    for key in changed:
        setattr(item, key, values[key])
    item.archived_at = None
    db.flush()
    if fingerprint(item) != before or back:
        item_changed(db, item.id)
    return "created" if back else "updated"


@router.post("/catalogue", status_code=201)
def add_item(body: ItemIn, user: Worker, db: Db) -> ItemOut:
    old = _by_code(db, user, body.code)
    if old and old.archived_at is None:
        raise Conflict(f"The code {body.code} is already used by '{old.name}'.")
    _save(db, user, old, body.model_dump())
    _log(db, user, "catalogue.added", code=body.code, name=body.name)
    db.commit()
    return ItemOut.model_validate(_by_code(db, user, body.code))


@router.put("/catalogue/{item_id}")
def update_item(item_id: int, body: ItemIn, user: Worker, db: Db) -> ItemOut:
    item = _item(db, user, item_id, lock=True)
    other = _by_code(db, user, body.code)
    if other and other.id != item.id:
        raise Conflict(f"The code {body.code} is already used by another product.")
    if _save(db, user, item, body.model_dump()) != "unchanged":
        _log(db, user, "catalogue.changed", code=item.code, name=item.name)
    db.commit()
    db.refresh(item)
    return ItemOut.model_validate(item)


@router.delete("/catalogue/{item_id}", status_code=204)
def remove_item(item_id: int, user: Worker, db: Db) -> None:
    item = _item(db, user, item_id, lock=True)
    item.archived_at = utcnow()
    item_changed(db, item.id)
    _log(db, user, "catalogue.removed", code=item.code, name=item.name)
    db.commit()


# --- purchase prices: only for people who may see costs --------------------------------------------


@router.get("/catalogue-costs")
def item_costs(user: Coster, db: Db) -> dict[int, Decimal]:
    rows = db.execute(
        select(CatalogueCost.item_id, CatalogueCost.purchase).where(
            CatalogueCost.company_id == user.company_id
        )
    )
    return {item_id: price for item_id, price in rows}


class PurchaseIn(BaseModel):
    purchase: Money | None


def _set_cost(db: Session, user: User, item: CatalogueItem, price: Decimal | None) -> bool:
    row = db.get(CatalogueCost, item.id)
    if (row.purchase if row else None) == price:
        return False
    if price is None:
        db.delete(row)
    elif row:
        row.purchase, row.updated_by = price, user.id
    else:
        db.add(CatalogueCost(item_id=item.id, company_id=user.company_id, purchase=price, updated_by=user.id))
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action="catalogue.cost",
        details={"code": item.code, "name": item.name, "purchase": str(price) if price is not None else None},
        is_commercial=True,
    )
    return True


@router.put("/catalogue/{item_id}/cost", status_code=204)
def set_item_cost(item_id: int, body: PurchaseIn, user: Coster, db: Db) -> None:
    _set_cost(db, user, _item(db, user, item_id, lock=True), body.purchase)
    db.commit()


# --- import ----------------------------------------------------------------------------------------

_COLUMNS = {
    "code": ("code", "itemcode", "productcode", "sku"),
    "name": ("name", "item", "product", "itemname", "productname"),
    "category": ("category", "gemcategory"),
    "brand": ("brand", "make"),
    "model": ("model", "modelno", "modelnumber"),
    "gem_id": ("gemcatalogueid", "gemcatalogid", "gemproductid", "gemid", "catalogueid"),
    "unit": ("unit", "uom"),
    "gst_percent": ("gst", "gstpercent", "gstrate"),
    "specs": ("specifications", "specs", "specification"),
    "purchase": ("purchaseprice", "purchasecost", "costprice", "cost", "purchase"),
}
_ALIASES = {alias: field for field, aliases in _COLUMNS.items() for alias in aliases}
TEMPLATE = [
    "Code", "Name", "Category", "Brand", "Model", "GeM catalogue ID", "Unit", "GST %", "Specifications",
]  # fmt: skip


@router.get("/catalogue-template.csv")
def catalogue_template(user: Worker) -> Response:
    return csv_file("catalogue-template.csv", TEMPLATE)


def csv_file(name: str, headings: list[str]) -> Response:
    out = io.StringIO()
    csv.writer(out).writerow(headings)
    return Response(
        out.getvalue().encode("utf-8-sig"),
        media_type=CSV,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def table_rows(file: UploadFile) -> Iterable[list[Any]]:
    """The rows of a CSV or Excel file, headings first."""
    filename, data = read_upload(file)
    content_type, _ = detect_type(filename, io.BytesIO(data))
    if content_type == PDF_FILE:
        raise AppError("Choose a CSV or Excel (.xlsx) file.")
    return csv_rows(data) if content_type == CSV else xlsx_rows(data)


def problem(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def text_of(value: Any) -> str:
    if isinstance(value, float):
        value = int(value) if value.is_integer() else Decimal(repr(value))
    return " ".join(str(value).split()) if value is not None else ""


def _specs(text: str) -> list[dict[str, str]]:
    found = []
    for part in re.split(r"[;\n]", text):
        if not part.strip():
            continue
        name, mark, value = part.partition(":")
        if not mark or not name.strip() or not value.strip():
            raise AppError(f"'{part.strip()[:60]}' in Specifications is not written as Name: value")
        found.append({"name": " ".join(name.split()), "value": " ".join(value.split())})
    return found


class ImportResult(BaseModel):
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    errors: list[str] = Field(default_factory=list)
    prices_ignored: bool = False  # the file had purchase prices, but this person may not see costs


@router.post("/catalogue/import")
async def import_catalogue(request: Request, user: Worker, db: Db) -> ImportResult:
    """Add or update products by code. A column with any other heading is read as a specification."""

    def load(file: UploadFile) -> ImportResult:
        rows = iter(table_rows(file))
        heads = [text_of(h) for h in next(rows, [])]
        columns = [_ALIASES.get(re.sub(r"[^a-z]", "", h.casefold())) for h in heads]
        known = [c for c in columns if c]
        for needed in ("code", "name"):
            if needed not in known:
                raise UnreadableFile(f"No '{needed.capitalize()}' column was found in the first row.")
        if twice := {c for c in known if known.count(c) > 1}:
            raise UnreadableFile(f"More than one column was read as: {', '.join(sorted(twice))}.")
        spec_columns = [i for i, (h, c) in enumerate(zip(heads, columns, strict=True)) if h and not c]
        if bad := [heads[i] for i in spec_columns if about_money(heads[i])]:
            raise UnreadableFile(
                f"The column '{bad[0]}' looks like a price, and everyone would see it as a specification. "
                "Rename it to 'Purchase price' if it is what you pay, or remove it. Nothing was imported."
            )
        has_specs = "specs" in known or bool(spec_columns)
        may_cost = Permission.VIEW_COSTS in permissions_for(user.roles)
        result = ImportResult(prices_ignored="purchase" in known and not may_cost)
        seen: set[str] = set()
        for number, row in enumerate(rows, 2):
            if all(not text_of(v) for v in row):
                continue
            if number > MAX_ROWS + 1:
                raise UnreadableFile(f"The file has more than {MAX_ROWS:,} rows. Split it and try again.")
            cells = {c: v for c, v in zip(columns, row, strict=False) if c}
            try:
                values = {c: text_of(v) for c, v in cells.items() if c not in ("specs", "purchase")}
                if gst := values.get("gst_percent"):
                    values["gst_percent"] = gst.rstrip("% ")
                    if re.fullmatch(r"0?\.\d+", values["gst_percent"]) and "%" not in gst:
                        raise AppError(f"GST {gst} looks like a fraction. Write 18 for 18%")
                else:
                    values.pop("gst_percent", None)
                specs = _specs(str(cells.get("specs") or ""))
                specs += [
                    {"name": heads[i], "value": text_of(row[i])}
                    for i in spec_columns
                    if i < len(row) and text_of(row[i])
                ]
                item = ItemIn(**values, specs=specs)
                if item.code in seen:
                    raise AppError(f"The code {item.code} is in this file more than once")
                seen.add(item.code)
                price = None
                if may_cost and text_of(cells.get("purchase")):
                    price = PurchaseIn(purchase=parse_number(cells["purchase"])).purchase
            except AppError as exc:
                result.failed += 1
                result.errors.append(f"Row {number}: {exc.message}")
                continue
            except ValidationError as exc:
                result.failed += 1
                result.errors.append(f"Row {number}: {problem(exc)}")
                continue
            # Only columns in the file are changed, so a short list cannot blank the rest.
            given = {k: v for k, v in item.model_dump().items() if k in values}
            old = _by_code(db, user, item.code)
            if has_specs or old is None:
                given["specs"] = [s.model_dump() for s in item.specs]
            outcome = _save(db, user, old, given)
            if price is not None and _set_cost(db, user, _by_code(db, user, item.code), price):
                outcome = "updated" if outcome == "unchanged" else outcome
            setattr(result, outcome, getattr(result, outcome) + 1)
        counts = result.model_dump(include={"created", "updated", "unchanged", "failed"})
        _log(db, user, "catalogue.imported", **counts)
        db.commit()
        result.errors = result.errors[:50]
        return result

    async with uploaded(request) as files:
        return await run_in_threadpool(load, files[0])


# --- the items of a bid ----------------------------------------------------------------------------


class Compared(BaseModel):
    name: str
    required: str
    offered: str | None
    result: Result
    why: str
    suggested: Result | None = None  # what the rules said, when a person chose differently


class LineOut(BaseModel):
    id: int
    title: str
    description: str | None
    quantity: Decimal | None
    unit: str | None
    specs: list[Spec]
    source: str
    gst_percent: Decimal | None
    state: str  # open | changed | confirmed
    item: ItemOut | None
    comparison: list[Compared] | None
    note: str | None
    confirmed_by: str | None
    confirmed_at: datetime | None


class LinesOut(BaseModel):
    lines: list[LineOut]
    editable: bool
    ready: bool  # a person has said the catalogue match is complete
    pdf_items: int
    warnings: list[str]


def _pdf_items(db: Session, bid_id: int) -> list[dict[str, Any]]:
    data = db.scalar(
        select(BidSourceDetails.data).where(BidSourceDetails.bid_id == bid_id, BidSourceDetails.source == PDF)
    )
    return (data or {}).get("boq") or []


def _bid(db: Session, user: User, bid_id: int) -> Bid:
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    return bid


def _lines_out(db: Session, bid: Bid) -> LinesOut:
    lines, pdf = lines_of(db, bid.id), _pdf_items(db, bid.id)
    names = dict(
        db.execute(select(User.id, User.name).where(User.id.in_({ln.confirmed_by for ln in lines}))).all()
    )
    warnings = []
    known = [ln.quantity for ln in lines if ln.quantity is not None]
    if lines and len(known) == len(lines) and bid.quantity is not None and sum(known) != bid.quantity:
        warnings.append(
            f"The items add up to {sum(known).normalize():f}, but the bid's quantity is "
            f"{bid.quantity.normalize():f}. Check them against the PDF."
        )
    from_pdf = sum(ln.source == "pdf" for ln in lines)
    if from_pdf and pdf and from_pdf != len(pdf):
        warnings.append(f"The PDF lists {len(pdf)} items, but {from_pdf} of them are here.")
    return LinesOut(
        lines=[
            LineOut(
                **{
                    k: getattr(ln, k)
                    for k in ("id", "title", "description", "quantity", "unit", "specs", "source")
                },
                gst_percent=ln.gst_percent,
                state=line_state(ln),
                item=ItemOut.model_validate(ln.item) if ln.item else None,
                comparison=ln.comparison,
                note=ln.note,
                confirmed_by=names.get(ln.confirmed_by),
                confirmed_at=ln.confirmed_at,
            )
            for ln in lines
        ],
        editable=bid.status in CAN_MATCH,
        ready=bid.catalogue_ready_at is not None,
        pdf_items=len(pdf),
        warnings=warnings,
    )


@router.get("/bids/{bid_id}/lines")
def bid_lines(bid_id: int, user: Viewer, db: Db) -> LinesOut:
    return _lines_out(db, _bid(db, user, bid_id))


def _lock(db: Session, user: User, bid_id: int) -> Bid:
    bid = lock_bid(db, user.company_id, bid_id)
    if bid.status not in CAN_MATCH:
        if bid.status == "NEW":
            raise Conflict("Shortlist this bid first.")
        raise Conflict("The items cannot be changed at this stage. A manager can send the bid back.")
    return bid


def _changed(bid: Bid) -> None:
    bid.catalogue_ready_at = None


class StartIn(BaseModel):
    from_: Literal["pdf", "tender"] = Field(alias="from")


@router.post("/bids/{bid_id}/lines/start", status_code=201)
def start_lines(bid_id: int, body: StartIn, user: Worker, db: Db) -> LinesOut:
    """Fill an empty list from what the reader found in the PDF, or with the bid's own item."""
    bid = _lock(db, user, bid_id)
    if lines_of(db, bid.id):
        raise Conflict("This bid already has a list of items.")
    if body.from_ == "tender":
        if not bid.title:
            raise Conflict("The bid's item is not known yet. Add it by hand.")
        rows = [{"title": bid.title, "quantity": bid.quantity}]
    else:
        rows = _pdf_items(db, bid.id)[:MAX_LINES]
        if not rows:
            raise Conflict("No items were found in the PDF. Add them by hand.")
    for row in rows:
        quantity = None
        try:  # what the reader wrote is only text until it proves to be a number
            quantity = LineIn(title="ok", quantity=parse_number(row.get("quantity"))).quantity
        except ValidationError:
            pass
        title = row.get("title") or row.get("description") or "Item not named"
        db.add(
            BidLine(
                company_id=bid.company_id,
                bid_id=bid.id,
                title=title[:500],
                description=row.get("description") if row.get("title") else None,
                quantity=quantity,
                unit=(row.get("unit") or "")[:60] or None,
                specs=[s for s in row.get("specs") or [] if s.get("name") and s.get("value")][:100],
                source="pdf" if body.from_ == "pdf" else "manual",
            )
        )
    _changed(bid)
    _log(db, user, "line.started", bid.id, items=len(rows), source=body.from_)
    db.commit()
    return _lines_out(db, bid)


class LineIn(BaseModel):
    title: str = Field(min_length=2, max_length=500)
    description: str | None = Field(None, max_length=4000)
    quantity: Quantity | None = None
    unit: str | None = Field(None, max_length=60)
    specs: list[Spec] = Field(default_factory=list, max_length=100)

    _tidy = field_validator("title", "unit", mode="before")(tidy)


@router.post("/bids/{bid_id}/lines", status_code=201)
def add_line(bid_id: int, body: LineIn, user: Worker, db: Db) -> LinesOut:
    bid = _lock(db, user, bid_id)
    if len(lines_of(db, bid.id)) >= MAX_LINES:
        raise AppError(f"A bid can have at most {MAX_LINES} items.")
    db.add(BidLine(company_id=bid.company_id, bid_id=bid.id, source="manual", **body.model_dump()))
    _changed(bid)
    _log(db, user, "line.added", bid.id, title=body.title)
    db.commit()
    return _lines_out(db, bid)


def _line(db: Session, user: User, line_id: int, lock: bool = True) -> tuple[BidLine, Bid]:
    line = db.scalar(select(BidLine).where(BidLine.id == line_id, BidLine.company_id == user.company_id))
    if line is None:
        raise NotFound("Item not found.")
    bid = _lock(db, user, line.bid_id) if lock else _bid(db, user, line.bid_id)
    db.refresh(line)
    return line, bid


def _unconfirm(line: BidLine) -> None:
    line.confirmed_at = line.confirmed_by = line.item_fingerprint = None


@router.put("/lines/{line_id}")
def update_line(line_id: int, body: LineIn, user: Worker, db: Db) -> LinesOut:
    line, bid = _line(db, user, line_id)
    changes = {
        k: {"old": str(getattr(line, k)), "new": str(v)}
        for k, v in body.model_dump().items()
        if getattr(line, k) != v
    }
    for key, value in body.model_dump().items():
        setattr(line, key, value)
    if changes:
        _unconfirm(line)
        _changed(bid)
        _log(db, user, "line.changed", bid.id, title=line.title, changes=changes)
    db.commit()
    return _lines_out(db, bid)


@router.delete("/lines/{line_id}")
def delete_line(line_id: int, user: Worker, db: Db) -> LinesOut:
    line, bid = _line(db, user, line_id)
    _changed(bid)
    _log(db, user, "line.removed", bid.id, title=line.title)
    db.delete(line)
    db.commit()
    return _lines_out(db, bid)


# --- choosing the product --------------------------------------------------------------------------


class Suggestion(BaseModel):
    item: ItemOut
    why: str


@router.get("/lines/{line_id}/suggestions")
def suggestions(line_id: int, user: Viewer, db: Db) -> list[Suggestion]:
    line, _ = _line(db, user, line_id, lock=False)
    items = db.scalars(select(CatalogueItem).where(*_search(user, "")))
    return [Suggestion(item=ItemOut.model_validate(i), why=why) for i, why in suggest(line, items)]


class ComparisonOut(BaseModel):
    item: ItemOut
    fingerprint: str  # sent back when confirming, to prove which version of the product was looked at
    rows: list[Compared]


def _brand_asked(db: Session, bid: Bid) -> str | None:
    brand = bid_facts(db, bid.id).get("brand_required")
    return brand if isinstance(brand, str) and brand.casefold() not in ("no", "none", "any") else None


@router.get("/lines/{line_id}/compare/{item_id}")
def compare_line(line_id: int, item_id: int, user: Viewer, db: Db) -> ComparisonOut:
    line, bid = _line(db, user, line_id, lock=False)
    item = _item(db, user, item_id)
    return ComparisonOut(
        item=ItemOut.model_validate(item),
        fingerprint=fingerprint(item),
        rows=compare(line, item, _brand_asked(db, bid)),
    )


class ConfirmIn(BaseModel):
    item_id: int
    fingerprint: str
    quantity: Quantity  # typed or accepted by the person, never taken from the PDF unseen
    gst_percent: Gst | None = None
    results: list[Result] = Field(max_length=101)  # one for each point, in the order they were shown
    note: str | None = Field(None, max_length=2000)

    _tidy = field_validator("note", mode="before")(tidy)


@router.post("/lines/{line_id}/confirm")
def confirm_line(line_id: int, body: ConfirmIn, user: Worker, db: Db) -> LinesOut:
    """A person says this product answers this item. Differences are kept and shown, never hidden."""
    line, bid = _line(db, user, line_id)
    item = _item(db, user, body.item_id, lock=True)
    rows = compare(line, item, _brand_asked(db, bid))
    if fingerprint(item) != body.fingerprint or len(rows) != len(body.results):
        raise Conflict("The product or the item was changed while you were looking. Compare them again.")
    for row, chosen in zip(rows, body.results, strict=True):
        if chosen != row["result"]:
            row["suggested"], row["result"] = row["result"], chosen
    differences = [r["name"] for r in rows if r["result"] in ("deviates", "unknown")]
    if differences and not body.note:
        raise AppError(f"Write why this is acceptable: {', '.join(differences[:5])}.")
    line.item_id, line.item_fingerprint = item.id, body.fingerprint
    line.quantity, line.comparison, line.note = body.quantity, rows, body.note
    line.gst_percent = body.gst_percent if body.gst_percent is not None else item.gst_percent
    line.confirmed_by, line.confirmed_at = user.id, utcnow()
    _changed(bid)
    _log(
        db, user, "line.confirmed", bid.id,
        title=line.title, product=item.name, code=item.code, differences=differences, note=body.note,
    )  # fmt: skip
    db.commit()
    db.refresh(line)
    return _lines_out(db, bid)


@router.post("/bids/{bid_id}/catalogue/complete")
def complete(bid_id: int, user: Worker, db: Db) -> LinesOut:
    """Say that the whole list is right. This opens the rate step."""
    bid = _lock(db, user, bid_id)
    lines = lines_of(db, bid.id)
    if not lines:
        raise Conflict("Add the items of this bid first.")
    if waiting := [ln.title for ln in lines if line_state(ln) != "confirmed"]:
        raise Conflict(f"{len(waiting)} not confirmed yet: {', '.join(waiting[:5])}.")
    if bid.catalogue_ready_at is None:
        bid.catalogue_ready_at = utcnow()
        _log(db, user, "bid.catalogue_ready", bid.id, items=len(lines))
    db.commit()
    return _lines_out(db, bid)
