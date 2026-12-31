"""Bid PDFs that a person downloaded from GeM come in from the Downloads folder by themselves."""

import os
import time
from collections import deque

import pytest
from sqlalchemy import event, false, select, update

from app import downloads, jobs
from app.config import get_settings
from app.db import utcnow
from app.models import Bid, BidDocument, DataSource, Job, UploadItem
from app.worker import HANDLERS, read_own
from tests.conftest import make_pdf
from tests.gem_layout import whole_bid


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "downloads_path", tmp_path)
    monkeypatch.setattr(downloads, "_done", set())
    monkeypatch.setattr(downloads, "_uncounted", {})
    monkeypatch.setattr(downloads, "to_read", deque())

    def put(name, data, age=60):
        path = tmp_path / name
        path.write_bytes(data)
        os.utime(path, (time.time() - age,) * 2)
        return path

    return put


@pytest.fixture
def on(login, executive):
    client = login(executive)
    assert client.put("/api/gem-downloads", json={"enabled": True}).json()["enabled"] is True
    return client


def names(db):
    return sorted(db.scalars(select(UploadItem.filename)))


def test_a_downloaded_bid_becomes_a_tender_and_the_file_stays(folder, on, db, executive, run_jobs):
    path = folder("GeM-Bidding-7000001.pdf", whole_bid("GEM/2026/B/7000001"))
    before = path.read_bytes(), path.stat().st_mtime_ns
    assert downloads.collect(db) == 1
    run_jobs()
    item = db.scalars(select(UploadItem)).one()
    assert (item.status, item.created_by) == ("done", executive.id)
    bid = db.scalars(select(Bid)).one()
    assert bid.bid_number == "GEM/2026/B/7000001" and bid.closes_at and bid.title
    assert db.scalars(select(BidDocument)).one().bid_id == bid.id
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    state = on.get("/api/gem-downloads").json()
    assert (state["taken"], state["by"], state["problem"]) == (1, executive.name, None) and state["last_at"]


def test_the_same_pdf_comes_in_once(folder, on, db, monkeypatch):
    data = whole_bid("GEM/2026/B/7000001")
    folder("GeM-Bidding-7000001.pdf", data)
    assert downloads.collect(db) == 1
    folder("GeM-Bidding-7000001 (1).pdf", data)
    folder("GeM-Bidding-7000001-2.pdf", data)
    assert downloads.collect(db) == 0
    monkeypatch.setattr(downloads, "_done", set())  # the worker was restarted
    assert downloads.collect(db) == 0
    folder("GeM-Bidding-7000002 (1).pdf", whole_bid("GEM/2026/B/7000002"))
    assert downloads.collect(db) == 1
    assert names(db) == ["GeM-Bidding-7000001.pdf", "GeM-Bidding-7000002 (1).pdf"]


def test_other_files_are_never_opened(folder, on, db, tmp_path, monkeypatch):
    private = folder("bank statement.pdf", make_pdf("private"))
    folder("GeM-Bidding.pdf", make_pdf("x"))
    folder("GeM-Bidding-7000001.pdf.crdownload", b"%PDF-half")
    folder("my GeM-Bidding-7000001.pdf", make_pdf("x"))
    (tmp_path / "GeM-Bidding-7000003.pdf").symlink_to(private)
    (tmp_path / "GeM-Bidding-7000004.pdf").mkdir()
    opened = []
    real = type(tmp_path).read_bytes
    monkeypatch.setattr(type(tmp_path), "read_bytes", lambda self: opened.append(self.name) or real(self))
    assert downloads.collect(db) == 0
    assert opened == [] and names(db) == []


def test_a_file_that_is_still_being_written_waits(folder, on, db):
    folder("GeM-Bidding-7000001.pdf", b"")
    path = folder("GeM-Bidding-7000002.pdf", whole_bid("GEM/2026/B/7000002"), age=0)
    assert downloads.collect(db) == 0
    os.utime(path, (time.time() - 10,) * 2)
    assert downloads.collect(db) == 1


def test_a_file_that_cannot_be_used_is_named_until_it_is_gone(folder, on, db, monkeypatch):
    bad = folder("GeM-Bidding-7000001.pdf", b"<html>Error</html>")
    folder("GeM-Bidding-7000002.pdf", whole_bid("GEM/2026/B/7000002"))
    assert downloads.collect(db) == 1
    assert downloads.collect(db) == 0
    assert "GeM-Bidding-7000001.pdf is not a PDF" in on.get("/api/gem-downloads").json()["problem"]
    bad.unlink()
    downloads.collect(db)
    assert on.get("/api/gem-downloads").json()["problem"] is None
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    folder("GeM-Bidding-7000003.pdf", b"%PDF-1.4")
    downloads.collect(db)
    assert "larger than 0 MB" in on.get("/api/gem-downloads").json()["problem"]
    monkeypatch.setattr(get_settings(), "downloads_path", bad.parent / "gone")
    downloads.collect(db)
    assert "cannot open the Downloads folder" in on.get("/api/gem-downloads").json()["problem"]


