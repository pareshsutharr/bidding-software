"""The worker looks into files by itself, and what it finds waits for a person.

- A paper of ours: until when it is valid, if the paper says so.
- A buyer's file with scanned pages: the words of those pages, and in them the bid number, values that we know
  from GeM's labels, and lines that look like specifications.

Nothing here is filled in, and nothing is sent anywhere. What a page says is data, never an instruction.
"""

import logging
import re
import threading
from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import ocr
from app.bid_files import read_in_full
from app.bids import canonical
from app.db import SessionLocal, utcnow
from app.details import FACTS
from app.errors import AppError
from app.gem_pdf import LABELS, english
from app.models import (
    BidDocument,
    CompanyDocument,
    CompanyDocumentVersion,
    FileText,
    StoredFile,
    UploadItem,
)
from app.ocr import PageText
from app.paper_dates import as_data, find_dates
from app.reading import convert, no_emails, squash
from app.storage import get_storage

log = logging.getLogger("file_texts")
LEASE = timedelta(minutes=15)
TRIES = 3
LOOK_SECONDS = 4
FAILED = "The app could not look into this file. Open it and look yourself."


# --- the work --------------------------------------------------------------------------------------


def run(stop: threading.Event) -> None:
    """In a thread of its own, until the worker stops."""
    if not ocr.available():
        log.warning("Tesseract is not installed here, so no file is read by OCR")
        return
    while not stop.is_set():
        try:
            worked = read_next()
        except Exception:
            log.exception("could not look into a file")
            worked = False
        if not worked:
            stop.wait(LOOK_SECONDS)


def _next(db: Session) -> tuple[StoredFile, bool, bool, int] | None:
    """Take the newest file that nobody has looked into: (file, is a paper, is a buyer's file, attempt)."""
    now = utcnow()
    is_paper = (
        select(CompanyDocumentVersion.id)
        .join(CompanyDocument, CompanyDocument.id == CompanyDocumentVersion.document_id)
        .where(
            CompanyDocumentVersion.file_id == StoredFile.id,
            CompanyDocumentVersion.version_no == CompanyDocument.version_no,
            CompanyDocument.archived_at.is_(None),
        )
        .exists()
    )
    is_buyers = or_(
        select(BidDocument.id).where(BidDocument.file_id == StoredFile.id, ~read_in_full().exists()).exists(),
        select(UploadItem.id)
        .where(UploadItem.file_id == StoredFile.id, UploadItem.status == "needs_bid_number")
        .exists(),
    )
    left_behind = and_(FileText.status == "reading", FileText.started_at < now - LEASE)
    free = or_(FileText.status == "done", left_behind)
    row = db.execute(
        select(StoredFile, is_paper, is_buyers)
        .outerjoin(FileText, FileText.file_id == StoredFile.id)
        .where(
            StoredFile.removed_at.is_(None),
            or_(FileText.file_id.is_(None), free),
            or_(and_(is_paper, FileText.dates.is_(None)), and_(is_buyers, FileText.scans.is_(None))),
        )
        .order_by(StoredFile.id.desc())
        .limit(1)
    ).first()
    if row is None:
        db.rollback()
        return None
    file, paper, buyers = row
    attempt = db.scalar(
        insert(FileText)
        .values(file_id=file.id, company_id=file.company_id, status="reading", attempts=1, started_at=now)
        .on_conflict_do_update(
            index_elements=["file_id"],
            set_={"status": "reading", "attempts": FileText.attempts + 1, "started_at": now},
            where=free,
        )
        .returning(FileText.attempts)
    )
    db.commit()
    return (file, paper, buyers, attempt) if attempt else None  # else another worker was faster


def read_next(factory: Callable[[], Session] = SessionLocal) -> bool:
    """Look into one file. Returns whether there was one."""
    with factory() as db:
        found = _next(db)
        if found is None:
            return False
        file, paper, buyers, attempt = found
        file_id, key, content_type = file.id, file.storage_key, file.content_type
    values: dict[str, Any]
    try:
        if attempt > TRIES:
            raise AppError(FAILED)
        pages = ocr.read_pages(get_storage().read(key), content_type)
        values = {"status": "done", "attempts": 0, "error": None, "pages": len(pages)}
        if paper:
            values["dates"] = no_emails(
                {"found": as_data(find_dates(pages)), "unclear": [p.number for p in pages if not p.clear]}
            )
        if buyers:
            values["scans"] = [_scan(p) for p in pages if p.ocr]
    except AppError as exc:
        values = {"status": "failed", "error": exc.message}
    except Exception:
        log.exception("could not look into file %s", file_id)
        if attempt < TRIES:
            return True  # tried again when the lease runs out
        values = {"status": "failed", "error": FAILED}
    with factory() as db:
        db.execute(update(FileText).where(FileText.file_id == file_id).values(read_at=utcnow(), **values))
        db.commit()
    return True


# OCR often puts spaces into an address, so everything around the @ goes.
_EMAIL = re.compile(r"\S+\s?@\s?\S+(?:\s?\.\s?(?:in|com|org|net|gov|nic|co)\b)*", re.IGNORECASE)


