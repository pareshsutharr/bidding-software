import csv
import io
import zipfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import PurePath
from typing import Annotated, BinaryIO, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import jobs
from app.ai_reader import Wait, why_waiting
from app.bid_files import GONE
from app.config import get_settings
from app.db import get_db
from app.errors import AppError, Conflict, Forbidden, NotFound
from app.file_texts import number_in
from app.ingestion import save_uploaded_pdf
from app.models import DocumentRead, FileText, StoredFile, UploadItem, User
from app.permissions import Permission
from app.security import file_signature_ok, require
from app.sources.manual import TEMPLATE_HEADINGS
from app.storage import LocalStorage, get_storage, store_original

router = APIRouter(prefix="/api", tags=["uploads"])
Worker = Annotated[User, Depends(require(Permission.WORK_BIDS))]
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Db = Annotated[Session, Depends(get_db)]

PDF = "application/pdf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv"


class UploadOut(BaseModel):
    id: int
    filename: str
    kind: str
    status: str
    error: str | None
    result: dict
    reading: str | None  # queued | running | succeeded | failed, if AI reads it too
    reading_problem: str | None
    ocr: Literal["waiting", "done", "failed"] | None  # only for a PDF whose pages are a scan
    ocr_number: str | None  # the bid number that OCR saw; a person checks it
    bid_id: int | None
    created_at: datetime


class UploadPage(BaseModel):
    items: list[UploadOut]
    total: int
    wait: Wait | None  # why no document is read at the moment, and how it goes on


class RejectedFile(BaseModel):
    filename: str
    error: str


class UploadResult(BaseModel):
    accepted: list[int]
    rejected: list[RejectedFile]


def detect_type(filename: str, data: BinaryIO) -> tuple[str, str]:
    """Decide the type from the content as well as the name. Returns (content type, upload kind)."""
    suffix = PurePath(filename).suffix.lower()
    data.seek(0)
    head = data.read(8192)
    data.seek(0)
    if suffix == ".pdf":
        if b"%PDF-" in head[:1024]:
            return PDF, "bid_pdf"
        raise AppError("This is not a PDF file, although its name ends in .pdf.")
    if suffix == ".xlsx":
        try:
            with zipfile.ZipFile(data) as archive:
                if "xl/workbook.xml" in archive.namelist():
                    return XLSX, "bid_list"
        except zipfile.BadZipFile:
            pass
        raise AppError("This is not an Excel file, although its name ends in .xlsx.")
    if suffix == ".csv":
        if b"\x00" not in head:
            return CSV, "bid_list"
        raise AppError("This is not a text CSV file.")
    raise AppError("Only PDF, XLSX and CSV files can be uploaded.")


def _accept(db: Session, user: User, file: UploadFile, read: bool) -> int:
    # Browsers on some systems send a path. Keep only the last part.
    filename = PurePath((file.filename or "file").replace("\\", "/")).name[-255:]
    limit = get_settings().max_upload_mb
    size = file.file.seek(0, io.SEEK_END)
    if size == 0:
        raise AppError("The file is empty.")
    if size > limit * 1024 * 1024:
        raise AppError(f"The file is larger than {limit} MB.")
    content_type, kind = detect_type(filename, file.file)
    stored = store_original(db, user, filename, content_type, file.file)
    item = UploadItem(
        company_id=user.company_id,
        file_id=stored.id,
        filename=filename,
        kind=kind,
        status="queued",
        result={"read": True} if read and kind == "bid_pdf" else {},
        created_by=user.id,
    )
    db.add(item)
    db.flush()
    jobs.enqueue(db, "process_upload", {"upload_id": item.id}, dedupe_key=f"upload:{item.id}")
    db.commit()
    return item.id


@router.post("/uploads", status_code=202)
async def upload(request: Request, user: Worker, db: Db) -> UploadResult:
    # The form is read here, not declared as a parameter, so login is checked before the body is read.
    accepted: list[int] = []
    rejected: list[RejectedFile] = []
    async with request.form(max_files=get_settings().max_files_per_upload) as form:
        files = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
        read = form.get("read") == "yes"  # let AI read each bid PDF as soon as it is filed
        if not files:
            raise AppError("Choose at least one file.")
        for file in files:
            try:
                accepted.append(await run_in_threadpool(_accept, db, user, file, read))
            except AppError as exc:
                rejected.append(RejectedFile(filename=file.filename or "file", error=exc.message))
    return UploadResult(accepted=accepted, rejected=rejected)


def _looks(db: Session, items: Sequence[UploadItem]) -> dict[int, tuple[str, str | None]]:
    """For each PDF without GeM's layout: how far OCR is with it, and the bid number that it saw."""
    unread = [i for i in items if i.status == "needs_bid_number" or "problem" in (i.result.get("scan") or {})]
    rows = db.scalars(select(FileText).where(FileText.file_id.in_([i.file_id for i in unread])))
    texts = {t.file_id: t for t in rows}
    out: dict[int, tuple[str, str | None]] = {}
    for item in unread:
        text = texts.get(item.file_id)
        if text is None or (text.status != "failed" and text.scans is None):
            out[item.id] = ("waiting", None)
        elif text.scans:
            out[item.id] = ("done", number_in(text.scans))
        elif text.scans is None:
            out[item.id] = ("failed", None)
    return out


