"""Finds the prices of the two sheets that belong to an item of a bid.

It only compares what is written: the kind of thing, size, weight, GSM and colour. It says what it compared
and what does not fit, and when nothing fits it says so. A person decides. Commercial: needs VIEW_COSTS.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any

from app.catalogue import alike
from app.models import BidLine, FloorPrice, MarketPrice
from app.pricing import MIN_SAMPLES, price_range

YEARS = 3  # older results say little about today's price
MOST_SHOWN = 30
NEAR = Decimal("0.1")  # 75 cm is a 30 inch towel
SAME_CATEGORY = 0.7
WIDE = Decimal("2.5")

# Words that say how a thing looks, not what it is.
_LOOKS = set(
    "small medium large big long short size sized best good high superior quality original brand branded "
    "unbranded required requirement new standard assorted various multi multicolour multicolor plain design "
    "white black blue red green yellow grey gray brown orange pink purple maroon cream beige navy sky light "
    "dark color colour colored coloured dyed printed no nos piece pc pcs set unit each qty quantity inch "
    "inche cm mm mtr meter metre feet ft gsm gm gram kg".split()
)
# Words that say which kind of a thing it is. People also write them behind it: "Towel Hand".
_KINDS = set(
    "hand bath face kitchen cotton turkish terry huckaback revolving executive office visitor computer "
    "dining wooden wood steel plastic metal modular folding cushioned leather leatherette".split()
)
_FILLERS = set("a an and or the as per is of for with in on to by type conforming".split())
_STOP = re.compile(
    r"\b(?:with|for|of|in|as per|conforming|confirming|having|made|packed)\b|[(\[:]", re.IGNORECASE
)
_MARKS = re.compile(r"\(\s*(?:v\d+|q\d+|pac only)\s*\)|\bv\d+\b", re.IGNORECASE)


def _one(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


@lru_cache(maxsize=8192)
def words(text: str) -> frozenset[str]:
    """Every word that says something about a thing, without GeM's own marks such as (V5), (Q2) and PAC."""
    found = (_one(w) for w in re.findall(r"[^\W\d_]{2,}", _MARKS.sub(" ", text).casefold()))
    return frozenset(w for w in found if w not in _FILLERS)


@lru_cache(maxsize=8192)
def things(text: str) -> frozenset[str]:
    """What the text is the name of: "Hand Towel", "TOWEL / LARGE SIZE" and "Towel Hand" are a towel, "Towel
    Rod" is a rod. Empty when that cannot be said."""
    found = set()
    text = _MARKS.sub(" ", text)
    for part in {text, re.split(r"[,;/]", text)[0]}:
        name = [_one(w) for w in re.findall(r"[^\W\d_]{2,}", _STOP.split(part.strip())[0].casefold())]
        while len(name) > 1 and name[-1] in _LOOKS | _KINDS | _FILLERS:
            name.pop()
        found |= set(name[-1:]) - _LOOKS - _KINDS
    return frozenset(found)


# --- measures ----------------------------------------------------------------------------------------

_CM = {
    "cm": Decimal(1),
    "mm": Decimal("0.1"),
    "m": Decimal(100),
    "in": Decimal("2.54"),
    "ft": Decimal("30.48"),
}
_UNIT = r"""(cms?|centimet(?:er|re)s?|mm|mtrs?|met(?:er|re)s?|m|inch(?:es)?|in|"|”|''|ft|feet|foot|'|’)?"""
_SIDES = re.compile(
    rf"(\d+(?:\.\d+)?)\s*{_UNIT}\s*(?:x|\*|×|by)\s*(\d+(?:\.\d+)?)\s*{_UNIT}(?![a-z])(?:\s*(?:x|\*|×|by)\s*"
    rf"\d+(?:\.\d+)?\s*{_UNIT}(?![a-z]))?",
    re.IGNORECASE,
)
_AREA = r"\s*(?:/|per)\s*(?:m2|m²|sq)"
_GSM = re.compile(rf"(\d{{2,4}})(?:\.\d+)?\s*(?:gsm|g(?:ms?|rams?)?{_AREA})", re.IGNORECASE)
_GRAMS = re.compile(rf"(\d{{2,4}})(?:\.\d+)?\s*(?:g|gms?|grams?)\b(?!{_AREA})", re.IGNORECASE)


def _unit(text: str | None) -> str | None:
    text = (text or "").casefold()
    if text in ('"', "”", "''") or text.startswith("in"):
        return "in"
    if text in ("'", "’") or text.startswith("f"):
        return "ft"
    if text.startswith("c"):
        return "cm"
    return "mm" if text == "mm" else "m" if text.startswith("m") else None


