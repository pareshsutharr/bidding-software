"""Which of our documents answers each requirement of a bid, and what is still missing."""

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app import audit
from app.db import utcnow
from app.doctypes import DOC_TYPES
from app.errors import AppError, Conflict
from app.models import (
    Bid,
    BidRequirement,
    CompanyDocument,
    RequirementDocument,
    StoredFile,
    SubmissionPackage,
    User,
)
from app.pdfs import PDF, join
from app.reading import squash
from app.sources.manual import IST
from app.storage import get_storage, store_original

# These kinds are too broad: two "declarations" are rarely the same paper, so the names must agree too.
BROAD = {"other", "membership", "undertaking", "experience", "past_performance", "test_report", "bank"}
SOON_DAYS = 30


def today() -> date:
    return utcnow().astimezone(IST).date()


def needed_until(bid: Bid) -> date:
    """A document must still be valid on the day the bid closes (or today, if that is later)."""
    closes = bid.closes_at.astimezone(IST).date() if bid.closes_at else today()
    return max(closes, today())


def expiry_state(document: CompanyDocument, on: date | None = None) -> str:
    """valid | soon | expired | none (never expires) | unknown (nobody has entered it)"""
    if document.no_expiry:
        return "none"
    if document.expires_on is None:
        return "unknown"
    if document.expires_on < (on or today()):
        return "expired"
    return "soon" if (document.expires_on - today()).days <= SOON_DAYS else "valid"


@dataclass
class Match:
    status: str  # available | confirm | expired | missing | not_needed
    note: str
    links: list[RequirementDocument] = field(default_factory=list)
    suggestion: CompanyDocument | None = None
    sure: bool = False  # the same kind of paper and still valid, so one look is enough

    @property
    def done(self) -> bool:
        return self.status in ("available", "not_needed")


# Words in the name of nearly every paper. They say nothing about which one it is.
COMMON = re.compile(r"\b(certificates?|documents?|copy|copies|letters?|proofs?|details?|of|the|for|and)\b")


@lru_cache(maxsize=20_000)  # the same few names come back on every bid
def _alike(a: str, b: str) -> float:
    """0 to 1. The order of the words does not matter."""
    first, second = (
        squash("".join(sorted(re.findall(r"[^\W_]+", COMMON.sub(" ", n.casefold()))))) for n in (a, b)
    )
    return SequenceMatcher(None, first, second).ratio() if first and second else 0.0


def _words(text: str) -> set[str]:
    """The words that can name a product: towels and towel are the same."""
    return {w.removesuffix("s") for w in re.findall(r"[^\W\d_]{4,}", text.casefold())}


def suggest(
    requirement: BidRequirement, bid: Bid, library: list[CompanyDocument]
) -> tuple[CompanyDocument, str, bool] | None:
    """The library document that most likely answers this, the reason, and whether nothing speaks against
    it. A person must confirm it in any case."""
    options = []
    products = _words(f"{bid.title or ''} {bid.category or ''}") - _words(requirement.name)
    for document in library:
        if document.bid_id not in (None, bid.id):
            continue
        product = len(products & _words(document.title))
        name = _alike(requirement.name, document.title)
        sure = False
        if document.doc_type == requirement.doc_type and requirement.doc_type not in BROAD:
            if requirement.doc_type == "office_proof" and bid.state:
                if (document.state or "").casefold() != bid.state.casefold():
                    continue
            why, sure = f"Same kind: {DOC_TYPES[document.doc_type].label}", True
            if document.doc_type == "oem_authorisation" and not product:
                why, sure = f"{why}. Check that it covers this product", False
        elif document.doc_type == requirement.doc_type and requirement.doc_type in (
            "experience",
            "past_performance",
        ):
            why = "Same kind. Check that the work is similar to this bid"
        elif name >= 0.6 and (document.doc_type in BROAD or requirement.doc_type in BROAD):
            why = "The names are alike"
        else:
            continue
        current = expiry_state(document, needed_until(bid)) != "expired"
        # The right product comes before a valid date: a sofa letter is no use for towels.
        rank = (document.bid_id == bid.id, product, current, name, document.id)
        options.append((rank, document, why, sure and current))
    if not options:
        return None
    _, document, why, sure = max(options, key=lambda o: o[0])
    return document, why, sure


