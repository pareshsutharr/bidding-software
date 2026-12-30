"""Reading a whole bid PDF from GeM without AI, at no cost.

GeM draws a border around every cell of its tables, so each row can be read exactly, as a label and a value.
The layout was taken from real GeM bid PDFs of October and November 2026. Labels are printed in Hindi and in
English. Only the English half is used, because the Hindi letters come out of these PDFs garbled. A PDF
without this layout gives nothing at all, never a guess."""

import logging
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.details import FACTS, PDF
from app.doctypes import guess_type, paper_names
from app.errors import AppError
from app.models import Bid, BidSourceDetails, StoredFile, User
from app.pdfs import pdf_lock
from app.reading import (
    SCAN,
    FactFound,
    ItemFound,
    Pages,
    Reading,
    RequiredFound,
    SpecFound,
    TermFound,
    apply_reading,
    find_links,
    squash,
)
from app.storage import get_storage

log = logging.getLogger("gem_pdf")
MAX_PATHS = 2000  # lines drawn on one page; a real page has fewer than 200
_HINDI = re.compile(r"[\u0900-\u097f]")
_FOOTER = re.compile(r"\d+ / \d+")
_HEADING = re.compile(r"(?P<title>.*\S)\s*\(\s*(?P<quantity>[\d,.]+)\s+(?P<unit>[A-Za-z][\w /.-]*?)\s*\)")
_LOCAL = re.compile(
    r"Minimum (\d+)% and (\d+)% Local\s+Content required for qualifying as Class 1 and Class 2 Local Supplier"
)
_ATC_FILE = re.compile(r"Buyer uploaded ATC document\s*Click here to view the file\.?")
_SCOPE = re.compile(r"Scope of supply \(Bid price to include all cost components\)\s*:\s*(.+)", re.IGNORECASE)
_SKIP = "contactdetailsofgrievanceredressal"  # holds only the buyer's email addresses, which are never saved


# --- the page as rows and lines --------------------------------------------------------------------


@dataclass
class Cell:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str = ""


@dataclass
class Row:
    page: int
    cells: list[Cell]


@dataclass
class Line:
    page: int
    text: str


@dataclass
class Link:
    page: int
    url: str
    text: str  # the words that are clicked, or the label of the row they are in


Event = Row | Line | Link


def clean(text: str) -> str:
    text = text.replace("\x02", "-")  # a word divided at the end of a line
    return " ".join(re.sub(r"[\x00-\x1f\x7f\ufffe\uffff]+", " ", text).split())


def english(text: str) -> str:
    """The English half of a label such as "हिंदी/Bid End Date/Time"."""
    text = clean(text)
    starts = [0, *(m.end() for m in re.finditer("/", text))]
    half = next((text[at:] for at in starts if not _HINDI.search(text[at:])), "")
    return re.sub(r"^[^A-Za-z0-9(]+", "", half).rstrip(" .:")


def _cells(page: Any) -> list[Cell]:
    """Every table cell: four thin lines that meet. A cell that holds other cells is left out."""
    across: set[tuple[int, int]] = set()
    down: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    paths = page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_PATH], max_depth=3)
    for number, path in enumerate(paths):
        if number >= MAX_PATHS:
            return []
        x0, y0, x1, y1 = path.get_bounds()
        if y1 - y0 < 1.6 < x1 - x0:
            across.add((round(x0), round(x1)))
        elif x1 - x0 < 1.6 < y1 - y0:
            down[(round(y0), round(y1))].append((x0, x1))
    found = set()
    for (y0, y1), edges in down.items():
        edges.sort()
        for i, (x0, _) in enumerate(edges):
            right = next((x1 for _, x1 in edges[i + 1 : i + 40] if (round(x0), round(x1)) in across), None)
            if right is not None:
                found.add((round(x0), y0, round(right), y1))
    return [
        Cell(*c)
        for c in found
        if not any(
            d != c and d[0] >= c[0] - 1 and d[1] >= c[1] - 1 and d[2] <= c[2] + 1 and d[3] <= c[3] + 1
            for d in found
        )
    ]


