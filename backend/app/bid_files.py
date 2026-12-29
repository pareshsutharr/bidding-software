"""Bid PDFs are not kept. Once a PDF was read without problems, the app removes its own copy of it.

What stays: everything that was read, with page numbers and the exact words, and the row in stored_files, so
that the same PDF is not taken in again. A PDF stays when something in it needs a person to look, when AI
still has to read it, or when a person brought it back.
"""

import logging
from collections.abc import Iterable

from sqlalchemy import ColumnElement, Text, and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import utcnow
from app.details import PDF
from app.models import (
    BidDocument,
    BidSourceDetails,
    CompanyDocumentVersion,
    DocumentRead,
    Letterhead,
    StoredFile,
    Submission,
    SubmissionPackage,
    UploadItem,
)
from app.storage import get_storage

log = logging.getLogger("bid_files")
AT_A_TIME = 200
GONE = (
    "The app removed this PDF after reading it. Everything read from it is saved. "
    "To open it here, add the PDF again on the Documents tab."
)


def removed_files(db: Session, ids: Iterable[int | None]) -> set[int]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return set()
    query = select(StoredFile.id).where(StoredFile.id.in_(wanted), StoredFile.removed_at.is_not(None))
    return set(db.scalars(query))


def _not_needed() -> ColumnElement[bool]:
    """Every bid that has this file got all of it, nobody waits for it, and nothing else uses it."""
    scan = func.jsonb_extract_path(
        BidSourceDetails.data, "scans", cast(BidDocument.file_id, Text), type_=JSONB
    )
    read_well = select(BidSourceDetails.id).where(
        BidSourceDetails.bid_id == BidDocument.bid_id,
        BidSourceDetails.source == PDF,
        func.jsonb_array_length(scan["warnings"]) == 0,
        scan["details"].as_integer() > 0,
    )
    on_a_bid = select(BidDocument.id).where(BidDocument.file_id == StoredFile.id)
    uploads = select(UploadItem.id).where(UploadItem.file_id == StoredFile.id)
    reads = select(DocumentRead.id).where(DocumentRead.file_id == StoredFile.id)
    last_read = (
        select(DocumentRead.status)
        .where(DocumentRead.file_id == StoredFile.id)
        .order_by(DocumentRead.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    this_file = func.jsonb_build_array(func.jsonb_build_object("file_id", StoredFile.id))
    return and_(
        StoredFile.removed_at.is_(None),
        StoredFile.kept.is_(False),
        on_a_bid.exists(),
        ~on_a_bid.where(~read_well.exists()).exists(),
        ~uploads.where(UploadItem.status.not_in(("done", "dismissed"))).exists(),
        ~reads.where(DocumentRead.status.in_(("queued", "running"))).exists(),
        func.coalesce(last_read, "succeeded") == "succeeded",
        # AI was asked to read it on arrival, but could not start.
        or_(~uploads.where(UploadItem.result.has_key("read_problem")).exists(), reads.exists()),
        ~select(CompanyDocumentVersion.id).where(CompanyDocumentVersion.file_id == StoredFile.id).exists(),
        ~select(Letterhead.company_id).where(Letterhead.logo_file_id == StoredFile.id).exists(),
        ~select(Submission.id).where(Submission.acknowledgement_id == StoredFile.id).exists(),
        ~select(SubmissionPackage.id).where(SubmissionPackage.sections.contains(this_file)).exists(),
    )


def remove_read(db: Session) -> int:
    """Called by the worker about twice a minute."""
    if get_settings().keep_bid_pdfs:
        return 0
    removed = 0
    ready = select(StoredFile.id).where(_not_needed())
    ids = db.scalars(ready.order_by(StoredFile.id).limit(AT_A_TIME)).all()
    db.commit()
    for file_id in ids:
        # Whoever brings the same PDF in locks this row first (store_original), so look again under the lock.
        row = select(StoredFile).where(StoredFile.id == file_id).execution_options(populate_existing=True)
        file = db.scalar(row.with_for_update(skip_locked=True, key_share=True))
        if file and db.scalar(ready.where(StoredFile.id == file_id)):
            get_storage().delete(file.storage_key)  # if the commit fails, the next round does this again
            file.removed_at = utcnow()
            for document in db.scalars(select(BidDocument).where(BidDocument.file_id == file_id)):
                audit.record(
                    db,
                    company_id=file.company_id,
                    actor_id=None,
                    action="bid.document_removed",
                    bid_id=document.bid_id,
                    details={"filename": file.filename},
                )
            removed += 1
        db.commit()
    return removed
