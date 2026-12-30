"""Matching our products to what a bid asks for. Plain rules suggest; a person decides.

When two values cannot be compared with certainty the result is "unknown", never "meets".
"""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.details import APIFY, PDF, SOURCE_ORDER, proven
from app.models import Bid, BidLine, BidSourceDetails, CatalogueItem
from app.reading import squash
from app.sources.manual import parse_number

MAX_LINES = 300
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)]
_QUANTITY: TypeAdapter[Decimal] = TypeAdapter(Quantity)
Result = Literal["meets", "exceeds", "deviates", "unknown"]

# unit: (what it measures, how many of the base unit)
UNITS: dict[str, tuple[str, Decimal]] = {
    unit: (kind, Decimal(factor))
    for kind, factors in {
        "length": {"mm": "1", "cm": "10", "m": "1000", "metre": "1000", "meter": "1000", "inch": "25.4",
                   "inches": "25.4", "in": "25.4", '"': "25.4", "ft": "304.8", "feet": "304.8"},
        "weight": {"g": "1", "gm": "1", "gram": "1", "grams": "1", "kg": "1000", "kgs": "1000"},
        "volume": {"ml": "1", "l": "1000", "ltr": "1000", "litre": "1000", "litres": "1000"},
        "months": {"month": "1", "months": "1", "year": "12", "years": "12", "yr": "12", "yrs": "12"},
        "days": {"day": "1", "days": "1"},
        "power": {"w": "1", "watt": "1", "watts": "1", "kw": "1000"},
        "voltage": {"v": "1", "volt": "1", "volts": "1"},
        "density": {"gsm": "1"},
        "percent": {"%": "1", "percent": "1"},
        "count": {"": "1", "no": "1", "nos": "1", "number": "1", "pcs": "1", "pieces": "1", "piece": "1"},
    }.items()
    for unit, factor in factors.items()
}  # fmt: skip
_AT_LEAST = r"minimum|\bmin\b|at ?least|not less than|or more|or above|or higher|>=|≥|>"
_AT_MOST = r"maximum|\bmax\b|at ?most|not more than|not exceeding|up ?to|or less|or below|<=|≤|<"
_TOLERANCE = r"±|\+\s*/\s*-|\+-"
_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([a-z]+|%|\")?")


@dataclass(frozen=True)
class Amount:
    value: Decimal
    kind: str


def _amounts(text: str) -> list[Amount] | None:
    """Every number with its unit, in base units. None if a word after a number is not a unit we know."""
    found: list[tuple[Decimal, str | None]] = []
    for number, unit in _NUMBER.findall(text):
        if unit in ("to", "x", "or", "and"):
            unit = None
        elif unit and unit not in UNITS:
            return None
        found.append((Decimal(number.replace(",", "")), unit or None))
    # "450 to 500 mm": the unit at the end belongs to every number before it.
    units = [u for _, u in found]
    for i in range(len(units) - 2, -1, -1):
        units[i] = units[i] or units[i + 1]
    return [Amount(n * UNITS[u or ""][1], UNITS[u or ""][0]) for (n, _), u in zip(found, units, strict=True)]


def compare_value(name: str, required: str, offered: str | None) -> tuple[Result, str]:
    """How our value answers the buyer's, with the reason."""
    if not offered or not offered.strip():
        return "unknown", "Our catalogue does not give this"
    want, have = (" ".join(v.casefold().split()) for v in (required, offered))
    if squash(want) == squash(have):
        return "meets", "Same as asked"
    yes_no = {"yes": True, "no": False}
    if want in yes_no and have in yes_no:
        return ("deviates", "Asked for, but ours does not have it") if want == "yes" else (
            "unknown", "Not asked for, but ours has it")  # fmt: skip

    asked, ours = _amounts(want), _amounts(have)
    if asked and ours:
        return _compare_amounts(name, want, asked, have, ours)
    options = {squash(o) for o in re.split(r"[/,|]|\bor\b", want)} - {""}
    if len(options) > 1 and squash(have) in options:
        return "meets", "One of the choices given"
    return "unknown", "The words differ. Check by hand"


