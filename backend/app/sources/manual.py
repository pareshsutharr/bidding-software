"""Bids uploaded by hand: one PDF per bid, or a CSV/XLSX list."""

import csv
import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import openpyxl
import pypdfium2 as pdfium

from app.bids import BID_NUMBER
from app.errors import AppError
from app.pdfs import pdf_lock
from app.timezone import END_OF_DAY, IST

MAX_XLSX_UNPACKED = 60 * 1024 * 1024
MAX_SCAN = 100_000  # rows looked at, blank ones too: a tiny file can claim to have billions of rows
MAX_COLUMNS = 200

# Column headings we accept, compared after removing case, spaces and punctuation.
HEADINGS = {
    "bid_number": ("bidnumber", "bidno", "gembidno", "gembidnumber", "bidid"),
    "title": ("item", "items", "title", "itemname", "description"),
    "category": ("category", "itemcategory"),
    "ministry": ("ministry", "ministrystatename"),
    "department": ("department", "departmentname"),
    "organisation": ("organisation", "organization", "organisationname", "organizationname", "buyer"),
    "state": ("state",),
    "city": ("city", "district"),
    "quantity": ("quantity", "qty", "totalquantity"),
    "estimated_value": ("estimatedvalue", "estimatedbidvalue", "bidvalue", "value"),
    "emd_amount": ("emd", "emdamount"),
    "bid_type": ("bidtype", "type"),
    "reverse_auction": ("reverseauction", "ra", "bidtora"),
    "published_at": ("published", "publishedon", "startdate", "bidstartdate"),
    "closes_at": ("closes", "closingtime", "enddate", "bidenddate", "bidenddatetime", "closingdate"),
}
_ALIASES = {alias: field for field, aliases in HEADINGS.items() for alias in aliases}
TEMPLATE_HEADINGS = {
    "bid_number": "Bid number",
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
DATE_FORMATS = (
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y %I:%M %p",
    "%d-%m-%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
)


class UnreadableFile(AppError):
    pass


class BidNumberNotFound(AppError):
    pass


def parse_date(value: Any, end_of_day: bool = False) -> Any:
    """Day-first dates in IST. Returns the input unchanged if unclear, so validation reports it."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=IST) if value.tzinfo is None else value
    if isinstance(value, date):
        value = value.isoformat()
    if not isinstance(value, str):
        return value
    text = re.sub(r"\s+", " ", value.strip().replace("/", "-").replace(".", "-"))
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)  # noqa: DTZ007
        except ValueError:
            continue
        if end_of_day and "%H" not in fmt and "%I" not in fmt:
            parsed = datetime.combine(parsed, END_OF_DAY)
        return parsed.replace(tzinfo=IST)
    return value


def parse_number(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, str):
        return re.sub(r"^(₹|Rs\.?|INR)\s*|[,\s]", "", value.strip(), flags=re.IGNORECASE)
    return value


def parse_yes_no(value: Any) -> Any:
    if isinstance(value, str):
        return {"yes": True, "y": True, "true": True, "no": False, "n": False, "false": False}.get(
            value.strip().lower(), value
        )
    return value


def convert_row(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field, value in row.items():
        if value is None or (isinstance(value, str) and value.strip().lower() in ("", "na", "n/a", "-")):
            continue
        if field in ("published_at", "closes_at"):
            value = parse_date(value, end_of_day=field == "closes_at")
        elif field in ("quantity", "estimated_value", "emd_amount"):
            value = parse_number(value)
        elif field == "reverse_auction":
            value = parse_yes_no(value)
        elif field == "bid_type":
            value = str(value).strip().lower()
        else:
            value = str(value)
        out[field] = value
    return out


def limited(rows: Iterable[Iterable[Any]]) -> Iterator[list[Any]]:
    for number, row in enumerate(rows, 1):
        cells = list(row)
        if number > MAX_SCAN:
            raise UnreadableFile(
                "The file goes on for too many rows. Copy only the list into a new sheet and try again."
            )
        if len(cells) > MAX_COLUMNS and any(c not in (None, "") for c in cells[MAX_COLUMNS:]):
            raise UnreadableFile(f"The file has more than {MAX_COLUMNS} columns.")
        yield cells[:MAX_COLUMNS]


def csv_rows(data: bytes) -> Iterator[list[Any]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UnreadableFile("The CSV file is not in UTF-8. Save it as 'CSV UTF-8' and try again.") from None
    yield from limited(csv.reader(io.StringIO(text, newline="")))


def open_xlsx(data: bytes) -> openpyxl.Workbook:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_XLSX_UNPACKED:
                raise UnreadableFile("The spreadsheet is too large when unpacked.")
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except UnreadableFile:
        raise
    except Exception as exc:
        raise UnreadableFile("The spreadsheet could not be opened. It may be damaged.") from exc


def sheet_rows(sheet: Any) -> Iterator[list[Any]]:
    # With a highest row, the library stops at a far-away row instead of filling the gap before it.
    yield from limited(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS + 1, max_row=MAX_SCAN + 1))


def xlsx_rows(data: bytes) -> Iterator[list[Any]]:
    yield from sheet_rows(open_xlsx(data).worksheets[0])


class ManualListSource:
    key = "manual_upload"
    is_mock = False

    def __init__(self, data: bytes, is_xlsx: bool, max_rows: int):
        self.data, self.is_xlsx, self.max_rows = data, is_xlsx, max_rows

    def fetch(self) -> Iterator[dict[str, Any]]:
        rows = xlsx_rows(self.data) if self.is_xlsx else csv_rows(self.data)
        header = next(rows, None)
        if header is None:
            raise UnreadableFile("The file is empty.")
        columns = [_ALIASES.get(re.sub(r"[^a-z]", "", str(h or "").lower())) for h in header]
        named = [c for c in columns if c]
        if "bid_number" not in named:
            raise UnreadableFile("No 'Bid number' column was found in the first row.")
        if duplicates := {c for c in named if named.count(c) > 1}:
            names = ", ".join(TEMPLATE_HEADINGS[d] for d in sorted(duplicates))
            raise UnreadableFile(f"More than one column was read as: {names}. Keep only one of each.")
        count = 0
        for row in rows:
            if all(v is None or str(v).strip() == "" for v in row):
                continue
            count += 1
            if count > self.max_rows:
                raise UnreadableFile(
                    f"The list has more than {self.max_rows:,} rows. Split it and try again."
                )
            yield convert_row({c: v for c, v in zip(columns, row, strict=False) if c})


class ManualPdfSource:
    """Reads only the bid number. app.gem_pdf then reads the rest."""

    key = "manual_upload"
    is_mock = False

    def __init__(self, data: bytes):
        self.data = data

    def fetch(self) -> Iterator[dict[str, Any]]:
        yield {"bid_number": find_bid_number(self.data)}


def find_bid_number(data: bytes) -> str:
    """The bid number on the first pages. Asks a person when it is absent or ambiguous."""
    with pdf_lock:
        return _find_bid_number(data)


def _find_bid_number(data: bytes) -> str:
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise UnreadableFile("The PDF could not be opened. It may be damaged or password protected.") from exc
    try:
        for index in range(min(len(document), 3)):
            text = document[index].get_textpage().get_text_bounded()
            # Numbers can wrap over a line, so ignore white space around the slashes.
            found = set(BID_NUMBER.findall(re.sub(r"\s*/\s*", "/", text.upper())))
            if len(found) == 1:
                return found.pop()
            if found:
                raise BidNumberNotFound("More than one bid number appears in this PDF. Enter the right one.")
    finally:
        document.close()
    raise BidNumberNotFound("No bid number was found in this PDF. Enter it to continue.")
