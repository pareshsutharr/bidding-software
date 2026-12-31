"""Every bid PDF is kept. With KEEP_BID_PDFS off, only what was read stays, and a PDF that is still needed."""

import pytest
from sqlalchemy import select, update

from app import ai_reader, bid_files, downloads
from app.config import get_settings
from app.db import utcnow
from app.models import (
    AuditEvent,
    BidDocument,
    BidSourceDetails,
    DocumentRead,
    Letterhead,
    StoredFile,
    SubmissionPackage,
    UploadItem,
)
from app.storage import S3Storage, get_storage
from tests.conftest import make_pdf
from tests.gem_layout import whole_bid

NUMBER = "GEM/2026/B/7000001"


@pytest.fixture(autouse=True)
def remove(monkeypatch):
    """Most tests here are about the removal. The setting is on by default."""
    assert get_settings().keep_bid_pdfs is True
    monkeypatch.setattr(get_settings(), "keep_bid_pdfs", False)


@pytest.fixture
def client(login, executive):
    return login(executive)


@pytest.fixture
def bring(client, run_jobs):
    """Upload one PDF and let the worker read it."""

    def go(data=None, **form):
        files = {"files": ("GeM-Bidding-1.pdf", data or whole_bid(NUMBER), "application/pdf")}
        [item_id] = client.post("/api/uploads", files=files, data=form).json()["accepted"]
        run_jobs()
        return next(i for i in client.get("/api/uploads").json()["items"] if i["id"] == item_id)

    return go


def on_disk(file):
    return get_storage().path(file.storage_key).exists()


def the_file(db):
    db.expire_all()
    return db.scalars(select(StoredFile)).one()


def test_the_pdf_goes_and_everything_read_from_it_stays(bring, client, db):
    bid_id = bring()["bid_id"]
    before = client.get(f"/api/bids/{bid_id}/source-details").json()
    needs = client.get(f"/api/bids/{bid_id}/requirements").json()
    link = client.get(f"/api/bids/{bid_id}/documents/{the_file(db).id}/link").json()["url"]
    assert on_disk(the_file(db)) and any(v["file_id"] for f in before["facts"] for v in f["values"])

    assert bid_files.remove_read(db) == 1
    file = the_file(db)
    assert file.removed_at and not on_disk(file)
    after = client.get(f"/api/bids/{bid_id}/source-details").json()
    without_link = lambda d: [[{**v, "file_id": None} for v in f["values"]] for f in d["facts"]]  # noqa: E731
    assert without_link(after) == without_link(before)
    assert all(v["file_id"] is None for f in after["facts"] for v in f["values"])
    assert any(v["page"] and v["quote"] for f in after["facts"] for v in f["values"])
    for key in ("more", "terms", "links", "boq"):
        assert after[key] == before[key] and after[key]
    now = client.get(f"/api/bids/{bid_id}/requirements").json()
    assert now == [{**r, "file_id": None} for r in needs] and any(r["page"] for r in now)
    [document] = client.get(f"/api/bids/{bid_id}").json()["documents"]
    assert document["removed_at"] and document["filename"] == "GeM-Bidding-1.pdf"
    [event] = db.scalars(select(AuditEvent).where(AuditEvent.action == "bid.document_removed"))
    assert (event.bid_id, event.actor_id) == (bid_id, None)

    for path in (f"/api/bids/{bid_id}/documents/{file.id}/link", link):
        answer = client.get(path)
        assert answer.status_code == 404 and "removed this PDF after reading it" in answer.json()["detail"]
    assert client.post(f"/api/bids/{bid_id}/documents/{file.id}/read").status_code == 409
    assert bid_files.remove_read(db) == 0


@pytest.mark.parametrize("keep", [False, True])
def test_a_removed_pdf_comes_back_from_the_downloads_folder_when_pdfs_are_kept(
    keep, bring, client, db, executive, tmp_path, monkeypatch, run_jobs
):
    bid_id = bring()["bid_id"]
    bid_files.remove_read(db)
    monkeypatch.setattr(get_settings(), "keep_bid_pdfs", keep)
    monkeypatch.setattr(get_settings(), "downloads_path", tmp_path)
    monkeypatch.setattr(downloads, "_done", set())
    monkeypatch.setattr(downloads, "SETTLED_SECONDS", 0)
    (tmp_path / "GeM-Bidding-1.pdf").write_bytes(whole_bid(NUMBER))
    downloads.switch(db, executive, True)
    assert [downloads.collect(db), downloads.collect(db)] == [int(keep), 0]
    run_jobs()
    file = the_file(db)
    assert (file.removed_at is None, on_disk(file), file.kept) == (keep, keep, keep)
    assert [i.status for i in db.scalars(select(UploadItem))] == ["done"] * (1 + keep)
    status = client.get(f"/api/bids/{bid_id}/documents/{file.id}/link").status_code
    assert status == (200 if keep else 404)
    assert len(client.get(f"/api/bids/{bid_id}").json()["documents"]) == 1