def _page_events(number: int, page: Any, links: list[dict[str, Any]]) -> Iterator[Event]:
    """What is on one page, from top to bottom."""
    width, height = page.get_size()
    words = page.get_textpage()
    rows: dict[tuple[float, float], list[Cell]] = defaultdict(list)
    for cell in _cells(page):
        cell.text = clean(words.get_text_bounded(cell.x0, cell.y0, cell.x1, cell.y1))
        rows[(cell.y1, cell.y0)].append(cell)

    def between(low: float, high: float) -> Iterator[Event]:
        for text in words.get_text_bounded(0, low, width, high).split("\n"):
            if (text := clean(text)) and not _FOOTER.fullmatch(text):
                yield Line(number, text)
        for link in links:
            x0, y0, x1, y1 = link["rect"]
            if low <= (y0 + y1) / 2 < high and not any(
                c.y0 <= (y0 + y1) / 2 <= c.y1 for row in rows.values() for c in row
            ):
                yield Link(number, link["url"], english(words.get_text_bounded(x0, y0, x1, y1)))

    at = height
    for (top, bottom), cells in sorted(rows.items(), key=lambda r: (-r[0][0], r[0][1])):
        if top < at - 1:
            yield from between(top, at)
        cells.sort(key=lambda c: c.x0)
        yield Row(number, cells)
        for link in links:
            middle = (link["rect"][1] + link["rect"][3]) / 2
            if bottom <= middle <= top:
                yield Link(number, link["url"], english(cells[0].text))
        at = min(at, bottom)
    if at > 1:
        yield from between(0, at)


def read_events(data: bytes) -> list[Event]:
    links: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for link in find_links(data):
        links[link["page"]].append(link)
    with pdf_lock:
        document = pdfium.PdfDocument(data)
        try:
            return [e for n, page in enumerate(document, 1) for e in _page_events(n, page, links[n])]
        finally:
            document.close()


# --- values ----------------------------------------------------------------------------------------


def _text(value: str) -> str | None:
    return None if value.casefold() in ("", "n/a", "na", "-") else value


def _yes_no(value: str) -> str | None:
    match = re.match(r"(yes|no)\b", value.casefold())
    return match[1] if match else None


def _number(value: str) -> str | None:
    match = re.match(r"[\d,]*\d(?:\.\d+)?", value)
    return match[0].replace(",", "") if match else None


def _money(value: str) -> str | None:
    match = re.fullmatch(r"([\d,]*\d(?:\.\d+)?)\s*(?:(lakh|crore)\s*(?:\(s\))?)?", value.casefold())
    if not match:
        return None
    scale = {"lakh": 100_000, "crore": 10_000_000}.get(match[2] or "", 1)
    return format((Decimal(match[1].replace(",", "")) * scale).normalize(), "f")


def _date(value: str) -> str | None:
    match = re.match(r"(\d\d)-(\d\d)-(\d{4})(?: (\d\d:\d\d))?", value)
    return f"{match[3]}-{match[2]}-{match[1]}T{match[4] or '00:00'}" if match else None


def _items(value: str) -> str | None:
    """The item names. "(Q2)" is GeM's own mark for the size of an order."""
    return _text(re.sub(r"\s*,\s*", ", ", re.sub(r"\s*\(Q\d\)", "", value)).strip(" ,"))


# The start of GeM's label, without spaces and signs: (our name for it, how to read it).
LABELS = {
    "bidenddatetime": ("closes_at", _date),
    "bidopeningdatetime": ("opening_at", _date),
    "bidoffervalidity": ("validity_days", _number),
    "ministrystatename": ("ministry", _text),
    "departmentname": ("department", _text),
    "organisationname": ("organisation", _text),
    "officename": ("office", _text),
    "totalquantity": ("quantity", _number),
    "itemcategory": ("title", _items),
    "primaryproductcategory": ("category", _text),
    "minimumaverageannualturnoverofthebidder": ("minimum_turnover", _money),
    "oemaverageturnover": ("oem_turnover", _money),
    "yearsofpastexperiencerequired": ("experience_years", _number),
    "mserelaxation": ("mse_relaxation", _text),
    "startuprelaxation": ("startup_relaxation", _text),
    "pastperformance": ("past_performance_percent", _number),
    "bidtoraenabled": ("reverse_auction", _yes_no),
    "typeofbid": ("packet_type", _text),
    "estimatedbidvalue": ("estimated_value", _money),
    "evaluationmethod": ("evaluation_method", _text),
    "emdamount": ("emd_amount", _money),
    "epbgpercentage": ("epbg_percent", _number),
    "msepurchasepreference": ("mse_preference", _yes_no),
    "miipurchasepreference": ("mii_preference", _yes_no),
}
CONSIGNEE = {
    "consigneereportingofficer": "name",
    "address": "address",
    "quantity": "quantity",
    "deliverydays": "days",
    "deliverytostartafter": "start",
    "deliverytobecompletedby": "days",
}

