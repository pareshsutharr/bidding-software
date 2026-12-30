"""The company's document library, and its letterhead."""

import io
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import PurePath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import audit
from app.config import get_settings
from app.db import get_db, utcnow
from app.doctypes import DOC_TYPES, guess_type
from app.documents import document_changed, expiry_state
from app.errors import AppError, NotFound
from app.models import (
    BidRequirement,
    CompanyDocument,
    CompanyDocumentVersion,
    FileText,
    Letterhead,
    RequirementDocument,
    StoredFile,
    User,
)
from app.pdfs import inspect
from app.permissions import Permission
from app.routes.uploads import RejectedFile
from app.security import require
from app.storage import get_storage, store_original

router = APIRouter(prefix="/api", tags=["documents"])
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Db = Annotated[Session, Depends(get_db)]
NEVER_EXPIRES = {"pan", "atc_letter"}
TypeKey = Literal[tuple(DOC_TYPES)]  # type: ignore[valid-type]


@asynccontextmanager
async def uploaded(request: Request, most: int = 1) -> AsyncIterator[list[UploadFile]]:
    """The files of a form. Read here, not declared as a parameter, so login is checked first."""
    async with request.form(max_files=most) as form:
        files = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
        if not files:
            raise AppError("Choose a file.")
        yield files


def read_upload(file: UploadFile) -> tuple[str, bytes]:
    filename = PurePath((file.filename or "file").replace("\\", "/")).name[-255:]
    limit = get_settings().max_upload_mb
    size = file.file.seek(0, io.SEEK_END)
    if size == 0:
        raise AppError("The file is empty.")
    if size > limit * 1024 * 1024:
        raise AppError(f"The file is larger than {limit} MB.")
    file.file.seek(0)
    return filename, file.file.read()


class VersionOut(BaseModel):
    version_no: int
    filename: str
    pages: int
    size_bytes: int
    created_at: datetime


class DateOut(BaseModel):
    on: date | None  # null: the paper says that it does not expire
    page: int
    quote: str
    ocr: bool


class LookOut(BaseModel):
    """What the app found by itself about the expiry. A person decides."""

    found: list[DateOut] = []
    unclear: list[int] = []  # pages that OCR could not read well
    problem: str | None = None


class CompanyDocumentOut(BaseModel):
    id: int
    bid_id: int | None
    title: str
    doc_type: str
    type_label: str
    category: str
    state: str | None
    expires_on: date | None
    no_expiry: bool
    expiry: str
    version_no: int
    verified_at: datetime | None
    verified_by: str | None
    used_by: int
    created_at: datetime
    versions: list[VersionOut]
    look: LookOut | None  # null: the app has not looked into this copy yet


def _looks(db: Session, documents: Sequence[CompanyDocument]) -> dict[int, LookOut]:
    """By file id. Written by the worker (file_texts.py)."""
    ids = [d.current.file_id for d in documents]
    query = select(FileText.file_id, FileText.status, FileText.error, FileText.dates)
    return {
        file_id: LookOut(**(dates or {}), problem=error)
        for file_id, status, error, dates in db.execute(query.where(FileText.file_id.in_(ids)))
        if dates is not None or status == "failed"
    }


def _out(db: Session, document: CompanyDocument) -> CompanyDocumentOut:
    used_by = _used_by(db, document.company_id).get(document.id, 0)
    return document_out(document, used_by, _looks(db, [document]).get(document.current.file_id))


def document_out(
    document: CompanyDocument, used_by: int = 0, look: LookOut | None = None
) -> CompanyDocumentOut:
    kind = DOC_TYPES[document.doc_type]
    return CompanyDocumentOut(
        id=document.id,
        bid_id=document.bid_id,
        title=document.title,
        doc_type=document.doc_type,
        type_label=kind.label,
        category=kind.category,
        state=document.state,
        expires_on=document.expires_on,
        no_expiry=document.no_expiry,
        expiry=expiry_state(document),
        version_no=document.version_no,
        verified_at=document.verified_at,
        verified_by=document.verifier.name if document.verifier else None,
        used_by=used_by,
        created_at=document.created_at,
        versions=[
            VersionOut(
                version_no=v.version_no,
                filename=v.filename,
                pages=v.pages,
                size_bytes=v.file.size_bytes,
                created_at=v.created_at,
            )
            for v in document.versions
        ],
        look=look,
    )


