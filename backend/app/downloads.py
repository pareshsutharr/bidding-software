"""Taking in the bid PDFs that a person downloads from GeM, from the Downloads folder of this computer.

compose.downloads.yaml connects the folder to the worker for reading only, so nothing in it can be changed or
deleted. Only files with the name GeM gives a bid PDF are opened. Each goes the same way as an upload, in the
name of the person who turned this on.
"""

import hashlib
import os
import re
import stat
import time
from collections import deque
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, jobs
from app.config import get_settings
from app.db import utcnow
from app.errors import AppError
from app.models import DataSource, StoredFile, UploadItem, User
from app.permissions import Permission, permissions_for
from app.storage import store_original

KIND = "downloads_folder"
NAME = re.compile(r"GeM-Bidding-\d+.{0,12}\.pdf", re.IGNORECASE)  # a second copy gets " (1)" or "-2"
SETTLED_SECONDS = 1  # a browser gives a download its real name only when it is complete. This is for safety

IF_NOT_READ = timedelta(minutes=2)

# Uploads that this worker took in and reads next. It does not leave them to the queue, because a worker on
# another computer may keep its files elsewhere, and would fail with them.
to_read: deque[int] = deque()
_done: set[tuple[Any, ...]] = set()  # files this worker has looked at, so that each is read once
_noticed: set[tuple[Any, ...]] = set()  # files that were there at the last call of something_new
_uncounted: dict[int, int] = {}  # PDFs of a source that _note could not add to its count yet


def find_source(db: Session, company_id: int) -> DataSource | None:
    return db.scalar(select(DataSource).where(DataSource.company_id == company_id, DataSource.kind == KIND))


def switch(db: Session, user: User, on: bool) -> None:
    """The caller commits."""
    if on and not get_settings().downloads_path:
        raise AppError("The Downloads folder is not connected to the app on this computer.")
    source = find_source(db, user.company_id)
    if source is None:
        source = DataSource(company_id=user.company_id, kind=KIND, name="Downloads folder", config={})
        db.add(source)
    source.enabled = on
    source.config = {"user_id": user.id, "taken": 0} if on else {**source.config, "problem": None}
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action="gem.downloads_changed",
        details={"enabled": on},
    )


def _files(folder: Path) -> list[Path]:
    return sorted(path for path in folder.iterdir() if NAME.fullmatch(path.name))


def _settled(info: os.stat_result) -> bool:
    old_enough = time.time() - info.st_mtime >= SETTLED_SECONDS
    return stat.S_ISREG(info.st_mode) and info.st_size > 0 and old_enough


def something_new() -> bool:
    """Whether a bid PDF turned up since the last call. It only looks in the folder, so it is cheap."""
    global _noticed
    folder = get_settings().downloads_path
    if not folder:
        return False
    there = set()
    try:
        for path in _files(folder):
            info = path.lstat()
            if _settled(info):
                there.add((path.name, info.st_size, info.st_mtime_ns))
    except OSError:
        return False  # collect says what is wrong
    new = there - _noticed
    _noticed = there
    return bool(new)


def collect(db: Session) -> int:
    """Take in every new bid PDF. Called by the worker about twice a minute."""
    folder = get_settings().downloads_path
    if not folder:
        return 0
    # No lock on the source: a worker on another computer that goes to sleep with it would stop everything.
    sources = db.scalars(select(DataSource).where(DataSource.kind == KIND, DataSource.enabled)).all()
    taken = sum(_collect(db, source, folder) for source in sources)
    db.commit()
    return taken


def _collect(db: Session, source: DataSource, folder: Path) -> int:
    user = db.get(User, source.config.get("user_id"))
    if user is None or not user.is_active or Permission.WORK_BIDS not in permissions_for(user.roles):
        _note(db, source, 0, "The person who turned this on no longer works on bids.", enabled=False)
        return 0
    taken, problem = 0, None
    try:
        files = _files(folder)
    except OSError:
        files, problem = [], "The app cannot open the Downloads folder. Docker needs permission to read it."
    for path in files:
        try:
            taken += _take(db, user, path)
        except AppError as exc:
            problem = f"{path.name} {exc.message}"
        except OSError:
            problem = f"{path.name} could not be opened."
    _note(db, source, taken, problem)
    return taken


def _note(db: Session, source: DataSource, taken: int, problem: str | None, enabled: bool = True) -> None:
    """Write down how it went. When another program holds the row, the next round does it."""
    taken += _uncounted.pop(source.id, 0)
    if not taken and enabled and problem == source.config.get("problem"):
        return
    query = select(DataSource).where(DataSource.id == source.id).with_for_update(skip_locked=True)
    row = db.scalar(query.execution_options(populate_existing=True))
    if row is None:
        _uncounted[source.id] = taken
        return
    row.enabled = row.enabled and enabled
    row.config = {**row.config, "taken": row.config.get("taken", 0) + taken, "problem": problem}
    if taken:
        row.last_success_at = utcnow()


def _take(db: Session, user: User, path: Path) -> bool:
    """One file, saved at once, so that it can be read while the next one is taken in."""
    info = path.lstat()
    if not _settled(info):
        return False
    key = (user.company_id, path.name, info.st_size, info.st_mtime_ns)
    if key in _done:
        return False
    limit = get_settings().max_upload_mb
    if info.st_size > limit * 1024 * 1024:
        raise AppError(f"is larger than {limit} MB, so it was not taken in.")
    data = path.read_bytes()
    if b"%PDF-" not in data[:1024]:
        raise AppError("is not a PDF, so it was not taken in.")
    sha = hashlib.sha256(data).hexdigest()
    known = select(StoredFile.id).where(StoredFile.company_id == user.company_id, StoredFile.sha256 == sha)
    if get_settings().keep_bid_pdfs:
        known = known.where(StoredFile.removed_at.is_(None))  # one that was removed comes back
    if db.scalar(known):
        _done.add(key)
        return False  # it came in before, this way or another
    file = store_original(db, user, path.name, "application/pdf", BytesIO(data))
    item = UploadItem(
        company_id=user.company_id,
        file_id=file.id,
        filename=path.name,
        kind="bid_pdf",
        status="queued",
        result={},
        created_by=user.id,
    )
    db.add(item)
    db.flush()
    later = utcnow() + IF_NOT_READ  # does nothing when it was read by then
    jobs.enqueue(db, "process_upload", {"upload_id": item.id}, f"upload:{item.id}", run_at=later)
    db.commit()
    to_read.append(item.id)
    _done.add(key)  # only now, because a failed commit must be tried again
    return True