def _compare_amounts(
    name: str, want: str, asked: list[Amount], have: str, ours: list[Amount]
) -> tuple[Result, str]:
    unsure: tuple[Result, str] = ("unknown", "Could not be compared. Check by hand")
    if len(ours) != 1 or re.search(rf"{_AT_LEAST}|{_AT_MOST}|{_TOLERANCE}", have):
        return unsure
    our = ours[0]
    if re.search(_TOLERANCE, want):
        return _within_tolerance(want, asked, our)
    if any(a.kind != our.kind for a in asked):
        return "unknown", "The units differ. Check by hand"
    least, most = re.search(_AT_LEAST, want), re.search(_AT_MOST, want)
    if not least and not most:  # "Minimum load capacity: 110 kg"
        least, most = re.search(_AT_LEAST, name.casefold()), re.search(_AT_MOST, name.casefold())
    if len(asked) == 2 and re.search(r"\d[^\d]*(-|–|\bto\b)\s*\d", want) and not least and not most:
        low, high = sorted(a.value for a in asked)
        return (
            ("meets", "Within the range") if low <= our.value <= high else ("deviates", "Outside the range")
        )
    if len(asked) != 1 or (least and most):
        return unsure
    target = asked[0].value
    if our.value == target:
        return "meets", "Same as asked"
    if least or re.search(r"warranty|guarantee", name.casefold()):
        return ("exceeds", "More than the minimum") if our.value > target else ("deviates", "Less than asked")
    if most:
        return ("exceeds", "Below the maximum") if our.value < target else ("deviates", "More than allowed")
    return "deviates", "Not the same as asked"


def _within_tolerance(want: str, asked: list[Amount], our: Amount) -> tuple[Result, str]:
    """ "500 mm (+/- 10)", "500 +/- 10 mm" or "500 mm +/- 2%". Any other form is left to a person."""
    form = rf"[^\d]*\d[\d,.]*\s*[a-z\"]*\s*\(?\s*(?:{_TOLERANCE})\s*\d[\d.]*\s*(%|percent|[a-z\"]*)\s*\)?\.?"
    found = re.fullmatch(form, want)
    if not found or len(asked) != 2 or asked[0].kind != our.kind:
        return "unknown", "Could not be compared. Check by hand"
    target, tolerance = asked
    if tolerance.kind == "percent" and target.kind != "percent":
        room = target.value * tolerance.value / 100
    elif tolerance.kind == target.kind:
        room = tolerance.value
    elif found[1] == "":  # no unit on the tolerance: the same unit as the number before it
        unit = re.search(r"\d\s*([a-z\"]+)", want)
        room = tolerance.value * UNITS[unit[1]][1] if unit else tolerance.value
    else:
        return "unknown", "The units differ. Check by hand"
    if abs(our.value - target.value) <= room:
        return "meets", "Within the tolerance"
    return "deviates", "Outside the tolerance"


_EMPTY_WORDS = {
    "of",
    "the",
    "for",
    "and",
    "with",
    "to",
    "in",
    "as",
    "per",
    "is",
    "type",
    "general",
    "purpose",
}


def words(text: str | None) -> set[str]:
    """The words that say what a thing is. GeM's version marks such as (V5) are dropped."""
    text = re.sub(r"\(v\d+\)|\bv\d+\b", " ", (text or "").casefold())
    found = {w for w in re.findall(r"[^\W_]+", text) if w not in _EMPTY_WORDS and len(w) > 1}
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in found}


