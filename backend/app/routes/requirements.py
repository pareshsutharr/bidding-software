"""One bid's documents: reading the PDF, what the buyer asks for, our letter, and the final package."""

import io
import tempfile
import zipfile
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import ai_reader, audit, file_texts, flow, jobs
from app.ai_reader import Wait, queue_read, reads_today
from app.bid_files import GONE, removed_files
from app.bids import MANUAL_EDIT, BidRecord, apply_record, attach_document, lock_bid, not_hidden
from app.db import get_db, utcnow
from app.details import FACTS, OCR, PDF, correct_fact
from app.doctypes import DOC_TYPES
from app.documents import (
    Match,
    check,
    expiry_state,
    finish_papers,
    needed_until,
    open_items,
    still_current,
)
from app.errors import AppError, Conflict, NotFound
from app.gem_pdf import scan_file, scans
from app.models import (
    Bid,
    BidDocument,
    BidLetter,
    BidRequirement,
    BidSourceDetails,
    Company,
    CompanyDocument,
    DocumentRead,
    Letterhead,
    RequirementDocument,
    StoredFile,
    SubmissionPackage,
    User,
)
from app.pdfs import PDF as PDF_TYPE
from app.pdfs import inspect, letter
from app.permissions import Permission
from app.reading import convert
from app.routes.catalogue import about_money
from app.routes.documents import TypeKey, add_document, read_upload, uploaded
from app.security import require
from app.storage import get_storage, store_original
from app.workflow import CAN_BE_MISSED