def _used_by(db: Session, company_id: int) -> dict[int, int]:
    query = (
        select(RequirementDocument.document_id, func.count(func.distinct(BidRequirement.bid_id)))
        .join(BidRequirement, BidRequirement.id == RequirementDocument.requirement_id)
        .where(BidRequirement.company_id == company_id)
        .group_by(RequirementDocument.document_id)
    )
    return {document_id: bids for document_id, bids in db.execute(query)}


class DocumentTypeOut(BaseModel):
    key: str
    label: str
    category: str


@router.get("/document-types")
def document_types(user: Viewer) -> list[DocumentTypeOut]:
    return [DocumentTypeOut(key=k, label=t.label, category=t.category) for k, t in DOC_TYPES.items()]


@router.get("/documents")
def list_documents(user: Viewer, db: Db) -> list[CompanyDocumentOut]:
    """The shared library. Papers uploaded for one tender are shown on that tender."""
    rows = db.scalars(
        select(CompanyDocument)
        .where(
            CompanyDocument.company_id == user.company_id,
            CompanyDocument.bid_id.is_(None),
            CompanyDocument.archived_at.is_(None),
        )
        .order_by(CompanyDocument.id.desc())
    ).all()
    used = _used_by(db, user.company_id)
    looks = _looks(db, rows)
    return [document_out(d, used.get(d.id, 0), looks.get(d.current.file_id)) for d in rows]


def add_version(
    db: Session, user: User, document: CompanyDocument, filename: str, data: bytes
) -> CompanyDocumentVersion:
    content_type, pages = inspect(data)
    stored = store_original(db, user, filename, content_type, io.BytesIO(data))
    version = CompanyDocumentVersion(
        document_id=document.id,
        version_no=document.version_no,
        file_id=stored.id,
        filename=filename,
        pages=pages,
        created_by=user.id,
    )
    db.add(version)
    db.flush()
    db.refresh(document)
    return version


def add_document(
    db: Session,
    user: User,
    filename: str,
    data: bytes,
    doc_type: str | None = None,
    bid_id: int | None = None,
) -> CompanyDocument:
    """A new document named after its file. The caller commits."""
    inspect(data)
    title = " ".join(PurePath(filename).stem.replace("_", " ").split())[:200] or "Document"
    document = CompanyDocument(
        company_id=user.company_id,
        bid_id=bid_id,
        title=title,
        doc_type=doc_type or guess_type(title),
        created_by=user.id,
        version_no=1,
    )
    document.no_expiry = document.doc_type in NEVER_EXPIRES
    db.add(document)
    db.flush()
    add_version(db, user, document, filename, data)
    _log(db, user, "added", document)
    return document


def _log(db: Session, user: User, what: str, document: CompanyDocument, **details: Any) -> None:
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action=f"document.{what}",
        bid_id=document.bid_id,
        details={"document_id": document.id, "title": document.title, **details},
    )


class AddedDocuments(BaseModel):
    added: list[CompanyDocumentOut]
    rejected: list[RejectedFile]


@router.post("/documents", status_code=201)
async def add_documents(request: Request, user: Worker, db: Db) -> AddedDocuments:
    """Each file becomes one document. Its name and kind are filled in from the file name."""

    def save(file: UploadFile) -> CompanyDocumentOut:
        filename, data = read_upload(file)
        try:
            document = add_document(db, user, filename, data)
            db.commit()
        except AppError:
            db.rollback()
            raise
        return _out(db, document)

    result = AddedDocuments(added=[], rejected=[])
    async with uploaded(request, get_settings().max_files_per_upload) as files:
        for file in files:
            try:
                result.added.append(await run_in_threadpool(save, file))
            except AppError as exc:
                result.rejected.append(RejectedFile(filename=file.filename or "file", error=exc.message))
    return result


class LookedAt(BaseModel):
    id: int
    version_no: int