@pytest.mark.parametrize("way", ["upload", "documents tab"])
def test_a_person_can_bring_it_back_and_then_it_stays(way, bring, client, db):
    bid_id = bring()["bid_id"]
    bid_files.remove_read(db)
    if way == "upload":
        assert bring()["status"] == "done"
    else:
        pdf = {"files": ("again.pdf", whole_bid(NUMBER), "application/pdf")}
        assert client.post(f"/api/bids/{bid_id}/documents", files=pdf).status_code == 201
        assert client.post(f"/api/bids/{bid_id}/documents", files=pdf).status_code == 409
    file = the_file(db)
    assert on_disk(file) and file.removed_at is None and file.kept
    assert bid_files.remove_read(db) == 0
    assert client.get(f"/api/bids/{bid_id}/documents/{file.id}/link").status_code == 200
    assert client.post(f"/api/bids/{bid_id}/documents/{file.id}/read").status_code == 202


@pytest.mark.parametrize(
    "pdf",
    [
        make_pdf(f"Bid Number: {NUMBER}\nItems: Chairs"),  # not GeM's layout, so nothing was read
        whole_bid(NUMBER, **{"Total Quantity": None}),  # read, but something is missing
    ],
)
def test_a_pdf_with_a_problem_is_kept(pdf, bring, db):
    scan = bring(pdf)["result"]["scan"]
    assert scan.get("problem") or scan["warnings"]
    assert bid_files.remove_read(db) == 0 and on_disk(the_file(db))


def test_a_pdf_without_a_bid_number_waits_for_a_person(bring, db):
    assert bring(make_pdf("a scan"))["status"] == "needs_bid_number"
    assert bid_files.remove_read(db) == 0


def test_it_stays_until_ai_has_read_it(bring, client, db):
    bring(read="yes")
    read = db.scalars(select(DocumentRead)).one()
    for status, removed in (("queued", 0), ("running", 0), ("failed", 0), ("succeeded", 1)):
        read.status = status
        db.commit()
        assert bid_files.remove_read(db) == removed, status


def test_it_stays_when_ai_is_not_set_up(bring, db, monkeypatch):
    monkeypatch.setattr(ai_reader, "get_llm", lambda: None)
    assert bring(read="yes")["reading_problem"]
    assert bid_files.remove_read(db) == 0


@pytest.mark.parametrize("use", ["letterhead", "package", "library", "new upload", "second bid"])
def test_a_file_that_is_used_elsewhere_stays(use, bring, client, db, company, executive, make_bid):
    bid_id = bring()["bid_id"]
    file = the_file(db)
    mine = {"company_id": company.id}
    if use == "letterhead":
        db.add(Letterhead(**mine, name="We", logo_file_id=file.id))
    elif use == "package":
        section = {"name": "All", "file_id": file.id, "filename": "a.pdf", "pages": 1, "size_bytes": 1}
        db.add(
            SubmissionPackage(
                **mine, bid_id=bid_id, version_no=1, pages=1, document_count=1, sections=[section],
                fingerprint="x", created_by=executive.id,
            )
        )  # fmt: skip
    elif use == "library":
        pdf = {"files": ("a.pdf", whole_bid(NUMBER), "application/pdf")}
        assert client.post("/api/documents", files=pdf).status_code == 201
    elif use == "new upload":
        db.execute(update(UploadItem).values(status="queued"))
    else:
        db.add(BidDocument(**mine, bid_id=make_bid().id, file_id=file.id))
    db.commit()
    assert bid_files.remove_read(db) == 0 and on_disk(the_file(db))


def test_every_pdf_is_kept_also_from_a_worker_with_another_setting(bring, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "keep_bid_pdfs", True)
    bring()
    assert bid_files.remove_read(db) == 0
    monkeypatch.setattr(get_settings(), "keep_bid_pdfs", False)
    assert bid_files.remove_read(db) == 0 and on_disk(the_file(db))


def test_a_removal_that_broke_off_is_finished_later(bring, db):
    bring()
    file = the_file(db)
    get_storage().delete(file.storage_key)  # the file went, but the note of it was lost
    assert bid_files.remove_read(db) == 1
    assert the_file(db).removed_at <= utcnow()


def test_s3_deletes_the_same_key():
    asked = []
    storage = S3Storage.__new__(S3Storage)
    storage.bucket = "b"
    storage.client = type("C", (), {"delete_object": lambda self, **k: asked.append(k)})()
    storage.delete("1/ab/abc")
    assert asked == [{"Bucket": "b", "Key": "1/ab/abc"}]


def test_what_was_read_names_the_source(bring, db):
    """The rule looks at these exact keys, so a change of the reader must not silently keep or drop files."""
    bring()
    data = db.scalars(select(BidSourceDetails.data).where(BidSourceDetails.source == "pdf")).one()
    [scan] = data["scans"].values()
    assert scan["warnings"] == [] and scan["details"] > 0