# PIN codes that lie in one state only. Where a range is shared by two states, the state stays unknown.
PINS = {
    "Delhi": "11", "Haryana": "12 13", "Punjab": "14 15", "Himachal Pradesh": "17", "Ladakh": "194",
    "Jammu and Kashmir": "18 190 191 192 193", "Uttarakhand": "248 249 263",
    "Uttar Pradesh": "20 21 22 23 241 242 243 245 25 261 27 28", "Rajasthan": "30 31 32 33 34",
    "Gujarat": "360 361 363 364 365 37 38 390 391 392 393 394 395", "Goa": "403",
    "Maharashtra": "400 401 402 404 405 406 407 408 409 41 42 43 44", "Madhya Pradesh": "45 46 47 48",
    "Chhattisgarh": "49", "Telangana": "50", "Andhra Pradesh": "51 52 530 531 532 534 535",
    "Karnataka": "56 57 58 59", "Tamil Nadu": "600 601 602 603 604 606 608 61 62 63 64",
    "Kerala": "670 671 672 674 675 676 677 678 679 680 681 683 684 685 686 687 688 689 69",
    "West Bengal": "70 71 72 73 74", "Sikkim": "737", "Andaman and Nicobar Islands": "744",
    "Odisha": "75 76 77", "Assam": "78", "Arunachal Pradesh": "790 791 792", "Meghalaya": "793 794",
    "Manipur": "795", "Mizoram": "796", "Nagaland": "797 798", "Tripura": "799",
    "Bihar": "800 801 802 803 804 805 811 812 841 842 843 844 845 846 847 848 851 852 853 854 855",
    "Jharkhand": "825 826 827 828 829 831 832 833 834 835",
}  # fmt: skip
_BY_PIN = {prefix: state for state, prefixes in PINS.items() for prefix in prefixes.split()}


def state_of(address: str) -> str | None:
    """The state that an address names, or that its PIN code lies in."""
    named = [s for s in PINS if re.search(rf"\b{s}\b", address, re.IGNORECASE)]
    if len(named) == 1:
        return named[0]
    pins = re.findall(r"(?<!\d)[1-9]\d{5}(?!\d)", address)
    found = {next((_BY_PIN[p[:n]] for n in (3, 2) if p[:n] in _BY_PIN), None) for p in pins}
    return found.pop() if len(found) == 1 else None


# --- from top to bottom ----------------------------------------------------------------------------


@dataclass
class Item:
    page: int
    title: str
    quantity: Decimal | None = None
    unit: str = ""
    specs: list[SpecFound] = field(default_factory=list)
    consignees: list[dict[str, str]] = field(default_factory=list)


@dataclass
class Scan:
    reading: Reading
    more: list[dict[str, Any]]  # every other row of the document: label, value, page
    links: list[dict[str, Any]]
    atc_file: bool  # the buyer added terms in a separate file
    warnings: list[str]


