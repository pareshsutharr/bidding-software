"""The company's two price sheets at Google. "floor" holds the lowest price we want for our products,
"ceiling" holds what finished GeM bids went for. The app reads them every hour and never writes to them.

Everything here is commercial: only people with VIEW_COSTS may see it. A cell is data, never a command.
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app import audit, google_sheets
from app.db import utcnow
from app.errors import AppError
from app.models import Company, FloorPrice, MarketPrice, PriceSheet
from app.pricing import money
from app.reading import no_emails, squash
from app.sources.manual import UnreadableFile, open_xlsx, parse_date, parse_number, sheet_rows

log = logging.getLogger("price_sheets")
KINDS = ("floor", "ceiling")
EVERY = timedelta(hours=1)
MAX_PRICES = 20_000
HEADING_ROWS = 15  # the table may start below a title or a small table of notes
MOST_MONEY = Decimal(10) ** 13
_NOTHING = {"", "-", "--", "na", "n/a", "none", "null", "nil", "not found"}


@dataclass
class Found:
    """What one sheet holds, ready to be saved."""

    prices: list[dict[str, Any]] = field(default_factory=list)
    groups: dict[str, int] = field(default_factory=dict)  # product or tab -> number of prices
    unread: int = 0  # rows with a price that could not be understood

    def add(self, group: str, price: dict[str, Any]) -> None:
        if len(self.prices) >= MAX_PRICES:
            raise UnreadableFile(f"The sheet has more than {MAX_PRICES:,} prices.")
        self.prices.append(price)
        self.groups[group] = self.groups.get(group, 0) + 1


# --- cells ------------------------------------------------------------------------------------------


def text_in(value: Any, most: int) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, datetime):
        value = value.date()
    text = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str("" if value is None else value)).split())
    return None if text.casefold() in _NOTHING else no_emails(text)[:most]


def number_in(value: Any) -> Decimal | None:
    """More than zero, or nothing. "#REF!" and other words are not a number."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(parse_number(value)))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 < number < MOST_MONEY else None


def date_in(value: Any) -> date | None:
    when = parse_date(value)
    return when.date() if isinstance(when, datetime) else None


def key_of(heading: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(heading or "").casefold())


# --- database 1: our lowest prices ------------------------------------------------------------------

_SLAB = re.compile(r"(\d+)\s*(?:-|–|to)\s*(\d+)")
_OPEN_SLAB = re.compile(r"(?:above|over|more than|>)\s*(\d+)|(\d+)\s*(?:\+|and above|or more)")


def slab_of(heading: Any) -> tuple[int, int | None] | None:
    """ "301-500" is (301, 500), "1000+" is (1000, None)."""
    text = " ".join(str(heading or "").casefold().replace(",", "").split())
    if found := _SLAB.fullmatch(text):
        low, high = int(found[1]), int(found[2])
        return (low, high) if low < high else None
    if found := _OPEN_SLAB.fullmatch(text):
        return (int(found[1]) + 1, None) if found[1] else (int(found[2]), None)
    return None


def _floor_table(rows: list[list[Any]]) -> tuple[int, list[str], list[Any]] | None:
    """Where the prices start, with the two heading rows. The upper one has joined cells, so it goes on until
    the next heading."""
    for at, row in enumerate(rows[:HEADING_ROWS]):
        upper, current = [], ""
        for cell in row:
            current = key_of(cell) or current
            upper.append(current)
        if at + 1 < len(rows) and "productname" in upper and any("floorprice" in u for u in upper):
            return at + 2, upper, rows[at + 1]
    return None