def _outs(db: Session, items: Sequence[UploadItem]) -> list[UploadOut]:
    files = select(DocumentRead).where(DocumentRead.file_id.in_([i.file_id for i in items if i.bid_id]))
    reads = {(r.bid_id, r.file_id): r for r in db.scalars(files.order_by(DocumentRead.id))}  # the latest
    looks = _looks(db, [i for i in items if i.kind == "bid_pdf"])
    out = []
    for item in items:
        read = reads.get((item.bid_id, item.file_id))
        ocr, number = looks.get(item.id, (None, None))
        out.append(
            UploadOut(
                **{name: getattr(item, name) for name in UploadOut.model_fields if hasattr(item, name)},
                reading=read and read.status,
                reading_problem=read.error if read else item.result.get("read_problem"),
                ocr=ocr,
                ocr_number=number,
            )
        )
    return out


def _out(db: Session, item: UploadItem) -> UploadOut:
    return _outs(db, [item])[0]


@router.get("/uploads")
def list_uploads(
    user: Worker,
    db: Db,
    status: Annotated[list[str] | None, Query()] = None,
    limit: int = Query(50, le=200),
) -> UploadPage:
    """The newest first."""
    where = [UploadItem.company_id == user.company_id]
    if status:
        where.append(UploadItem.status.in_(status))
    items = db.scalars(select(UploadItem).where(*where).order_by(UploadItem.id.desc()).limit(limit)).all()
    total = db.scalar(select(func.count()).select_from(UploadItem).where(*where)) or 0
    return UploadPage(items=_outs(db, items), total=total, wait=why_waiting(db, user.company_id))


@router.get("/uploads/template.csv")
def template(user: Worker) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(TEMPLATE_HEADINGS.values())
    # utf-8-sig lets Excel show Hindi text correctly.
    return Response(
        buffer.getvalue().encode("utf-8-sig"),
        media_type=CSV,
        headers={"Content-Disposition": 'attachment; filename="bid-list-template.csv"'},
    )


def _lock_item(db: Session, user: User, item_id: int) -> UploadItem:
    item = db.scalar(
        select(UploadItem)
        .where(UploadItem.id == item_id, UploadItem.company_id == user.company_id)
        .with_for_update()
    )
    if item is None:
        raise NotFound("Upload not found.")
    return item


@router.post("/uploads/{item_id}/retry")
def retry(item_id: int, user: Worker, db: Db) -> UploadOut:
    item = _lock_item(db, user, item_id)
    if item.status != "failed":
        raise Conflict("Only a failed upload can be retried.")
    item.status, item.error = "queued", None
    jobs.enqueue(db, "process_upload", {"upload_id": item.id}, dedupe_key=f"upload:{item.id}")
    db.commit()
    return _out(db, item)


@router.post("/uploads/{item_id}/dismiss")
def dismiss(item_id: int, user: Worker, db: Db) -> UploadOut:
    """Stop asking for attention. The original file is still kept."""
    item = _lock_item(db, user, item_id)
    if item.status not in ("failed", "needs_bid_number"):
        raise Conflict("This upload does not need attention.")
    item.status = "dismissed"
    db.commit()
    return _out(db, item)


class BidNumberIn(BaseModel):
    bid_number: str = Field(max_length=60)


@router.post("/uploads/{item_id}/bid-number")
def enter_bid_number(item_id: int, body: BidNumberIn, user: Worker, db: Db) -> UploadOut:
    item = _lock_item(db, user, item_id)
    if item.kind != "bid_pdf" or item.status not in ("needs_bid_number", "failed"):
        raise Conflict("This upload does not need a bid number.")
    save_uploaded_pdf(db, item, db.get_one(StoredFile, item.file_id), user, body.bid_number)
    db.commit()
    return _out(db, item)


@router.get("/files/{file_id}/content")
def file_content(file_id: int, expires: int, signature: str, user: Viewer, db: Db) -> FileResponse:
    """Local storage only. Needs the short-lived link and a login; S3 uses its own signed links."""
    storage = get_storage()
    if not file_signature_ok(file_id, expires, signature) or not isinstance(storage, LocalStorage):
        raise Forbidden("This link has expired. Open the file again from the bid.")
    file = db.get(StoredFile, file_id)
    if file is None or file.company_id != user.company_id:
        raise NotFound("File not found.")
    if file.removed_at:
        raise NotFound(GONE)
    can_show = file.content_type in (PDF, "image/jpeg", "image/png")
    return FileResponse(
        storage.path(file.storage_key),
        media_type=file.content_type,
        filename=file.filename,
        content_disposition_type="inline" if can_show else "attachment",
        headers={"Cache-Control": "private, no-store"},
    )