class _Reader:
    """Walks through the document once. `zone` is the part of it that we are in."""

    def __init__(self, pages: Pages):
        self.pages = pages
        self.zone = "bid"  # bid -> item -> consignees -> between -> item ... -> terms -> end
        self.section = ""
        self.facts: dict[str, FactFound] = {}
        self.more: list[dict[str, Any]] = []
        self.papers: list[RequiredFound] = []
        self.items: list[Item] = []
        self.terms: list[TermFound] = []
        self.links: list[dict[str, Any]] = []
        self.atc_file = False
        self.rows = 0
        self.category = ""
        self._lines: list[str] = []  # the text since the last row, where an item's name can be
        self._early: list[SpecFound] = []  # rows printed between an item's name and its specifications
        self._header: list[tuple[float, str]] = []
        self._beneficiary: tuple[int, list[str]] | None = None

    def fact(self, key: str, value: str | None, page: int, quote: str) -> bool:
        if value is None:
            return False
        self.facts.setdefault(key, FactFound(key=key, value=value, page=page, quote=quote))  # type: ignore[arg-type]
        return True

    def add(self, label: str, value: str, page: int) -> None:
        known = next((m for m in self.more if m["label"] == label[:300]), None)
        if _text(value) and known is None:
            self.more.append({"label": label[:300], "value": value[:2000], "page": page})
        elif known and value[:2000] not in known["value"].split("\n") and len(known["value"]) < 4000:
            known["value"] += f"\n{value[:2000]}"

    # Rows

    def row(self, row: Row) -> None:
        self._end_beneficiary()
        if self.zone in ("bid", "between"):
            self._bid_row(row)
        elif self.zone == "item":
            self._spec_row(row)
        elif self.zone == "consignees":
            self._consignee_row(row)
        elif self.zone == "terms":
            self._term_line(row.page, " | ".join(c.text for c in row.cells))

    def _bid_row(self, row: Row) -> None:
        cells = row.cells
        label = english(cells[0].text)
        key = squash(label)
        if key == "bisrequired" and len(cells) == 2:  # belongs to the item named just above it
            self._early.append(SpecFound(name="BIS required", value=cells[1].text))
            answer = _yes_no(cells[1].text)
            if answer == "yes" and "bis_required" in self.facts and self.facts["bis_required"].value == "no":
                del self.facts["bis_required"]  # one item that needs it is enough
            self.fact("bis_required", answer, row.page, f"{label}: {cells[1].text}")
            return
        self._lines = []
        if self.zone == "between" or len(cells) < 2 or key.startswith(_SKIP):
            return
        known = next((v for start, v in LABELS.items() if key.startswith(start)), None)
        if known is None and key != squash("Document required from seller"):
            heads = [(c.x0, english(c.text)) for c in cells]
            if all(_HINDI.search(c.text) and name for c, (_, name) in zip(cells, heads, strict=True)):
                self._header = heads  # a small table with headings, such as the pre-bid meeting
                return
            if self._header and len(cells) == len(self._header):
                self._small_table(row)
                return
        self._header = []
        if not label or len(cells) != 2:
            return
        self.rows += 1
        value = cells[1].text
        quote = f"{label}: {value}"
        if key == squash("Document required from seller"):
            self._papers(row.page, label, value)
        elif known and self.fact(known[0], known[1](value), row.page, quote):
            if known[0] == "title":
                self.category = squash(value)
        elif key == "required" and squash(self.section) in ("emddetail", "epbgdetail"):
            name = "emd_required" if squash(self.section) == "emddetail" else "epbg_required"
            self.fact(name, _yes_no(value), row.page, f"{self.section} … {quote}")
        else:
            self.add(f"{self.section}: {label}" if self.section else label, value, row.page)

    def _small_table(self, row: Row) -> None:
        values = [(name, c.text) for (_, name), c in zip(self._header, row.cells, strict=True)]
        if squash(values[0][0]).startswith("prebiddate"):
            self.fact("pre_bid_meeting", "\n".join(v for _, v in values if v), row.page, values[0][1])
            return
        for name, value in values:
            self.add(name, value, row.page)

    def _papers(self, page: int, label: str, value: str) -> None:
        for name in paper_names(value):
            self.papers.append(
                RequiredFound(
                    name=name[:300],
                    doc_type=guess_type(name),  # type: ignore[arg-type]
                    mandatory=True,
                    page=page,
                    quote=f"{label} … {name}",
                )
            )

    def _spec_row(self, row: Row) -> None:
        self._lines = []
        texts = [c.text for c in row.cells]
        heading = any(
            squash(english(t)).startswith(("bidrequirement", "specificationparameter")) for t in texts
        )
        if len(texts) in (2, 3) and not heading and self.items and texts[-1] != "View File" and texts[-2]:
            self.items[-1].specs.append(SpecFound(name=texts[-2][:200], value=texts[-1][:500]))

    def _consignee_row(self, row: Row) -> None:
        names = [(c.x0, squash(english(c.text))) for c in row.cells]
        if any(name in CONSIGNEE for _, name in names):
            self._header += names
            return
        if not self.items:
            return
        values: dict[str, str] = {}
        for cell in row.cells:
            above = next((name for x, name in reversed(self._header) if abs(x - cell.x0) <= 3), "")
            if above in CONSIGNEE and cell.text:
                values[CONSIGNEE[above]] = cell.text
        consignees = self.items[-1].consignees
        if "name" in values or not consignees:
            consignees.append(values | {"page": str(row.page)})
        elif "quantity" in values and "quantity" in consignees[-1]:  # a second delivery to the same place
            consignees.append(consignees[-1] | values)
        else:
            consignees[-1].update(values)

    # Lines

    def line(self, line: Line) -> None:
        text = english(line.text)
        name = squash(text)
        if name == squash("Buyer Added Bid Specific Terms and Conditions"):
            self._end_beneficiary()
            self.zone = "terms"
        elif self.zone == "terms":
            if name == "disclaimer":
                self.zone = "end"
            else:
                self._term_line(line.page, clean(line.text))
        elif self.zone == "end":
            return
        elif name == "technicalspecifications":
            self._start_item(line.page)
        elif name == squash("Consignees/Reporting Officer and Quantity"):
            self.zone, self._header = "consignees", []
        elif self.zone in ("bid", "between", "consignees"):
            if self.zone == "consignees" and self.items and self.items[-1].consignees:
                self.zone, self._lines, self._early = "between", [], []
            self._lines.append(line.text)
            if self.zone == "bid":
                self._bid_line(line, text)

    def _bid_line(self, line: Line, text: str) -> None:
        hindi = bool(_HINDI.search(line.text))
        if self._beneficiary and not hindi:
            self._beneficiary[1].append(line.text)
            return
        self._end_beneficiary()
        self._header = []
        if hindi and text.startswith("Beneficiary"):
            self._beneficiary = (line.page, [])
        elif hindi and text.startswith("Bid splitting"):
            self.add("Bid splitting", text.removeprefix("Bid splitting").strip().capitalize(), line.page)
        elif hindi and text:
            self.section = text if re.fullmatch(r"\w+ Detail", text) else ""

    def _end_beneficiary(self) -> None:
        if self._beneficiary:
            page, lines = self._beneficiary
            self.add("Beneficiary for EMD and ePBG", ", ".join(lines), page)
        self._beneficiary = None

    def _start_item(self, page: int) -> None:
        """The name is in the lines above. Only the first item has other text in front of its name."""
        lines = self._lines
        local = next(
            (i for i, t in enumerate(lines) if "Local" in t and re.search(r"\d+% and \d+%", t)), None
        )
        lines = lines[:local] if local is not None else lines
        size = len(lines) if self.items else 1
        if not self.items:
            for count in range(1, min(len(lines), 8) + 1):
                heading = _HEADING.fullmatch(joined := " ".join(lines[-count:]))
                if squash(heading["title"] if heading else joined) in self.category:
                    size = count
        text = clean(" ".join(lines[-size:])) if size else ""
        heading = _HEADING.fullmatch(text)
        item = Item(page, text[:2000], specs=self._early)
        if heading:
            item.title, item.unit = heading["title"], heading["unit"]
            item.quantity = Decimal(heading["quantity"].replace(",", ""))
        self.items.append(item)
        self.zone, self._lines, self._early, self._header = "item", [], [], []

    def _term_line(self, page: int, text: str) -> None:
        heading = re.fullmatch(r"(\d+)\. (.{2,120})", text)
        if heading and int(heading[1]) == len(self.terms) + 1:
            self.terms.append(TermFound(text=heading[2] + ":", page=page))
        elif self.terms:
            self.terms[-1].text += f" {text}"

    def link(self, link: Link) -> None:
        text = link.text
        if "click here" in text.casefold():
            text = "Buyer's added terms (ATC) file"
        elif text == "This Bid is also governed by the General Terms and Conditions":
            text = "GeM's General Terms and Conditions"
        elif text == "As per GeM Category Specification" and self.items:
            text = f"GeM category specification, {self.items[-1].title}"
        elif self.zone == "item" and self.items and text:
            text = f"{text}, {self.items[-1].title}"
        known = next((k for k in self.links if k["url"] == link.url), None)
        if known is None:
            self.links.append({"url": link.url, "page": link.page, "label": text[:300] or None})
        elif known["label"] and known["label"] != text:  # one file for several items
            known["label"] = known["label"].split(",")[0]

    # The end

    def result(self) -> Scan | None:
        self._end_beneficiary()
        if "closes_at" not in self.facts or self.rows < 6:
            return None  # not a bid document in the layout we know
        self._derive()
        kept = []
        for term in self.terms:
            text, files = _ATC_FILE.subn("", term.text)
            self.atc_file |= files > 0
            if files == 0 or not text.strip().endswith(":"):
                kept.append(TermFound(text=clean(text), page=term.page))
        lines = [self._item_found(i) for i in self.items if i.title]
        reading = Reading(
            facts=list(self.facts.values()), items=lines, required_documents=self.papers, added_terms=kept
        )
        return Scan(reading, self.more, self.links, self.atc_file, self._warnings(lines))

    def _derive(self) -> None:
        facts = self.facts
        for amount, needed in (("emd_amount", "emd_required"), ("epbg_percent", "epbg_required")):
            if amount in facts:
                self.fact(needed, "yes", facts[amount].page, facts[amount].quote)
        exemption = (
            "EMD EXEMPTION: The bidder seeking EMD exemption, must submit the valid supporting document"
        )
        if "emd_amount" in facts and (page := self.pages.find(exemption, facts["emd_amount"].page)):
            self.fact("emd_exemption", "yes", page, exemption)
        dated = re.search(r"Dated:\s*(\d\d-\d\d-\d{4})", self.pages.text[0])
        if dated:
            self.fact("published_at", _date(dated[1]), 1, dated[0])
        boq = next((m for m in self.more if m["label"] == "BOQ Title"), None)
        if boq:
            self.fact("bid_type", "boq", boq["page"], f"BOQ Title: {boq['value']}")
        elif self.items and all(i.unit for i in self.items):
            self.fact("bid_type", "product", self.items[0].page, self.items[0].title)
        for page, text in enumerate(self.pages.text, 1):
            if local := _LOCAL.search(clean(text)):
                share = f"{local[1]}% for a Class 1 local supplier, {local[2]}% for Class 2"
                self.add("Local content needed", share, page)
                break
        for term in self.terms:
            if scope := _SCOPE.search(term.text):
                self.fact(
                    "installation_required",
                    "yes" if "installation" in scope[1].casefold() else "no",
                    term.page,
                    f"Scope of supply (Bid price to include all cost components) : {scope[1][:200]}",
                )
        self._derive_delivery()

    def _derive_delivery(self) -> None:
        places = [c for i in self.items for c in i.consignees]
        addresses = list(dict.fromkeys(_place(c) for c in places if _place(c)))
        if not addresses:
            return
        first = next(c for c in places if _place(c))
        page = int(first["page"])
        self.fact("consignees", "\n".join(addresses), page, " … ".join(_parts(first)))
        states = {state_of(a) for a in addresses}
        ministry = self.facts.get("ministry")
        if len(states) == 1 and (state := states.pop()):
            self.fact("state", state, page, first.get("address") or first["name"])
        elif states <= {None} and ministry and ministry.value in PINS:  # a state's own department
            self.fact("state", ministry.value, ministry.page, ministry.quote)
        days = sorted({int(c["days"]) for c in places if re.fullmatch(r"\d{1,4}", c.get("days", ""))})
        if days:
            spread = f"{days[0]} days" if len(days) == 1 else f"{days[0]} to {days[-1]} days"
            of = next(c for c in places if c.get("days") == str(days[0]))
            quote = " … ".join([*_parts(of), f"{of.get('quantity', '')} {of.get('start', '')} {of['days']}"])
            self.fact("delivery_period", spread, int(of["page"]), quote)
        starts = {c["start"] for c in places if c.get("start")}
        if starts:
            self.add("Delivery can start after (days)", ", ".join(sorted(starts, key=len)), page)

    @staticmethod
    def _item_found(item: Item) -> ItemFound:
        counts = [q for c in item.consignees if (q := _number(c.get("quantity", "")))]
        quantity = item.quantity
        if quantity is None and counts and len(counts) == len(item.consignees):
            quantity = sum(map(Decimal, counts), Decimal(0))
        days = [int(c["days"]) for c in item.consignees if re.fullmatch(r"\d{1,4}", c.get("days", ""))]
        many = len(item.consignees) > 1
        places = [
            _place(c) + (f" ({c['quantity']})" if many and "quantity" in c else "") for c in item.consignees
        ]
        return ItemFound(
            title=item.title,
            description="",
            quantity="" if quantity is None else format(quantity.normalize(), "f"),
            unit=item.unit,
            consignee="\n".join(p for p in places if p),
            delivery_days=str(min(days)) if days else "",
            specs=item.specs,
            page=item.page,
        )

    def _warnings(self, lines: list[ItemFound]) -> list[str]:
        """What a person should look at, because the document did not add up or a main detail is missing."""
        out = []
        missing = [FACTS[k][1].lower() for k in ("title", "quantity", "ministry") if k not in self.facts]
        if not self.papers:
            missing.append("documents the seller must give")
        if not lines:
            missing.append("list of items")
        if missing:
            out.append(f"Not found in this PDF: {', '.join(missing)}.")
        known = [Decimal(i.quantity) for i in lines if i.quantity]
        total = self.facts.get("quantity")
        if total and known and len(known) == len(lines) and sum(known) != Decimal(total.value):
            out.append(f"The items add up to {sum(known):f}, but the bid's quantity is {total.value}.")
        return out