def _scan(page: PageText) -> dict[str, Any]:
    text = _EMAIL.sub("[email address left out]", page.text)
    return {"page": page.number, "text": text[:20_000], "clear": page.clear}


# --- what the words of a scan can tell -------------------------------------------------------------

_NUMBER = re.compile(r"GEM\s*/\s*(20\d\d)\s*/\s*([A-Z]{1,3}|8)\s*/\s*([\dOIl]{4,10})\b")


def number_in(scans: list[dict[str, Any]]) -> str | None:
    """The bid number on the first scanned pages, if there is just one. OCR mixes up B and 8, O and 0."""
    found = set()
    for scan in scans[:3]:
        for year, kind, number in _NUMBER.findall(scan["text"]):
            digits = number.translate(str.maketrans("OIl", "011"))
            found.add(f"GEM/{year}/{'B' if kind == '8' else kind}/{digits}")
    return found.pop() if len(found) == 1 else None


def _pairs(scan: dict[str, Any]) -> Iterable[tuple[str, str, str]]:
    """(name, value, the whole line) of each line that is a row of a table or written as "Name: value"."""
    for line in scan["text"].splitlines():
        cells = [c for part in re.split(r"\s{3,}|\s*\|\s*", line) if (c := part.strip(" |:;_-~"))]
        if len(cells) > 1 and re.fullmatch(r"\(?(?:\d{1,3}|[ivx]{1,4}|[a-z])[.)]*", cells[0], re.IGNORECASE):
            cells = cells[1:]  # the number of the row
        if len(cells) == 1:
            halves = re.split(r"\s*:\s*-?\s*|\s+[-–]\s+", cells[0], maxsplit=1)
            cells = [h for h in halves if h]
        if len(cells) in (2, 3):
            name = re.sub(r"^\(?(?:\d{1,3}|[ivx]{1,4}|[a-z])[.)]+\s*", "", cells[0], flags=re.IGNORECASE)
            yield name.strip(" .:"), " ".join(cells[1:]), " ".join(line.split())


def _known(name: str) -> tuple[str, Callable[[str], str | None]] | None:
    label = squash(english(name))
    return next((v for start, v in LABELS.items() if label.startswith(start) and len(label) <= 60), None)


def facts_in(files: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    """Values behind GeM's own labels, in the form of a source of details. None of them counts as checked."""
    values: dict[str, Any] = {}
    evidence: dict[str, Any] = {}
    for file_id, scans in files.items():
        for scan in scans:
            for name, text, line in _pairs(scan):
                known = _known(name)
                if known is None or known[0] in values:
                    continue
                key, read = known
                value = convert(FACTS[key][2], read(text) or "")
                if value is None:
                    continue
                values[key] = canonical(value)
                evidence[key] = {
                    "page": scan["page"], "quote": line[:500], "checked": False, "file_id": file_id,
                }  # fmt: skip
    return {**values, "evidence": evidence} if values else {}


_NOT_A_SPEC = re.compile(
    r"^(?:s(?:r|l)?\.? ?no|name|parameters?|specifications?|descriptions?|items?|particulars?|features?|page"
    r"|total|annexures?|appendix)\b"
    r"|^(?:schedule|section|chapter|clause)$"
    r"|^(?:schedule|section|chapter|part|clause|table|form)[ -]*(?:[a-z]|\d+|[ivx]+)$"
    r"|\b(?:date|dated|ref|reference|phone|mobile|tel|telephone|fax|e-?mail|address|subject|sub|signature|sign|to"
    r"|from|bid|tender|gem|note|website|gstin?|pan|department|ministry|office|officer|contact)\b",
    re.IGNORECASE,
)


def specs_in(scans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lines such as "Seat width: 450 mm". A person corrects them before they are put on an item."""
    found: dict[str, dict[str, Any]] = {}
    for scan in scans:
        for name, value, _ in _pairs(scan):
            letters = len(re.sub(r"[^A-Za-z\u0900-\u097f]", "", name))
            if 3 <= letters and len(name) <= 80 and value and not (_NOT_A_SPEC.search(name) or _known(name)):
                found.setdefault(
                    squash(name), {"name": name.replace(":", " "), "value": value[:500], "page": scan["page"]}
                )
    return list(found.values())[:100]


def of_bid(db: Session, bid_id: int) -> dict[int, FileText | None]:
    """The files of a bid that need a look by OCR, by file id. None: the worker has not looked yet."""
    rows = db.execute(
        select(BidDocument.file_id, FileText)
        .join(StoredFile, StoredFile.id == BidDocument.file_id)
        .outerjoin(FileText, FileText.file_id == BidDocument.file_id)
        .where(BidDocument.bid_id == bid_id, StoredFile.removed_at.is_(None), ~read_in_full().exists())
        .order_by(BidDocument.id)
    ).all()
    return {file_id: row if row and _looked(row) else None for file_id, row in rows}


def _looked(row: FileText) -> bool:
    return row.status == "failed" or row.scans is not None


def bid_facts(db: Session, bid_id: int) -> dict[str, Any]:
    return facts_in({i: row.scans for i, row in of_bid(db, bid_id).items() if row and row.scans})