class NoExpiryIn(BaseModel):
    documents: list[LookedAt] = Field(min_length=1, max_length=500)


@router.post("/documents/no-expiry")
def no_expiry(body: NoExpiryIn, user: Worker, db: Db) -> dict[str, int]:
    """A person says for several papers at once that they do not expire. Only for papers without an answer in
    which the app found no date, on pages that it could read well. Each one still has to be verified."""
    changed = 0
    for wanted in sorted(body.documents, key=lambda d: d.id):
        document = _lock(db, user, wanted.id)
        look = _looks(db, [document]).get(document.current.file_id)
        plain = look and not (look.found or look.unclear or look.problem)
        if not plain or document.version_no != wanted.version_no or expiry_state(document) != "unknown":
            continue
        document.no_expiry = True
        document_changed(db, document.id)
        _log(db, user, "changed", document, changes={"no_expiry": {"old": "False", "new": "True"}})
        changed += 1
    db.commit()
    return {"changed": changed, "left": len(body.documents) - changed}


def _lock(db: Session, user: User, document_id: int) -> CompanyDocument:
    document = db.scalar(
        select(CompanyDocument)
        .where(
            CompanyDocument.id == document_id,
            CompanyDocument.company_id == user.company_id,
            CompanyDocument.archived_at.is_(None),
        )
        .with_for_update(of=CompanyDocument)
    )
    if document is None:
        raise NotFound("Document not found.")
    return document


@router.get("/documents/{document_id}")
def get_document(document_id: int, user: Viewer, db: Db) -> CompanyDocumentOut:
    document = db.scalar(
        select(CompanyDocument).where(
            CompanyDocument.id == document_id,
            CompanyDocument.company_id == user.company_id,
            CompanyDocument.archived_at.is_(None),
        )
    )
    if document is None:
        raise NotFound("Document not found.")
    return _out(db, document)


class DocumentIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    doc_type: TypeKey
    state: str | None = Field(None, max_length=80)
    expires_on: date | None = None
    no_expiry: bool = False

    @field_validator("title", "state", mode="before")
    @classmethod
    def tidy(cls, value: Any) -> Any:
        return (" ".join(value.split()) or None) if isinstance(value, str) else value

    @model_validator(mode="after")
    def one_answer(self) -> "DocumentIn":
        if self.no_expiry and self.expires_on:
            raise ValueError("Enter an expiry date or choose 'Does not expire', not both")
        return self


@router.put("/documents/{document_id}")
def update_document(document_id: int, body: DocumentIn, user: Worker, db: Db) -> CompanyDocumentOut:
    document = _lock(db, user, document_id)
    new = body.model_dump()
    changes = {
        k: {"old": str(getattr(document, k)), "new": str(v)}
        for k, v in new.items()
        if getattr(document, k) != v
    }
    for key, value in new.items():
        setattr(document, key, value)
    if changes:
        # What was checked by a person is no longer what is written here.
        if {"expires_on", "no_expiry", "doc_type", "state"} & changes.keys():
            document.verified_at = document.verified_by = None
        document_changed(db, document.id)
        _log(db, user, "changed", document, changes=changes)
    db.commit()
    db.refresh(document)
    return _out(db, document)


@router.post("/documents/{document_id}/versions", status_code=201)
async def new_version(document_id: int, request: Request, user: Worker, db: Db) -> CompanyDocumentOut:
    """Replace the file. The old one is kept; expiry and verification must be entered again."""

    def save(file: UploadFile) -> CompanyDocumentOut:
        filename, data = read_upload(file)
        inspect(data)
        document = _lock(db, user, document_id)
        document.version_no += 1
        document.verified_at = document.verified_by = None
        document.expires_on, document.no_expiry = None, document.doc_type in NEVER_EXPIRES
        db.flush()
        add_version(db, user, document, filename, data)
        document_changed(db, document.id)
        _log(db, user, "new_version", document, version=document.version_no)
        db.commit()
        db.refresh(document)
        return _out(db, document)

    async with uploaded(request) as files:
        return await run_in_threadpool(save, files[0])


class VerifyIn(BaseModel):
    verified: bool
    version_no: int  # what the person looked at