def _parts(consignee: dict[str, str]) -> list[str]:
    return [consignee[k] for k in ("name", "address") if consignee.get(k)]


def _place(consignee: dict[str, str]) -> str:
    return ", ".join(_parts(consignee))


def scan(data: bytes, pages: Pages) -> Scan | None:
    """Everything in a GeM bid PDF, or None when it does not have GeM's layout."""
    reader = _Reader(pages)
    for event in read_events(data):
        if isinstance(event, Row):
            reader.row(event)
        elif isinstance(event, Line):
            reader.line(event)
        else:
            reader.link(event)
    return reader.result()


# --- saving ----------------------------------------------------------------------------------------


def scans(db: Session, bid_id: int) -> dict[str, dict[str, Any]]:
    """What came out of each file of this bid that was read in full, by file id."""
    query = select(BidSourceDetails.data).where(
        BidSourceDetails.bid_id == bid_id, BidSourceDetails.source == PDF
    )
    return (db.scalar(query) or {}).get("scans", {})


def scan_file(db: Session, bid: Bid, file: StoredFile, actor: User) -> dict[str, Any]:
    """Read the whole file and save what it says. The file is kept whatever happens. The caller commits."""
    if done := scans(db, bid.id).get(str(file.id)):
        return done
    try:
        with db.begin_nested():
            return _scan_file(db, bid, file, actor)
    except AppError as exc:
        return {"problem": exc.message}
    except Exception:
        log.exception("could not read file %s", file.id)
        return {"problem": "This PDF could not be read. The file is kept."}


def _scan_file(db: Session, bid: Bid, file: StoredFile, actor: User) -> dict[str, Any]:
    data = get_storage().read(file.storage_key)
    pages = Pages(data)
    if (number := pages.bid_number()) and number != bid.bid_number:
        raise AppError(f"This PDF is for {number}, so nothing was read from it.")
    found = scan(data, pages)
    if found is None and pages.scanned:
        raise AppError("This PDF is a scan. The app reads it by OCR, and you check what it finds.")
    if found is None:
        raise AppError("This PDF does not have GeM's usual bid layout, so only the file was kept.")
    counts = {
        "pages": len(pages),
        "details": len(found.reading.facts) + len(found.more),
        "items": len(found.reading.items),
        "papers": len(found.reading.required_documents),
        "terms": len(found.reading.added_terms),
        "atc_file": found.atc_file,
        "warnings": found.warnings,
        "scanned": pages.scanned,
        "at": utcnow().isoformat(),
    }
    apply_reading(
        db,
        bid,
        file_id=file.id,
        actor=actor,
        by=SCAN,
        found=found.reading,
        pages=pages,
        links=found.links,
        extra={
            "more": found.more or None,
            "scans": {**scans(db, bid.id), str(file.id): counts},
        },
    )
    return counts