router = APIRouter(prefix="/api", tags=["requirements"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Db = Annotated[Session, Depends(get_db)]
MAX_REQUIREMENTS = 200


def _bid(db: Session, user: User, bid_id: int) -> Bid:
    bid = db.scalar(select(Bid).where(Bid.id == bid_id, Bid.company_id == user.company_id))
    if bid is None:
        raise NotFound("Bid not found.")
    return bid


def _log(db: Session, user: User, bid_id: int, action: str, **details: Any) -> None:
    audit.record(
        db, company_id=user.company_id, actor_id=user.id, action=action, bid_id=bid_id, details=details
    )


# --- reading the bid PDF ---------------------------------------------------------------------------


class ReadOut(BaseModel):
    id: int
    file_id: int
    status: str
    error: str | None
    model: str | None
    pages: int | None
    cost_usd: Decimal | None
    created_at: datetime
    finished_at: datetime | None


class ScannedPage(BaseModel):
    page: int
    text: str
    clear: bool  # False: OCR was not sure, so look at the page


class ScannedFile(BaseModel):
    """The words of the scanned pages of one file, read by OCR. A person checks them against the file."""

    file_id: int
    filename: str
    waiting: bool
    problem: str | None
    pages: list[ScannedPage]
    specs: list[dict[str, Any]]  # name, value, page


@router.get("/bids/{bid_id}/scanned")
def scanned(bid_id: int, user: Viewer, db: Db) -> list[ScannedFile]:
    _bid(db, user, bid_id)
    files = file_texts.of_bid(db, bid_id)
    query = select(StoredFile.id, StoredFile.filename).where(StoredFile.id.in_(files))
    names = {file_id: name for file_id, name in db.execute(query)}
    out = []
    for file_id, row in files.items():
        pages = (row.scans if row else None) or []
        problem = row.error if row and row.scans is None else None
        if row and not pages and not problem:
            continue  # every page has text of its own
        specs = [s for s in file_texts.specs_in(pages) if not about_money(s["name"])]
        out.append(
            ScannedFile(
                file_id=file_id, filename=names[file_id], waiting=row is None, problem=problem,
                pages=[ScannedPage(**p) for p in pages], specs=specs,
            )
        )  # fmt: skip
    return out


class ReadsOut(BaseModel):
    items: list[ReadOut]  # the latest AI reading of each file
    scans: dict[str, dict[str, Any]]  # what was read from GeM's own layout, by file id
    available: bool  # whether the AI reader is set up
    is_mock: bool
    ai_mode: bool
    left_today: int
    wait: Wait | None  # why no document is read at the moment, and how it goes on


@router.get("/bids/{bid_id}/reads")
def list_reads(bid_id: int, user: Viewer, db: Db) -> ReadsOut:
    _bid(db, user, bid_id)
    rows = db.scalars(select(DocumentRead).where(DocumentRead.bid_id == bid_id).order_by(DocumentRead.id))
    latest = {r.file_id: r for r in rows}
    model, company = ai_reader.model_in_use(db), db.get_one(Company, user.company_id)
    return ReadsOut(
        items=[ReadOut.model_validate(r, from_attributes=True) for r in latest.values()],
        scans=scans(db, bid_id),
        available=model is not None,
        is_mock=model == "mock",
        ai_mode=company.ai_mode,
        left_today=max(0, company.ai_reads_per_day - reads_today(db, company.id)),
        wait=ai_reader.why_waiting(db, company.id),
    )


@router.post("/bids/{bid_id}/documents", status_code=201)
async def add_bid_pdf(bid_id: int, request: Request, user: Worker, db: Db) -> dict[str, Any]:
    """Attach the bid document and read it, or attach an annexure that does not carry the bid number."""

    def save(file: UploadFile) -> dict[str, Any]:
        filename, data = read_upload(file)
        content_type, _ = inspect(data)
        if content_type != PDF_TYPE:
            raise AppError("Only a PDF can be added here.")
        on_bid = select(BidDocument.file_id).where(BidDocument.bid_id == bid_id)
        gone = removed_files(db, db.scalars(on_bid))
        stored = store_original(db, user, filename, content_type, io.BytesIO(data))
        bid = lock_bid(db, user.company_id, bid_id)
        if not attach_document(db, bid, stored) and stored.id not in gone:
            raise Conflict("This file is already on this bid.")
        _log(db, user, bid_id, "bid.document_added", filename=filename)
        scanned = scan_file(db, bid, stored, user)
        ai_reader.plan(db)
        jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
        db.commit()
        return {"file_id": stored.id, "scan": scanned}

    async with uploaded(request) as files:
        return await run_in_threadpool(save, files[0])


@router.post("/bids/{bid_id}/documents/{file_id}/read", status_code=202)
def start_read(bid_id: int, file_id: int, user: Worker, db: Db) -> ReadOut:
    bid = _bid(db, user, bid_id)
    known = select(BidDocument).where(BidDocument.bid_id == bid.id, BidDocument.file_id == file_id)
    document = db.scalar(known)
    if document is None:
        raise NotFound("File not found.")
    if document.file.removed_at:
        raise Conflict(GONE)
    read = queue_read(db, bid, document.file, user)
    db.commit()
    return ReadOut.model_validate(read, from_attributes=True)


class FactIn(BaseModel):
    value: str | bool | None


@router.put("/bids/{bid_id}/facts/{key}", status_code=204)
def save_fact(bid_id: int, key: str, body: FactIn, user: Worker, db: Db) -> None:
    """Correct a term that the reader got wrong or could not find. Null removes the correction."""
    bid = lock_bid(db, user.company_id, bid_id)
    if key not in FACTS:
        raise NotFound("There is no such detail.")
    _, label, kind, column = FACTS[key]
    if column:
        raise AppError(f"Change '{label}' with Edit details.")
    text = {True: "yes", False: "no"}.get(body.value, body.value) if body.value is not None else ""
    value = convert(kind, str(text))
    if value is None and str(text).strip():
        raise AppError(f"'{text}' is not a valid value for '{label}'.")
    correct_fact(db, bid, key, value)
    _log(db, user, bid_id, "bid.fact_corrected", label=label, value=str(text) or None)
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()


@router.post("/bids/{bid_id}/facts/{key}/use", status_code=204)
def use_pdf_value(bid_id: int, key: str, user: Worker, db: Db, source: Literal["pdf", "ocr"] = PDF) -> None:
    """Put the PDF's value on the bid in place of a different one, or a value that OCR read from a scan."""
    bid = lock_bid(db, user.company_id, bid_id)
    column = FACTS[key][3] if key in FACTS else None
    pdf = select(BidSourceDetails.data).where(
        BidSourceDetails.bid_id == bid.id, BidSourceDetails.source == PDF
    )
    data = file_texts.bid_facts(db, bid.id) if source == OCR else db.scalar(pdf)
    if column is None or not data or data.get(key) is None:
        raise NotFound("The PDF gave no value for this.")
    value = data[key].casefold() if column == "bid_type" else data[key]
    try:
        record = BidRecord.model_validate({"bid_number": bid.bid_number, column: value})
    except ValueError:
        raise AppError("The value from the PDF does not fit here. Enter it with Edit details.") from None
    page = data.get("evidence", {}).get(key, {}).get("page")
    reason = f"Taken from the bid PDF, page {page}" if page else "Taken from the bid PDF"
    if source == OCR:
        reason = f"Read by OCR from a scan, page {page}, and checked by a person"
    apply_record(db, company_id=bid.company_id, record=record, source=MANUAL_EDIT, actor=user, reason=reason)
    jobs.enqueue(db, "rescore", {}, dedupe_key="rescore")
    db.commit()


# --- requirements ----------------------------------------------------------------------------------


class PaperOut(BaseModel):
    id: int
    title: str
    version_no: int
    expiry: str
    expires_on: str | None
    verified: bool
    this_bid_only: bool


class RequirementOut(BaseModel):
    id: int
    name: str
    doc_type: str
    type_label: str
    section: str
    mandatory: bool
    source: str
    file_id: int | None  # empty when the PDF was removed after reading
    page: int | None
    quote: str | None
    quote_found: bool | None
    not_needed_reason: str | None
    status: str
    note: str
    documents: list[PaperOut]
    suggestion: PaperOut | None
    sure: bool  # nothing speaks against the suggestion


def _paper(document: CompanyDocument, bid: Bid) -> PaperOut:
    return PaperOut(
        id=document.id,
        title=document.title,
        version_no=document.version_no,
        expiry=expiry_state(document, needed_until(bid)),
        expires_on=document.expires_on.isoformat() if document.expires_on else None,
        verified=document.verified_at is not None,
        this_bid_only=document.bid_id is not None,
    )


def _requirement(row: BidRequirement, found: Match, bid: Bid, gone: set[int]) -> RequirementOut:
    kind = DOC_TYPES[row.doc_type]
    return RequirementOut(
        **{
            k: getattr(row, k)
            for k in (
                "id", "name", "doc_type", "mandatory", "source", "page", "quote", "quote_found",
                "not_needed_reason",
            )
        },
        file_id=None if row.file_id in gone else row.file_id,
        type_label=kind.label,
        section=kind.section,
        status=found.status,
        note=found.note,
        documents=[_paper(link.document, bid) for link in found.links],
        suggestion=_paper(found.suggestion, bid) if found.suggestion else None,
        sure=found.sure,
    )  # fmt: skip


def _of_bid(db: Session, bid: Bid) -> list[RequirementOut]:
    rows = check(db, [bid])[bid.id]
    gone = removed_files(db, (row.file_id for row, _ in rows))
    return [_requirement(row, found, bid, gone) for row, found in rows]


@router.get("/bids/{bid_id}/requirements")
def bid_requirements(bid_id: int, user: Viewer, db: Db) -> list[RequirementOut]:
    return _of_bid(db, _bid(db, user, bid_id))


class RequirementIn(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    doc_type: TypeKey
    mandatory: bool = True
    not_needed_reason: str | None = Field(None, max_length=500)

    @field_validator("name", "not_needed_reason", mode="before")
    @classmethod
    def tidy(cls, value: Any) -> Any:
        return (" ".join(value.split()) or None) if isinstance(value, str) else value


@router.post("/bids/{bid_id}/requirements", status_code=201)
def add_requirement(bid_id: int, body: RequirementIn, user: Worker, db: Db) -> list[RequirementOut]:
    bid = lock_bid(db, user.company_id, bid_id)
    count = db.scalar(select(func.count()).where(BidRequirement.bid_id == bid.id)) or 0
    if count >= MAX_REQUIREMENTS:
        raise AppError(f"A bid can have at most {MAX_REQUIREMENTS} requirements.")
    db.add(BidRequirement(company_id=bid.company_id, bid_id=bid.id, source="manual", **body.model_dump()))
    bid.documents_ready_at = None
    _log(db, user, bid_id, "requirement.added", name=body.name)
    db.commit()
    return _of_bid(db, bid)


def _lock_requirement(db: Session, user: User, requirement_id: int) -> tuple[BidRequirement, Bid]:
    row = db.scalar(
        select(BidRequirement).where(
            BidRequirement.id == requirement_id, BidRequirement.company_id == user.company_id
        )
    )
    if row is None:
        raise NotFound("Requirement not found.")
    bid = lock_bid(db, user.company_id, row.bid_id)
    db.refresh(row)
    bid.documents_ready_at = None
    return row, bid


@router.put("/requirements/{requirement_id}")
def update_requirement(
    requirement_id: int, body: RequirementIn, user: Worker, db: Db
) -> list[RequirementOut]:
    row, bid = _lock_requirement(db, user, requirement_id)
    changes = {k: v for k, v in body.model_dump().items() if getattr(row, k) != v}
    for key, value in changes.items():
        setattr(row, key, value)
    if changes:
        _log(db, user, bid.id, "requirement.changed", name=row.name, changes=changes)
    flow.papers_changed(db, bid, user)
    db.commit()
    return _of_bid(db, bid)


@router.delete("/requirements/{requirement_id}")
def delete_requirement(requirement_id: int, user: Worker, db: Db) -> list[RequirementOut]:
    row, bid = _lock_requirement(db, user, requirement_id)
    _log(db, user, bid.id, "requirement.removed", name=row.name)
    db.delete(row)
    flow.papers_changed(db, bid, user)
    db.commit()
    return _of_bid(db, bid)


def _link(db: Session, row: BidRequirement, documents: list[CompanyDocument], user: User) -> None:
    kept = {link.document_id: link for link in row.links}
    for link in list(row.links):
        if link.document_id not in {d.id for d in documents}:
            row.links.remove(link)
    for document in documents:
        link = kept.get(document.id)
        if link is None:
            row.links.append(
                RequirementDocument(
                    document_id=document.id, version_no=document.version_no, confirmed_by=user.id
                )
            )
        elif link.version_no != document.version_no:
            link.version_no, link.confirmed_by = document.version_no, user.id
            link.confirmed_at = utcnow()
    db.flush()


class LinksIn(BaseModel):
    document_ids: list[int] = Field(max_length=50)


@router.put("/requirements/{requirement_id}/documents")
def confirm_documents(requirement_id: int, body: LinksIn, user: Worker, db: Db) -> list[RequirementOut]:
    """A person says exactly which documents answer this requirement."""
    row, bid = _lock_requirement(db, user, requirement_id)
    wanted = list(dict.fromkeys(body.document_ids))
    found = {
        d.id: d
        for d in db.scalars(
            select(CompanyDocument).where(
                CompanyDocument.id.in_(wanted),
                CompanyDocument.company_id == user.company_id,
                CompanyDocument.archived_at.is_(None),
            )
        )
        if d.bid_id in (None, bid.id)
    }
    if len(found) != len(wanted):
        raise AppError("One of these documents is no longer in the library. Refresh and choose again.")
    _link(db, row, [found[i] for i in wanted], user)
    _log(db, user, bid.id, "requirement.documents", name=row.name, documents=[found[i].title for i in wanted])
    flow.papers_changed(db, bid, user)
    db.commit()
    db.expire_all()
    return _of_bid(db, bid)


class SeenPaper(BaseModel):
    requirement_id: int
    document_id: int
    version_no: int  # the version that was on the screen


class SeenIn(BaseModel):
    items: list[SeenPaper] = Field(min_length=1, max_length=MAX_REQUIREMENTS)


@router.post("/bids/{bid_id}/requirements/confirm")
def confirm_suggestions(bid_id: int, body: SeenIn, user: Worker, db: Db) -> list[RequirementOut]:
    """One press for all the suggested papers a person has looked at and ticked."""
    bid = lock_bid(db, user.company_id, bid_id)
    open_rows = {r.id: (r, m) for r, m in check(db, [bid])[bid.id] if m.status == "confirm"}
    for seen in body.items:
        row, found = open_rows.pop(seen.requirement_id, (None, None))
        paper = found.suggestion if found else None
        if (
            row is None
            or paper is None
            or (paper.id, paper.version_no) != (seen.document_id, seen.version_no)
        ):
            raise Conflict("Something changed while you were looking. Check the papers again.")
        link = next((k for k in row.links if k.document_id == paper.id), None)
        if link:
            link.version_no, link.confirmed_by, link.confirmed_at = paper.version_no, user.id, utcnow()
        else:
            row.links.append(
                RequirementDocument(document_id=paper.id, version_no=paper.version_no, confirmed_by=user.id)
            )
        _log(db, user, bid.id, "requirement.documents", name=row.name, documents=[paper.title])
    bid.documents_ready_at = None
    db.flush()
    db.expire_all()
    flow.papers_changed(db, bid, user)
    db.commit()
    return _of_bid(db, bid)


@router.post("/requirements/{requirement_id}/upload", status_code=201)
async def upload_for_requirement(
    requirement_id: int, request: Request, user: Worker, db: Db, share: bool = False
) -> list[RequirementOut]:
    """Upload a paper for this requirement: for this tender only, or also into the shared library."""

    def save(file: UploadFile) -> list[RequirementOut]:
        filename, data = read_upload(file)
        inspect(data)
        row, bid = _lock_requirement(db, user, requirement_id)
        document = add_document(db, user, filename, data, row.doc_type, None if share else bid.id)
        current = [link.document for link in row.links if link.document.archived_at is None]
        _link(db, row, [*current, document], user)
        _log(db, user, bid.id, "requirement.documents", name=row.name, documents=[document.title])
        flow.papers_changed(db, bid, user)
        db.commit()
        db.expire_all()
        return _of_bid(db, bid)

    async with uploaded(request) as files:
        return await run_in_threadpool(save, files[0])


# --- requirements of every tender we are working on ------------------------------------------------

UNSETTLED = ("missing", "confirm", "expired")


class BidRequirements(BaseModel):
    bid_id: int
    bid_number: str
    title: str | None
    organisation: str | None
    status: str
    closes_at: datetime | None
    is_mock: bool
    done: int
    total: int
    items: list[RequirementOut]


class RequirementPage(BaseModel):
    items: list[BidRequirements]
    total: int
    without_list: int  # accepted tenders with no requirements yet


def _working_on(db: Session, user: User) -> list[Bid]:
    return list(
        db.scalars(
            select(Bid)
            .where(Bid.company_id == user.company_id, Bid.status.in_(CAN_BE_MISSED), not_hidden())
            .order_by(Bid.closes_at.asc().nulls_last(), Bid.id)
        )
    )


@router.get("/requirements")
def all_requirements(
    user: Viewer,
    db: Db,
    status: Literal["available", "confirm", "expired", "missing", "not_needed", "unsettled"] | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> RequirementPage:
    """Soonest deadline first. "unsettled" is what the Missing papers page shows."""
    bids = _working_on(db, user)
    found = check(db, bids)
    wanted = UNSETTLED if status == "unsettled" else (status,) if status else None
    out = []
    for bid in bids:
        rows = found[bid.id]
        shown = [r for r in rows if wanted is None or r[1].status in wanted]
        if status == "unsettled":
            shown = [r for r in shown if r[0].mandatory]
        if shown:
            out.append((bid, rows, shown))
    start = (page - 1) * page_size
    page_rows = out[start : start + page_size]
    gone = removed_files(db, (r.file_id for _, _, shown in page_rows for r, _ in shown))
    return RequirementPage(
        items=[
            BidRequirements(
                bid_id=bid.id,
                bid_number=bid.bid_number,
                title=bid.title,
                organisation=bid.organisation,
                status=bid.status,
                closes_at=bid.closes_at,
                is_mock=bid.is_mock,
                done=sum(m.done for _, m in rows),
                total=len(rows),
                items=[_requirement(r, m, bid, gone) for r, m in shown],
            )
            for bid, rows, shown in page_rows
        ],
        total=len(out),
        without_list=sum(not found[b.id] for b in bids),
    )


class MissingKind(BaseModel):
    doc_type: str
    type_label: str
    tenders: int


class MissingSummary(BaseModel):
    """Compulsory documents of the tenders we are working on."""

    total: int  # missing + awaiting
    required: int
    available: int
    missing: int  # or expired
    awaiting: int  # a document was found, and a person must confirm it
    packages: int  # tenders of any stage that have a submission package
    kinds: list[MissingKind]  # one upload can settle many tenders, so the most wanted come first


@router.get("/requirements/missing-summary")
def missing_summary(user: Viewer, db: Db) -> MissingSummary:
    kinds: dict[str, set[int]] = {}
    seen: Counter[str] = Counter()
    for bid_id, rows in check(db, _working_on(db, user)).items():
        for row, found in rows:
            if not row.mandatory:
                continue
            seen[found.status] += 1
            if found.status in ("missing", "expired"):
                kinds.setdefault(row.doc_type, set()).add(bid_id)
    missing = seen["missing"] + seen["expired"]
    packages = (
        select(func.count(SubmissionPackage.bid_id.distinct()))
        .join(Bid, Bid.id == SubmissionPackage.bid_id)
        .where(SubmissionPackage.company_id == user.company_id, not_hidden())
    )
    return MissingSummary(
        total=missing + seen["confirm"],
        required=missing + seen["confirm"] + seen["available"],
        available=seen["available"],
        missing=missing,
        awaiting=seen["confirm"],
        packages=db.scalar(packages) or 0,
        kinds=sorted(
            (
                MissingKind(doc_type=k, type_label=DOC_TYPES[k].label, tenders=len(b))
                for k, b in kinds.items()
            ),
            key=lambda k: -k.tenders,
        ),
    )


# --- the letter with the buyer's added terms --------------------------------------------------------


class LetterIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=2, max_length=50_000)


class LetterOut(LetterIn):
    saved: bool  # false = a draft we suggest, not saved yet
    has_letterhead: bool
    terms: int  # how many added terms the PDF reader found


def _pdf_details(db: Session, bid_id: int) -> dict[str, Any]:
    query = select(BidSourceDetails.data).where(
        BidSourceDetails.bid_id == bid_id, BidSourceDetails.source == PDF
    )
    return db.scalar(query) or {}


@router.get("/bids/{bid_id}/letter")
def get_letter(bid_id: int, user: Viewer, db: Db) -> LetterOut:
    bid = _bid(db, user, bid_id)
    terms = _pdf_details(db, bid.id).get("terms") or []
    ready = db.get(Letterhead, user.company_id) is not None
    saved = db.get(BidLetter, bid.id)
    if saved:
        return LetterOut(
            title=saved.title, body=saved.body, saved=True, has_letterhead=ready, terms=len(terms)
        )
    lines = [
        f"To: {bid.organisation}" if bid.organisation else "To: The buyer",
        "",
        f"Bid number: {bid.bid_number}",
    ]
    if bid.title:
        lines.append(f"Items: {bid.title}")
    lines += [
        "",
        "We have read the buyer added terms and conditions of this bid, listed below, and accept them.",
        "",
    ]
    lines += [f"{n}. {t['text']}" for n, t in enumerate(terms, 1)] or ["1. "]
    title = "Acceptance of buyer added bid specific terms and conditions"
    return LetterOut(title=title, body="\n".join(lines), saved=False, has_letterhead=ready, terms=len(terms))


@router.put("/bids/{bid_id}/letter")
def save_letter(bid_id: int, body: LetterIn, user: Worker, db: Db) -> LetterOut:
    """Save the text. The signed copy then becomes a document this tender needs."""
    bid = lock_bid(db, user.company_id, bid_id)
    row = db.get(BidLetter, bid.id)
    if row is None:
        row = BidLetter(bid_id=bid.id, company_id=bid.company_id)
        db.add(row)
    row.title, row.body, row.updated_by, row.updated_at = body.title, body.body, user.id, utcnow()
    asked = select(BidRequirement.id).where(
        BidRequirement.bid_id == bid.id, BidRequirement.doc_type == "atc_letter"
    )
    if db.scalar(asked) is None:
        db.add(
            BidRequirement(
                company_id=bid.company_id,
                bid_id=bid.id,
                name="Signed letter: buyer's added terms (ATC)",
                doc_type="atc_letter",
                mandatory=True,
                source="manual",
            )
        )
        bid.documents_ready_at = None
    _log(db, user, bid.id, "bid.letter_saved")
    db.commit()
    return get_letter(bid_id, user, db)


def _attachment(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"}


@router.get("/bids/{bid_id}/letter.pdf")
def letter_pdf(bid_id: int, user: Viewer, db: Db) -> Response:
    bid = _bid(db, user, bid_id)
    saved = db.get(BidLetter, bid.id)
    head = db.get(Letterhead, user.company_id)
    if saved is None:
        raise NotFound("Save the letter first.")
    if head is None:
        raise Conflict("Enter your letterhead in Settings first.")
    logo = get_storage().read(head.logo.storage_key) if head.logo else None
    data = letter(head, logo, saved.title, saved.body)
    return Response(data, media_type=PDF_TYPE, headers=_attachment(f"{_safe(bid)} ATC letter.pdf"))


# --- submission package -----------------------------------------------------------------------------


def _safe(bid: Bid) -> str:
    return bid.bid_number.replace("/", "-")


class PackageOut(BaseModel):
    id: int
    bid_id: int
    version_no: int
    pages: int
    document_count: int
    sections: list[dict[str, Any]]
    created_by: str
    created_at: datetime
    current: bool  # false = requirements or documents changed after it was made


class BidPackages(BaseModel):
    ready: bool  # false although the package is current = someone must confirm it again
    required: int
    done: int
    open: list[str]  # what must be settled before a package can be made
    items: list[PackageOut]


def _package(package: SubmissionPackage, current: bool) -> dict[str, Any]:
    return {
        "id": package.id,
        "bid_id": package.bid_id,
        "version_no": package.version_no,
        "pages": package.pages,
        "document_count": package.document_count,
        "sections": package.sections,
        "created_by": package.creator.name,
        "created_at": package.created_at,
        "current": current,
    }


def _packages(db: Session, bid: Bid) -> BidPackages:
    rows = check(db, [bid])[bid.id]
    packages = db.scalars(
        select(SubmissionPackage)
        .where(SubmissionPackage.bid_id == bid.id)
        .order_by(SubmissionPackage.version_no.desc())
    ).all()
    return BidPackages(
        ready=bid.documents_ready_at is not None,
        required=len(rows),
        done=sum(m.done for _, m in rows),
        open=open_items(rows),
        items=[
            PackageOut(**_package(p, index == 0 and still_current(p, rows)))
            for index, p in enumerate(packages)
        ],
    )


@router.get("/bids/{bid_id}/packages")
def bid_packages(bid_id: int, user: Viewer, db: Db) -> BidPackages:
    return _packages(db, _bid(db, user, bid_id))


@router.post("/bids/{bid_id}/packages", status_code=201)
def make_package(bid_id: int, user: Worker, db: Db) -> BidPackages:
    bid = lock_bid(db, user.company_id, bid_id)
    finish_papers(db, bid, user)
    db.commit()
    return _packages(db, bid)


def _own_package(db: Session, user: User, package_id: int) -> SubmissionPackage:
    package = db.scalar(
        select(SubmissionPackage).where(
            SubmissionPackage.id == package_id, SubmissionPackage.company_id == user.company_id
        )
    )
    if package is None:
        raise NotFound("Package not found.")
    return package


@router.get("/packages/{package_id}/files/{file_id}/link")
def package_file(package_id: int, file_id: int, user: Viewer, db: Db) -> dict[str, str]:
    package = _own_package(db, user, package_id)
    if file_id not in {s["file_id"] for s in package.sections}:
        raise NotFound("File not found.")
    return {"url": get_storage().link(db.get_one(StoredFile, file_id))}


@router.get("/packages/{package_id}/zip")
def package_zip(package_id: int, user: Viewer, db: Db) -> StreamingResponse:
    package = _own_package(db, user, package_id)
    bid = db.get_one(Bid, package.bid_id)
    archive = tempfile.SpooledTemporaryFile(max_size=20 * 1024 * 1024)  # noqa: SIM115
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as out:  # PDFs are already compressed
        for section in package.sections:
            file = db.get_one(StoredFile, section["file_id"])
            out.writestr(section["filename"], get_storage().read(file.storage_key))
    archive.seek(0)

    def chunks() -> Iterator[bytes]:
        with archive:
            while chunk := archive.read(1024 * 1024):
                yield chunk

    name = f"{_safe(bid)} package v{package.version_no}.zip"
    return StreamingResponse(chunks(), media_type="application/zip", headers=_attachment(name))