def read_floor(data: bytes) -> Found:
    found, tables = Found(), 0
    for sheet in open_xlsx(data).worksheets:
        rows = list(sheet_rows(sheet))
        table = _floor_table(rows)
        if table is None:
            continue
        start, upper, lower = table
        lower = [*lower, *[None] * (len(upper) - len(lower))]
        priced = {c: s for c, u in enumerate(upper) if "floorprice" in u and (s := slab_of(lower[c]))}
        if not priced:
            raise UnreadableFile(
                f'In the tab "{sheet.title}", write the quantities, such as 0-300, below "Floor Price".'
            )
        tables += 1
        product, checked = upper.index("productname"), next(
            (c for c, u in enumerate(upper) if u.startswith("dateofverification")), None
        )  # fmt: skip
        named = {c: text_in(lower[c], 100) for c, u in enumerate(upper) if u.startswith("specification")}
        extra = next((c for c, u in enumerate(upper) if u.startswith("smallbuffer")), None)
        for row in rows[start:]:
            cells = [*row, *[None] * (len(upper) - len(row))]
            name = text_in(cells[product], 200)
            given = {c: cells[c] for c in priced if text_in(cells[c], 50)}
            if name is None:
                found.unread += bool(given)
                continue
            slabs = [
                {"low": priced[c][0], "high": priced[c][1], "rate": str(money(rate))}
                for c, value in given.items()
                if (rate := number_in(value))
            ]
            if len(slabs) < len(given) or not slabs:
                found.unread += 1
            if not slabs:
                continue
            share = number_in(cells[extra]) if extra is not None else None
            found.add(
                name,
                {
                    "product": name,
                    "specs": [
                        {"name": label, "value": value}
                        for c, label in named.items()
                        if label and (value := text_in(cells[c], 200))
                    ],
                    "slabs": sorted(slabs, key=lambda s: s["low"]),
                    "extra": {"percent": str((share * 100).normalize()), "when": text_in(lower[extra], 300)}
                    if share and share < 1
                    else None,
                    "checked_on": date_in(cells[checked]) if checked is not None else None,
                },
            )
    if not tables:
        raise UnreadableFile(
            'This sheet has no table with the headings "Product Name" and "Floor Price". '
            "Is it the right sheet?"
        )
    if not found.prices:
        raise UnreadableFile("This sheet has no prices in it.")
    return found


# --- database 2: what finished bids went for ----------------------------------------------------------

_RATE = "perunitl1rateinr"
_WORDLESS = re.compile(r"check atc link.*", re.IGNORECASE)  # the sheet's way to say that it holds no details


def _spec_columns(keys: list[str]) -> range:
    """The columns about the product stand between the summary and the next bid number. Columns elsewhere may
    hold the names and addresses of people, and are left alone."""
    for start in ("concisespecificationsummary", "brandedunbranded"):
        if start in keys:
            first = keys.index(start) + 1
            ends = [c for c in range(first, len(keys)) if keys[c] in ("originalbidid", "bidnumber")]
            return range(first, min(ends, default=first))
    return range(0)


def read_ceiling(data: bytes) -> Found:
    found, tables = Found(), 0
    best: dict[tuple[Any, ...], tuple[int, dict[str, Any]]] = {}
    for sheet in open_xlsx(data).worksheets:
        rows = sheet_rows(sheet)
        for _ in range(HEADING_ROWS):
            headings = next(rows, [])
            keys = [key_of(h) for h in headings]
            if _RATE in keys and "bidnumber" in keys:
                break
        else:
            continue  # a tab with charts or notes
        tables += 1
        for cells in rows:
            if text_in(_first(keys, cells, _RATE), 50) is None:
                continue  # not finished yet, so there is no price
            price = _finished_bid(keys, headings, cells)
            if price is None:
                found.unread += 1
                continue
            price["tab"] = text_in(sheet.title, 100) or "Prices"
            # The same result stands in the sheet more than once. The copy that says most is kept.
            same = (squash(price["bid_number"]), price["quantity"], price["rate"])
            says = len(json.dumps(price["specs"])) + len(price["summary"] or "")
            if same not in best or says > best[same][0]:
                best[same] = (says, price)
    for _, price in best.values():
        found.add(price["tab"], price)
    if not tables:
        raise UnreadableFile(
            'This sheet has no tab with the headings "Bid Number" and "Per Unit L1 Rate (INR)". '
            "Is it the right sheet?"
        )
    if not found.prices:
        raise UnreadableFile("This sheet has no finished bids with a price in it.")
    return found


def _first(keys: list[str], cells: list[Any], *names: str) -> Any:
    """The first filled cell below one of these headings. A heading may stand there twice."""
    for name in names:
        for key, cell in zip(keys, cells, strict=False):
            if key == name and text_in(cell, 50):
                return cell
    return None


def _finished_bid(keys: list[str], headings: list[Any], cells: list[Any]) -> dict[str, Any] | None:
    number = text_in(_first(keys, cells, "bidnumber"), 60)
    rate, quantity = number_in(_first(keys, cells, _RATE)), number_in(_first(keys, cells, "quantity"))
    total = number_in(_first(keys, cells, "l1totalpriceinr"))
    if not number or not rate or not quantity or money(rate) <= 0:
        return None
    # The price of all must be the price of one times the quantity. Otherwise one of them is wrong.
    if total and abs(rate * quantity - total) > total / 50:
        return None
    summary = text_in(_first(keys, cells, "concisespecificationsummary", "specificationdetails"), 1000)
    if summary and _WORDLESS.fullmatch(summary):
        summary = None
    branded = key_of(_first(keys, cells, "producttypebrandedunbranded", "brandedunbranded"))
    return {
        "bid_number": number,
        "category": text_in(_first(keys, cells, "categorypdf", "category"), 500),
        "branded": {"branded": True, "unbranded": False}.get(branded),
        "quantity": quantity.quantize(Decimal("0.001")),
        "rate": money(rate),
        "ended_on": date_in(_first(keys, cells, "bidenddate", "endingdatebidenddatetime")),
        "organisation": text_in(_first(keys, cells, "organizationname", "ministrystatename"), 300),
        "summary": summary,
        "specs": [
            {"name": label, "value": value}
            for c in _spec_columns(keys)
            if c < len(cells) and (label := text_in(headings[c], 100)) and (value := text_in(cells[c], 200))
        ],
    }


