"""Until when a paper is valid, if the paper says so. Every date comes with its page and the exact words, and
it is only a suggestion: a person enters the date. A paper that prints no such date gives nothing."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.ocr import Cell, PageText, Row

MOST = 6
NEAR = 70  # letters between "valid until" and its date
_DAY = r"(\d{1,2})(?:\s?(?:st|nd|rd|th))?"
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")  # fmt: skip
# Day first, as dates are written in India. 08/31/2026 is not turned round: it gives no date at all.
_DATE = re.compile(
    rf"(?<![\d/.-])(?:(?P<iso>(\d{{4}})-(\d\d)-(\d\d))"
    rf"|(?P<numbers>(\d{{1,2}})\s?([./-])\s?(\d{{1,2}})\s?\7\s?(\d{{4}}|\d\d))"
    rf"|(?P<words>{_DAY}[\s./,-]*(?:of\s+)?([A-Za-z]{{3,9}})[\s./,'-]*(\d{{4}}))"
    rf"|(?P<month>\b([A-Za-z]{{3,9}})\.?\s+{_DAY},?\s+(\d{{4}})))(?![\d/]|\.\d)"
)
_UP_TO = r"(?:up\s?to|till?|until|through|thru)"
_RANGE = re.compile(rf"\s*(?:to|-|–|{_UP_TO})\s*", re.IGNORECASE)
_LABEL = re.compile(
    rf"\bexpir(?:y|es?|ed|ing|ation)\b|\bvalid(?:ity)?\s*(?:period|date|from|:|-|{_UP_TO})"
    rf"|\bvalid\b.{{0,40}}?\b{_UP_TO}\b|\b(?:period|date) of validity"
    rf"|\bre-?\s?certificat\w*\s+due|\brenew(?:al|ed)?\s*(?:is\s+)?(?:due|{_UP_TO})",
    re.IGNORECASE,
)
# These rows speak of something else: a yearly check of the certificate, an order, an offer, a guarantee.
_OTHER = re.compile(
    r"\bsurv|\baudit on or before|\bp\s?\.?\s?o\b\.?|purchase order|\brates?\b|\boffer|\bquot|\bbids?\b"
    r"|\btender|\bwarrant|\bguarantee|\bdeliver|\bvalidity start|\bverif|\bcheck validity|\bcard\b",
    re.IGNORECASE,
)
_NEVER = re.compile(
    rf"\b(?:to|{_UP_TO})\s*[:-]?\s*(?:n\s?\.?/?\s?a\b|not applicable|cancell?|revo[ck]|surrender|further)"
    r"|\b(?:life\s?time|life\s?long|perpetual|permanent)\b|\bno expiry\b|\bdoes not expire\b",
    re.IGNORECASE,
)


@dataclass
class FoundDate:
    on: date | None  # None: the paper says that it does not expire
    page: int
    quote: str
    ocr: bool


def _month(word: str) -> int | None:
    word = word.casefold()
    found = [n for n, name in enumerate(_MONTHS, 1) if name.startswith(word) or word == "sept" and n == 9]
    return found[0] if len(found) == 1 else None


def _date(match: re.Match[str]) -> date | None:
    g = match.groups()
    if match["iso"]:
        year, month, day = int(g[1]), int(g[2]), int(g[3])
    elif match["numbers"]:
        day, month, year = int(g[5]), int(g[7]), int(g[8])
    elif match["words"]:
        day, month, year = int(g[10]), _month(g[11]) or 0, int(g[12])
    else:
        day, month, year = int(g[15]), _month(g[14]) or 0, int(g[16])
    year += 2000 if year < 100 else 0
    try:
        return date(year, month, day) if 2000 <= year <= 2100 else None
    except ValueError:
        return None


def dates_in(text: str) -> list[tuple[int, int, date]]:
    """(start, end, date) of each."""
    return [(m.start(), m.end(), on) for m in _DATE.finditer(text) if (on := _date(m))]


def _text(row: Row) -> str:
    return " ".join(c.text for c in row)


def _heading(row: Row, label: re.Match[str]) -> tuple[Cell, int]:
    """The cell that the label is in, and where that cell starts in the text of the row."""
    at = 0
    for cell in row:
        if label.start() <= at + len(cell.text):
            break
        at += len(cell.text) + 1
    return cell, at


def _under(rows: list[Row], index: int, heading: Cell) -> str:
    """The words below a label that has no date beside it. Nothing when it is not clear what belongs to it."""
    if index + 1 >= len(rows):
        return ""
    below = rows[index + 1]
    if len(rows[index]) > 1 and len(below) > 1:  # a table
        below = [c for c in below if c.x0 < heading.x1 and c.x1 > heading.x0]
    text = _text(below)
    dates = dates_in(text)
    if len(dates) > 1 and not _RANGE.fullmatch(text[dates[0][1] : dates[1][0]]):
        return ""  # several dates for several headings
    after = _text(rows[index + 2]) if index + 2 < len(rows) else ""
    if all(re.fullmatch(r"\W*", _DATE.sub("", t)) and dates_in(t) for t in (text, after)):
        return ""  # a column of dates, next to a column of labels
    return text


def _found(page: PageText, rows: list[Row]) -> Iterator[FoundDate]:
    for index, row in enumerate(rows):
        line = _text(row)
        for label in _LABEL.finditer(line):
            heading, start = _heading(row, label)
            if _OTHER.search(line[max(start, label.start() - 60) : label.end() + 20]):
                continue
            rest, quote = line[label.end() :], line
            if not dates_in(rest) and not _NEVER.search(line[label.start() :]):
                under = _under(rows, index, heading)
                rest, quote = f"{rest} {under}", f"{line} {under}"
            words = label[0] + rest
            dates = [d for d in dates_in(rest) if d[0] <= NEAR]
            never = _NEVER.search(words[: len(label[0]) + NEAR])
            if never and not any(d[0] > never.start() - len(label[0]) for d in dates):
                yield FoundDate(None, page.number, quote, page.ocr)
            elif len(dates) > 1 and _RANGE.fullmatch(rest[dates[0][1] : dates[1][0]]):
                yield FoundDate(dates[1][2], page.number, quote, page.ocr)
            elif dates and not re.search(r"\bfrom\b", words[: len(label[0]) + dates[0][0]], re.IGNORECASE):
                yield FoundDate(dates[0][2], page.number, quote, page.ocr)


def find_dates(pages: list[PageText]) -> list[FoundDate]:
    """The earliest first, because a file with several certificates is only good until the first one ends."""
    found: dict[date | None, FoundDate] = {}
    for page in pages:
        # Side by side, a label finds the date to its right. In reading order, it finds the one below it.
        beside = list(_found(page, page.rows))
        for one in beside or _found(page, [[Cell(0, 1, line)] for line in page.lines]):
            found.setdefault(one.on, one)
    return sorted(found.values(), key=lambda f: f.on or date.max)[:MOST]


def as_data(found: list[FoundDate]) -> list[dict[str, Any]]:
    return [
        {"on": f.on and f.on.isoformat(), "page": f.page, "quote": f.quote[:300], "ocr": f.ocr} for f in found
    ]