@router.post("/documents/{document_id}/verify")
def verify(document_id: int, body: VerifyIn, user: Worker, db: Db) -> CompanyDocumentOut:
    document = _lock(db, user, document_id)
    if document.version_no != body.version_no:
        raise AppError("A newer version was uploaded. Open it before you verify.")
    if body.verified and document.expires_on is None and not document.no_expiry:
        raise AppError("First enter the expiry date, or choose 'Does not expire'.")
    document.verified_at = utcnow() if body.verified else None
    document.verified_by = user.id if body.verified else None
    _log(db, user, "verified" if body.verified else "unverified", document, version=document.version_no)
    db.commit()
    db.refresh(document)
    return _out(db, document)


@router.delete("/documents/{document_id}", status_code=204)
def remove_document(document_id: int, user: Worker, db: Db) -> None:
    """Take it out of use. The file stays, because past packages were made from it."""
    document = _lock(db, user, document_id)
    document.archived_at = utcnow()
    document_changed(db, document.id)
    _log(db, user, "removed", document)
    db.commit()


@router.get("/documents/{document_id}/link")
def document_file_link(document_id: int, user: Viewer, db: Db, version: int | None = None) -> dict[str, str]:
    document = db.scalar(
        select(CompanyDocument).where(
            CompanyDocument.id == document_id, CompanyDocument.company_id == user.company_id
        )
    )
    wanted = document and (version or document.version_no)
    found = next((v for v in document.versions if v.version_no == wanted), None) if document else None
    if found is None:
        raise NotFound("Document not found.")
    return {"url": get_storage().link(found.file)}


# --- letterhead ------------------------------------------------------------------------------------


class LetterheadIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    address: str = Field("", max_length=500)
    contact: str = Field("", max_length=300)
    gstin: str = Field("", max_length=20)

    @field_validator("*", mode="before")
    @classmethod
    def tidy(cls, value: Any) -> Any:
        return " ".join(value.split()) if isinstance(value, str) else value


class LetterheadOut(LetterheadIn):
    has_logo: bool


def _letterhead_out(row: Letterhead | None) -> LetterheadOut | None:
    if row is None:
        return None
    return LetterheadOut(
        name=row.name,
        address=row.address,
        contact=row.contact,
        gstin=row.gstin,
        has_logo=bool(row.logo_file_id),
    )


@router.get("/letterhead")
def get_letterhead(user: Viewer, db: Db) -> LetterheadOut | None:
    return _letterhead_out(db.get(Letterhead, user.company_id))


def _change_letterhead(db: Session, user: User, change: Callable[[Letterhead], None]) -> LetterheadOut | None:
    row = db.get(Letterhead, user.company_id, with_for_update={"of": Letterhead})
    if row is None:
        row = Letterhead(company_id=user.company_id, name="")
        db.add(row)
    change(row)
    if not row.name:
        raise AppError("Save the company name first.")
    audit.record(db, company_id=user.company_id, actor_id=user.id, action="letterhead.changed")
    db.commit()
    return _letterhead_out(row)


@router.put("/letterhead")
def save_letterhead(body: LetterheadIn, user: Admin, db: Db) -> LetterheadOut | None:
    def change(row: Letterhead) -> None:
        for key, value in body.model_dump().items():
            setattr(row, key, value)

    return _change_letterhead(db, user, change)


@router.post("/letterhead/logo")
async def save_logo(request: Request, user: Admin, db: Db) -> LetterheadOut | None:
    def save(file: UploadFile) -> LetterheadOut | None:
        filename, data = read_upload(file)
        content_type, _ = inspect(data, images_only=True)
        stored: StoredFile = store_original(db, user, filename, content_type, io.BytesIO(data))
        return _change_letterhead(db, user, lambda row: setattr(row, "logo_file_id", stored.id))

    async with uploaded(request) as files:
        return await run_in_threadpool(save, files[0])


@router.delete("/letterhead/logo")
def remove_logo(user: Admin, db: Db) -> LetterheadOut | None:
    return _change_letterhead(db, user, lambda row: setattr(row, "logo_file_id", None))