def match(requirement: BidRequirement, bid: Bid, library: list[CompanyDocument]) -> Match:
    if requirement.not_needed_reason:
        return Match("not_needed", requirement.not_needed_reason)
    links = [link for link in requirement.links if link.document.archived_at is None]
    if not links:
        if found := suggest(requirement, bid, library):
            return Match("confirm", found[1], suggestion=found[0], sure=found[2])
        return Match("missing", "No document in the library fits")
    if changed := [link for link in links if link.version_no != link.document.version_no]:
        return Match(
            "confirm", f"'{changed[0].document.title}' has a new version", links, changed[0].document
        )
    until = needed_until(bid)
    for link in links:
        if expiry_state(link.document, until) == "expired":
            when = link.document.expires_on
            what = "has expired" if when < today() else f"expires on {when:%d %b %Y}, before this bid closes"
            return Match("expired", f"'{link.document.title}' {what}", links)
    notes = []
    if any(expiry_state(link.document) == "unknown" for link in links):
        notes.append("Expiry date not entered")
    if any(link.document.verified_at is None for link in links):
        notes.append("Not verified")
    return Match("available", ". ".join(notes), links)


def library(db: Session, company_id: int, bid_ids: list[int]) -> list[CompanyDocument]:
    return list(
        db.scalars(
            select(CompanyDocument)
            .where(
                CompanyDocument.company_id == company_id,
                CompanyDocument.archived_at.is_(None),
                or_(CompanyDocument.bid_id.is_(None), CompanyDocument.bid_id.in_(bid_ids)),
            )
            .order_by(CompanyDocument.id)
        )
    )


def check(db: Session, bids: list[Bid]) -> dict[int, list[tuple[BidRequirement, Match]]]:
    """Every requirement of these bids (all of one company) with its match."""
    out: dict[int, list[tuple[BidRequirement, Match]]] = {b.id: [] for b in bids}
    if not bids:
        return out
    by_id = {b.id: b for b in bids}
    papers = library(db, bids[0].company_id, list(by_id))
    rows = db.scalars(
        select(BidRequirement).where(BidRequirement.bid_id.in_(by_id)).order_by(BidRequirement.id)
    )
    for row in rows:
        out[row.bid_id].append((row, match(row, by_id[row.bid_id], papers)))
    return out


def document_changed(db: Session, document_id: int) -> None:
    """Bids that used this document must have their documents checked again."""
    using = (
        select(BidRequirement.bid_id)
        .join(RequirementDocument, RequirementDocument.requirement_id == BidRequirement.id)
        .where(RequirementDocument.document_id == document_id)
    )
    db.execute(update(Bid).where(Bid.id.in_(using)).values(documents_ready_at=None))


def fingerprint(rows: list[tuple[BidRequirement, Match]]) -> str:
    used = [
        [r.id, r.name, r.doc_type, r.mandatory, r.not_needed_reason]
        + [[link.document_id, link.version_no] for link in r.links]
        for r, _ in rows
    ]
    return hashlib.sha256(json.dumps(used).encode()).hexdigest()


def open_items(rows: list[tuple[BidRequirement, Match]]) -> list[str]:
    """What stops a package from being made: compulsory documents not settled, or any unsettled choice."""
    return [r.name for r, m in rows if not m.done and (r.mandatory or m.links)]


def ready_to_pack(rows: list[tuple[BidRequirement, Match]]) -> bool:
    return not open_items(rows) and any(m.status == "available" for _, m in rows)