# --- keeping them ------------------------------------------------------------------------------------

READERS = {"floor": read_floor, "ceiling": read_ceiling}
TABLES: dict[str, type[FloorPrice] | type[MarketPrice]] = {"floor": FloorPrice, "ceiling": MarketPrice}


def _fetch(kind: str, sheet_id: str) -> Found:
    return READERS[kind](google_sheets.download(sheet_id))


def _keep(db: Session, sheet: PriceSheet, found: Found) -> bool:
    """Replaces the prices, all or none. True when something in them changed."""
    now, table = utcnow(), TABLES[sheet.kind]
    digest = hashlib.sha256(json.dumps(found.prices, default=str).encode()).hexdigest()
    changed = digest != sheet.digest
    if changed:
        db.execute(delete(table).where(table.company_id == sheet.company_id))
        db.execute(insert(table), [p | {"company_id": sheet.company_id} for p in found.prices])
    sheet.digest, sheet.error, sheet.checked_at, sheet.read_at = digest, None, now, now
    sheet.summary = {
        "groups": [{"name": name, "prices": count} for name, count in found.groups.items()],
        "unread": found.unread,
    }
    return changed


def connect(db: Session, *, company_id: int, user_id: int, kind: str, link: str) -> None:
    """Reads the sheet first. A link that does not work changes nothing."""
    sheet_id = google_sheets.id_of(link)
    db.commit()  # nothing stays open in the database while Google answers
    found = _fetch(kind, sheet_id)
    db.get(Company, company_id, with_for_update=True)  # two people at once: one after the other
    sheet = _sheet(db, company_id, kind)
    now = utcnow()
    if sheet is None:
        sheet = PriceSheet(company_id=company_id, kind=kind, digest="")
    sheet.sheet_id, sheet.connected_by, sheet.connected_at = sheet_id, user_id, now
    _keep(db, sheet, found)
    db.add(sheet)
    _log(db, sheet, "price_sheet.connected", user_id, found)
    db.commit()


def _sheet(db: Session, company_id: int, kind: str) -> PriceSheet | None:
    query = select(PriceSheet).where(PriceSheet.company_id == company_id, PriceSheet.kind == kind)
    return db.scalar(query.with_for_update().execution_options(populate_existing=True))


def _log(db: Session, sheet: PriceSheet, action: str, actor_id: int | None, found: Found) -> None:
    # Never the link: whoever has it can read the prices.
    audit.record(
        db, company_id=sheet.company_id, actor_id=actor_id, action=action, is_commercial=True,
        details={"kind": sheet.kind, "prices": len(found.prices)},
    )  # fmt: skip


def refresh(db: Session, company_id: int, kind: str) -> None:
    """Reads a connected sheet again. When that fails, the last prices stay, and the page says so."""
    query = select(PriceSheet.sheet_id).where(PriceSheet.company_id == company_id, PriceSheet.kind == kind)
    sheet_id = db.scalar(query)
    db.commit()
    if sheet_id is None:
        return
    found, error = None, None
    try:
        found = _fetch(kind, sheet_id)
    except AppError as exc:
        error = exc.message
    except Exception:
        log.exception("a price sheet could not be read")
        error = "The sheet could not be read."
    sheet = _sheet(db, company_id, kind)
    if sheet is not None and sheet.sheet_id == sheet_id:  # otherwise another sheet was connected meanwhile
        if found is None:
            sheet.checked_at, sheet.error = utcnow(), error
        elif _keep(db, sheet, found):
            _log(db, sheet, "price_sheet.changed", None, found)
    db.commit()


def refresh_due(db: Session) -> None:
    due = select(PriceSheet.company_id, PriceSheet.kind).where(PriceSheet.checked_at < utcnow() - EVERY)
    for company_id, kind in db.execute(due).all():
        refresh(db, company_id, kind)