def alike(a: set[str], b: set[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def _our_value(name: str, specs: list[dict[str, str]]) -> str | None:
    exact = next((s["value"] for s in specs if squash(s["name"]) == squash(name)), None)
    if exact is not None:
        return exact
    ranked = sorted(((alike(words(name), words(s["name"])), i) for i, s in enumerate(specs)), reverse=True)
    # Two equally close names would be a guess.
    if ranked and ranked[0][0] >= 0.79 and (len(ranked) == 1 or ranked[1][0] < ranked[0][0]):
        return specs[ranked[0][1]]["value"]
    return None


def compare(line: BidLine, item: CatalogueItem, brand_asked: str | None = None) -> list[dict[str, Any]]:
    """Every point the buyer asks for, next to ours."""
    ours = [*item.specs]
    ours += [{"name": n, "value": v} for n, v in (("Brand", item.brand), ("Model", item.model)) if v]
    asked = [*line.specs]
    if brand_asked and not any(squash(s["name"]) in ("brand", "make") for s in asked):
        asked.append({"name": "Brand", "value": brand_asked})
    out = []
    for spec in asked:
        offered = _our_value(spec["name"], ours)
        result, why = compare_value(spec["name"], spec["value"], offered)
        out.append(
            {
                "name": spec["name"],
                "required": spec["value"],
                "offered": offered,
                "result": result,
                "why": why,
            }
        )
    return out


def fingerprint(item: CatalogueItem) -> str:
    data = [item.code, item.name, item.brand, item.model, item.gem_id, item.specs]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def suggest(line: BidLine, items: Iterable[CatalogueItem], most: int = 5) -> list[tuple[CatalogueItem, str]]:
    title = words(line.title)
    ranked = []
    for item in items:
        name, category = alike(title, words(item.name)), alike(title, words(item.category))
        score = max(name, category * 0.95)
        if score < 0.4:
            continue
        shared = sum(1 for s in line.specs if _our_value(s["name"], item.specs) is not None)
        close = SequenceMatcher(None, line.title.casefold(), item.name.casefold()).ratio()
        why = "The names are alike" if name >= category * 0.95 else "Same category"
        if line.specs:
            why += f"; gives {shared} of {len(line.specs)} specifications"
        ranked.append((score + 0.3 * shared / max(1, len(line.specs)) + 0.05 * close, -item.id, item, why))
    ranked.sort(key=lambda r: r[:2], reverse=True)
    return [(item, why) for _, _, item, why in ranked[:most]]


def line_state(line: BidLine) -> str:
    """open | changed (the product was edited or removed after it was confirmed) | confirmed"""
    if line.confirmed_at is None or line.item is None:
        return "open"
    if line.item.archived_at is not None or fingerprint(line.item) != line.item_fingerprint:
        return "changed"
    return "confirmed"


def lines_of(db: Session, bid_id: int) -> list[BidLine]:
    return list(db.scalars(select(BidLine).where(BidLine.bid_id == bid_id).order_by(BidLine.id)))


@dataclass(frozen=True)
class Listed:
    """The buyer's list of items, as the bid's PDF or else "Fetch bids" gives it."""

    rows: list[dict[str, Any]]
    source: Literal["pdf", "apify"] | None

    @classmethod
    def best(cls, details: dict[str, dict[str, Any]]) -> "Listed":
        for source in (PDF, APIFY):
            if rows := (details.get(source) or {}).get("boq"):
                return cls(rows, "pdf" if source == PDF else "apify")
        return cls([], None)


def details_of(db: Session, bid_id: int) -> dict[str, dict[str, Any]]:
    wanted = select(BidSourceDetails.source, BidSourceDetails.data).where(BidSourceDetails.bid_id == bid_id)
    return dict(db.execute(wanted).all())


def listed_items(db: Session, bid_id: int) -> Listed:
    return Listed.best(details_of(db, bid_id))


def add_lines(
    db: Session, bid: Bid, rows: list[dict[str, Any]], source: Literal["pdf", "apify", "manual"]
) -> None:
    """Fill an empty list of items."""
    for row in rows[:MAX_LINES]:
        quantity = None
        try:  # what the reader wrote is only text until it proves to be a number
            quantity = _QUANTITY.validate_python(parse_number(row.get("quantity")))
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
                source=source,
            )
        )
    db.flush()
    bid.catalogue_ready_at = None


def list_warnings(bid: Bid, lines: list[BidLine], listed: Listed) -> list[str]:
    """Why the list of items may not be the buyer's whole list."""
    warnings = []
    known = [ln.quantity for ln in lines if ln.quantity is not None]
    if lines and len(known) == len(lines) and bid.quantity is not None and sum(known) != bid.quantity:
        warnings.append(
            f"The items add up to {sum(known).normalize():f}, but the bid's quantity is "
            f"{bid.quantity.normalize():f}. Check them against the PDF."
        )
    here = sum(ln.source != "manual" for ln in lines)
    if here and listed.rows and here != len(listed.rows):
        who = "The PDF" if listed.source == PDF else "GeM"
        warnings.append(f"{who} lists {len(listed.rows)} items, but {here} of them are here.")
    if (
        listed.source == PDF
        and any(ln.source == APIFY for ln in lines)
        and any(r.get("specs") for r in listed.rows)
    ):
        warnings.append(
            "The bid PDF was read after these items were listed, and it has specifications that are not "
            "shown here. Compare them. To take the list from the PDF, remove the items first."
        )
    return warnings


def lines_fingerprint(lines: list[BidLine]) -> str:
    """Changes when anything a rate depends on changes."""
    data = [[ln.id, ln.title, str((ln.quantity or Decimal(0)).normalize()), ln.item_id] for ln in lines]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def item_changed(db: Session, item_id: int) -> None:
    """Bids that use this product must have their catalogue match checked again."""
    using = select(BidLine.bid_id).where(BidLine.item_id == item_id)
    db.execute(update(Bid).where(Bid.id.in_(using)).values(catalogue_ready_at=None))


def bid_facts(db: Session, bid_id: int) -> dict[str, Any]:
    """The bid's extra terms that may be relied on, most trusted source last so that it wins."""
    rows = {
        r.source: r for r in db.scalars(select(BidSourceDetails).where(BidSourceDetails.bid_id == bid_id))
    }
    facts: dict[str, Any] = {}
    for source in reversed(SOURCE_ORDER):
        if source in rows:
            facts |= proven(rows[source])
    return facts