def size_in(text: str, unit: str | None = None) -> tuple[Decimal, Decimal] | None:
    """The first two sides in cm, the shorter one first. A size without a unit is not guessed."""
    for found in _SIDES.finditer(text):
        units = [_unit(found[n]) for n in (2, 4, 5)]
        last = next((u for u in reversed(units) if u), unit)
        if last is None:
            continue
        a, b = (Decimal(found[n]) * _CM[own or last] for n, own in ((1, units[0]), (3, units[1])))
        return min(a, b), max(a, b)
    return None


def _close(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= NEAR * max(a, b)


def _same_size(a: tuple[Decimal, Decimal], b: tuple[Decimal, Decimal]) -> bool:
    return _close(a[0], b[0]) and _close(a[1], b[1])


def _number(pattern: re.Pattern[str], text: str) -> Decimal | None:
    found = pattern.search(text)
    return Decimal(found[1]) if found else None


@dataclass(frozen=True)
class Asked:
    """What the buyer wrote about one item."""

    title: str
    text: str  # everything, with the specifications
    size: tuple[Decimal, Decimal] | None
    gsm: Decimal | None
    grams: Decimal | None
    white: bool | None  # None: not said, or both

    @classmethod
    def of(cls, line: BidLine) -> "Asked":
        specs = [(str(s.get("name") or ""), str(s.get("value") or "")) for s in line.specs or []]
        text = " ; ".join([line.title, line.description or "", *(f"{n}: {v}" for n, v in specs)])
        size = size_in(text) or next((s for n, v in specs if (s := size_in(v, _named_unit(n)))), None)
        gsm = _number(_GSM, text) or next((g for n, v in specs if (g := _plain(n, v, "gsm", "mass"))), None)
        grams = _number(_GRAMS, text) or next((g for n, v in specs if (g := _plain(n, v, "gram"))), None)
        said = words(text)
        white = bool(said & {"white", "bleached"})
        coloured = bool(
            said & {"dyed", "coloured", "colored", "printed", "blue", "green", "red", "multicolour"}
        )
        return cls(line.title, text, size, gsm, grams, white if white != coloured else None)


def _named_unit(name: str) -> str | None:
    """ "Size (cm)": the unit stands in the heading."""
    found = re.search(r"\b(cm|mm|inch|inches|ft|feet)\b", name.casefold())
    return _unit(found[1]) if found else None


def _plain(name: str, value: str, *names: str) -> Decimal | None:
    """The number of a specification that is called GSM and whose value is only a number."""
    if any(n in name.casefold() for n in names) and re.fullmatch(r"\s*\d{2,4}(?:\.\d+)?\s*", value):
        return Decimal(value.strip())
    return None


# --- database 1: our lowest price --------------------------------------------------------------------


@dataclass(frozen=True)
class FloorChoice:
    id: int
    name: str
    facts: str  # "500 g · 30*60 inch · White"
    rate: Decimal | None  # None: the sheet has no price for this quantity
    slab: str | None
    differs: list[str]
    extra_percent: Decimal | None
    extra_when: str | None
    checked_on: date | None


@dataclass(frozen=True)
class FloorHelp:
    choices: list[FloorChoice]  # those that fit best
    picked: int | None  # only when exactly one row fits and the item says nothing we could not compare
    unsure: list[str]  # what the item says and the sheet does not


def _spec(price: FloorPrice, *names: str) -> str | None:
    return next((s["value"] for s in price.specs if any(n in s["name"].casefold() for n in names)), None)


def _facts(price: FloorPrice) -> str:
    parts = []
    for spec in price.specs:
        name, value = spec["name"].casefold(), spec["value"]
        if "weight" in name and "gram" in name:
            value += " g"
        elif "gsm" in name:
            value += " GSM"
        elif name == "size" and size_in(value) is None and size_in(value, "in"):
            value += " inch"
        parts.append(value)
    return " · ".join(parts)


def _slab(price: FloorPrice, quantity: Decimal | None) -> dict[str, Any] | None:
    if quantity is None:
        return None
    fits = (s for s in price.slabs if s["low"] <= quantity and (s["high"] is None or quantity <= s["high"]))
    return next(fits, None)


def _amount(text: str | None) -> Decimal | None:
    return Decimal(text) if text and re.fullmatch(r"\d+(?:\.\d+)?", text) else None


def _differs(asked: Asked, price: FloorPrice) -> list[str]:
    out = []
    # A size in the floor sheet without a unit is in inches.
    size = size_in(_spec(price, "size") or "", "in")
    if asked.size and size and not _same_size(asked.size, size):
        out.append("size")
    for ours, theirs, name in (
        (_spec(price, "gsm"), asked.gsm, "GSM"),
        (_spec(price, "weight"), asked.grams, "weight"),
    ):
        ours = _amount(ours)
        # A little less than asked is a rounded figure. More is allowed, but not another class of product.
        if theirs and ours and not theirs * Decimal("0.97") <= ours <= theirs * Decimal("1.15"):
            out.append(name)
    colour = (_spec(price, "colo") or "").casefold()
    if asked.white is not None and colour and ("white" in colour) != asked.white:
        out.append("colour")
    return out


def floor_help(line: BidLine, prices: Iterable[FloorPrice]) -> FloorHelp | None:
    asked, thing = Asked.of(line), things(line.title)
    rows = [p for p in prices if things(p.product) & thing]
    if not rows:
        return None
    title = words(line.title)
    # "Hand Towel" is not a bath towel. A plain "Towel" may be any of them.
    kinds = {w for p in rows for w in words(p.product)} - thing
    if named := title & kinds:
        rows = [p for p in rows if named <= words(p.product)]
        if not rows:
            return None
    known = {w for p in rows for w in words(f"{p.product} {_facts(p)}")}
    unsure = sorted(w for w in title - known - _LOOKS if not w.startswith(tuple(thing)))
    found = [(p, _differs(asked, p)) for p in rows]
    fewest = min(len(d) for _, d in found)
    best = [(p, d) for p, d in found if len(d) == fewest]
    for name, target in (("weight", asked.grams), ("gsm", asked.gsm)):  # 500 g asked: not our 550 g towel
        if target and all(_amount(_spec(p, name)) for p, _ in best):
            gap = min(abs(_amount(_spec(p, name)) - target) for p, _ in best)
            best = [(p, d) for p, d in best if abs(_amount(_spec(p, name)) - target) == gap]
    choices = []
    for price, differs in best:
        slab = _slab(price, line.quantity)
        extra = price.extra or {}
        choices.append(
            FloorChoice(
                id=price.id,
                name=price.product,
                facts=_facts(price),
                rate=Decimal(slab["rate"]) if slab else None,
                slab=(f"{slab['low']}-{slab['high']}" if slab["high"] else f"{slab['low']} or more")
                if slab
                else None,
                differs=differs,
                extra_percent=Decimal(extra["percent"]) if extra else None,
                extra_when=extra.get("when"),
                checked_on=price.checked_on,
            )
        )
    sure = len(choices) == 1 and not choices[0].differs and not unsure
    return FloorHelp(choices=choices, picked=choices[0].id if sure else None, unsure=unsure)


# --- database 2: what others paid ----------------------------------------------------------------------


@dataclass(frozen=True)
class MarketHelp:
    rows: list[MarketPrice]  # the newest first
    samples: int
    same: list[str]  # what is alike in all of them: "same category", "unbranded"
    low: Decimal | None  # None: too few results to say anything
    middle: Decimal | None
    high: Decimal | None
    wide: bool  # the prices lie far apart, so the item is probably described too shortly


def _says(price: MarketPrice) -> str:
    return " ; ".join([price.category or "", price.summary or "", *(s["value"] for s in price.specs)])


def _size_of(price: MarketPrice) -> tuple[Decimal, Decimal] | None:
    for spec in price.specs:
        if re.search(r"size|dimension", spec["name"], re.IGNORECASE):
            if size := size_in(spec["value"], _named_unit(spec["name"])):
                return size
    return size_in(price.summary or "")


def market_help(
    line: BidLine, prices: Iterable[MarketPrice], *, today: date, branded: bool
) -> MarketHelp | None:
    since = today - timedelta(days=365 * YEARS)
    recent = [p for p in prices if p.ended_on is None or p.ended_on >= since]
    title, thing = words(line.title), things(line.title)
    rows = [p for p in recent if alike(set(title), set(words(p.category or ""))) >= SAME_CATEGORY]
    same = ["same category"]
    if not rows:
        # Not GeM's own name for it. Then everything the name says must stand in the result too.
        named = title - _LOOKS
        rows = [
            p
            for p in recent
            if thing & (things(p.category or "") | things(p.tab)) and named <= words(f"{p.tab} {_says(p)}")
        ]
        same = ["same kind of item"]
    if not rows:
        return None
    asked = Asked.of(line)
    narrower: list[tuple[str, Any]] = []
    if size := asked.size:
        narrower.append(("same size", lambda p: (own := _size_of(p)) is not None and _same_size(own, size)))
    narrower.append(("branded" if branded else "unbranded", lambda p: p.branded in (None, branded)))
    if quantity := line.quantity:
        narrower.append(("similar quantity", lambda p: quantity / 4 <= p.quantity <= quantity * 4))
    for name, fits in narrower:  # only as long as enough results are left to say something
        fewer = [p for p in rows if fits(p)]
        if len(fewer) >= min(MIN_SAMPLES, len(rows)):
            rows = fewer
            same.append(name)
    rows.sort(key=lambda p: (p.ended_on or date.min, p.id), reverse=True)
    low, middle, high = price_range([p.rate for p in rows]) or (None, None, None)
    return MarketHelp(
        rows=rows[:MOST_SHOWN],
        samples=len(rows),
        same=same,
        low=low,
        middle=middle,
        high=high,
        wide=bool(low and high and high > low * WIDE),
    )