def latest_package(db: Session, bid_id: int) -> SubmissionPackage | None:
    return db.scalar(
        select(SubmissionPackage)
        .where(SubmissionPackage.bid_id == bid_id)
        .order_by(SubmissionPackage.version_no.desc())
        .limit(1)
    )


def still_current(package: SubmissionPackage, rows: list[tuple[BidRequirement, Match]]) -> bool:
    return package.fingerprint == fingerprint(rows) and not open_items(rows)


def finish_papers(db: Session, bid: Bid, user: User) -> None:
    """Join the confirmed papers into the package. If the last package is still right, say so again.
    The caller holds the lock on the bid and commits."""
    rows = check(db, [bid])[bid.id]
    if not rows:
        raise Conflict("This bid has no requirements yet. Read its PDF or add them by hand.")
    if waiting := open_items(rows):
        raise Conflict(f"Not settled yet: {', '.join(waiting[:5])}{' and more' if len(waiting) > 5 else ''}.")
    if not ready_to_pack(rows):
        raise Conflict("There is no confirmed document to put in a package.")
    last = latest_package(db, bid.id)
    if last and still_current(last, rows):
        if bid.documents_ready_at is not None:
            raise Conflict(f"Nothing has changed since version {last.version_no}.")
        # The bid was sent back or its terms changed. The person confirms the same papers again.
        action, details = "bid.package_confirmed", {"version": last.version_no}
    else:
        package = build_package(db, bid, rows, user, last.version_no + 1 if last else 1)
        action, details = "bid.package_made", {"version": package.version_no, "pages": package.pages}
    bid.documents_ready_at = utcnow()
    audit.record(
        db, company_id=bid.company_id, actor_id=user.id, action=action, bid_id=bid.id, details=details
    )


MAX_SECTION = 150 * 1024 * 1024  # joining holds a whole section in memory


def build_package(
    db: Session, bid: Bid, rows: list[tuple[BidRequirement, Match]], user: User, version_no: int
) -> SubmissionPackage:
    """One PDF for each section, made from the confirmed documents. The caller has checked them."""
    groups: dict[str, dict[int, CompanyDocument]] = {}
    for kind in DOC_TYPES.values():
        for requirement, found in rows:
            if found.status == "available" and DOC_TYPES[requirement.doc_type] is kind:
                section = groups.setdefault(kind.section, {})
                for link in found.links:
                    section.setdefault(link.document_id, link.document)
    storage = get_storage()
    sections: list[dict[str, Any]] = []
    for name, papers in groups.items():
        if sum(d.current.file.size_bytes for d in papers.values()) > MAX_SECTION:
            raise AppError(f"The papers for '{name}' are over 150 MB together. Upload smaller copies.")
    for number, (name, papers) in enumerate(groups.items(), 1):
        files = [
            (d.title, storage.read(d.current.file.storage_key), d.current.file.content_type)
            for d in papers.values()
        ]
        data, pages = join(files)
        safe = "".join(c if c.isalnum() or c in " -" else "" for c in name)
        filename = f"{number:02d} {safe}.pdf"
        stored = _store(db, user, filename, data)
        sections.append(
            {
                "name": name,
                "file_id": stored.id,
                "filename": filename,
                "pages": sum(pages),
                "size_bytes": len(data),
                "documents": [
                    {"title": d.title, "version_no": d.version_no, "pages": p}
                    for d, p in zip(papers.values(), pages, strict=True)
                ],
            }
        )
    package = SubmissionPackage(
        company_id=bid.company_id,
        bid_id=bid.id,
        version_no=version_no,
        pages=sum(s["pages"] for s in sections),
        document_count=len({i for papers in groups.values() for i in papers}),
        sections=sections,
        fingerprint=fingerprint(rows),
        created_by=user.id,
    )
    db.add(package)
    return package


def _store(db: Session, user: User, filename: str, data: bytes) -> StoredFile:
    return store_original(db, user, filename, PDF, io.BytesIO(data))