def test_nothing_comes_in_while_it_is_off(folder, login, executive, admin, db, monkeypatch):
    folder("GeM-Bidding-7000001.pdf", whole_bid("GEM/2026/B/7000001"))
    client = login(executive)
    state = client.get("/api/gem-downloads").json()
    assert (state["connected"], state["enabled"]) == (True, False)
    assert downloads.collect(db) == 0
    assert login(admin).put("/api/gem-downloads", json={"enabled": True}).status_code == 403
    client.put("/api/gem-downloads", json={"enabled": True})
    client.put("/api/gem-downloads", json={"enabled": False})
    assert downloads.collect(db) == 0
    monkeypatch.setattr(get_settings(), "downloads_path", None)
    assert client.get("/api/gem-downloads").json()["connected"] is False
    assert client.put("/api/gem-downloads", json={"enabled": True}).status_code == 400
    assert downloads.collect(db) == 0
    assert login(admin).get("/api/sources").json() == []


def test_it_stops_when_the_person_no_longer_works_on_bids(folder, on, db, executive, manager, login):
    folder("GeM-Bidding-7000001.pdf", whole_bid("GEM/2026/B/7000001"))
    executive.is_active = False
    db.commit()
    assert downloads.collect(db) == 0
    client = login(manager)
    state = client.get("/api/gem-downloads").json()
    assert state["enabled"] is False and "no longer works on bids" in state["problem"]
    client.put("/api/gem-downloads", json={"enabled": True})
    assert downloads.collect(db) == 1
    assert db.scalars(select(UploadItem)).one().created_by == manager.id


def test_a_new_pdf_is_noticed_once_and_without_the_database(folder, monkeypatch):
    monkeypatch.setattr(downloads, "_noticed", set())
    assert downloads.something_new() is False
    folder("notes.pdf", b"%PDF-")
    folder("GeM-Bidding-7000001.pdf", b"%PDF-", age=0)
    assert downloads.something_new() is False  # not finished yet
    folder("GeM-Bidding-7000001.pdf", b"%PDF-")
    assert [downloads.something_new(), downloads.something_new()] == [True, False]
    folder("GeM-Bidding-7000002.pdf", b"%PDF-")
    assert downloads.something_new() is True
    monkeypatch.setattr(get_settings(), "downloads_path", None)
    assert downloads.something_new() is False


def test_a_program_that_hangs_with_a_lock_keeps_no_pdf_out(folder, on, db, run_jobs):
    """A worker on a computer that went to sleep held this row for many minutes, and nothing came in."""
    state = lambda: on.get("/api/gem-downloads").json()  # noqa: E731

    def locked(query):  # what the database answers to "for update skip locked"
        wanted = getattr(query.statement, "_for_update_arg", None)
        if (
            wanted is not None
            and wanted.skip_locked
            and DataSource.__table__ in query.statement.get_final_froms()
        ):
            query.statement = query.statement.where(false())

    folder("GeM-Bidding-7000001.pdf", whole_bid("GEM/2026/B/7000001"))
    event.listen(db, "do_orm_execute", locked)
    assert downloads.collect(db) == 1
    run_jobs()
    assert db.scalars(select(UploadItem)).one().status == "done"
    folder("GeM-Bidding-7000002.pdf", whole_bid("GEM/2026/B/7000002"))
    assert downloads.collect(db) == 1
    assert state()["taken"] == 0
    event.remove(db, "do_orm_execute", locked)
    assert downloads.collect(db) == 0
    assert (state()["taken"], state()["problem"]) == (2, None) and state()["last_at"]


def test_each_pdf_is_saved_before_the_next_one_is_read(folder, on, db, monkeypatch):
    for n in (1, 2, 3):
        folder(f"GeM-Bidding-700000{n}.pdf", whole_bid(f"GEM/2026/B/700000{n}"))
    real = downloads.store_original

    def broken(db, user, name, *rest):
        if name == "GeM-Bidding-7000002.pdf":
            raise RuntimeError("no connection to the storage")
        return real(db, user, name, *rest)

    monkeypatch.setattr(downloads, "store_original", broken)
    with pytest.raises(RuntimeError):
        downloads.collect(db)
    db.rollback()
    assert names(db) == ["GeM-Bidding-7000001.pdf"]
    monkeypatch.setattr(downloads, "store_original", real)
    assert downloads.collect(db) == 2


def test_the_worker_that_took_a_pdf_in_reads_it_and_the_queue_is_the_safety_net(folder, on, db, factory):
    """A worker on another computer took such a job and failed, because it did not have the file."""

    def last():
        db.expire_all()
        return db.scalars(select(UploadItem.status).order_by(UploadItem.id.desc())).first()

    def later():
        db.execute(update(Job).where(Job.kind == "process_upload").values(run_at=utcnow()))
        db.commit()
        while jobs.run_next(HANDLERS, factory):
            pass

    folder("GeM-Bidding-7000001.pdf", whole_bid("GEM/2026/B/7000001"))
    assert downloads.collect(db) == 1
    assert jobs.run_next(HANDLERS, factory) is False, "not for another worker yet"
    assert [read_own(factory), last(), read_own(factory)] == [True, "done", False]
    later()
    assert last() == "done" and len(db.scalars(select(BidDocument)).all()) == 1

    folder("GeM-Bidding-7000002.pdf", whole_bid("GEM/2026/B/7000002"))
    assert downloads.collect(db) == 1
    downloads.to_read.clear()  # this worker was stopped before it read the file
    later()
    assert last() == "done" and len(db.scalars(select(BidDocument)).all()) == 2
