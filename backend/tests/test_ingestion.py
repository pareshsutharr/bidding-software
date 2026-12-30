from datetime import UTC, datetime, timedelta
from io import BytesIO

import openpyxl
import pytest
from sqlalchemy import func, select, update

from app import jobs
from app.db import utcnow
from app.ingestion import SOURCE_KINDS
from app.models import Bid, BidDocument, DataSource, Job, StoredFile, SyncRun
from app.sources.manual import parse_date
from app.storage import S3Storage, get_storage
from app.worker import queue_due_syncs, queue_sync
from tests.conftest import make_pdf

NUMBER = "GEM/2026/B/7654321"


def upload(client, *files):
    response = client.post("/api/uploads", files=[("files", f) for f in files])
    assert response.status_code == 202, response.text
    return response.json()


def items(client):
    return {i["filename"]: i for i in client.get("/api/uploads").json()["items"]}


def test_pdf_batch_survives_a_bad_file(db, login, executive, run_jobs):
    client = login(executive)
    good = make_pdf(f"Bid Number: {NUMBER}\nDated: 01-12-2026")
    result = upload(
        client,
        ("good.pdf", good),
        ("broken.pdf", b"%PDF-1.7 not really a pdf"),
        ("scan.pdf", make_pdf("no number here")),
        ("fake.pdf", b"MZ program"),
        ("notes.docx", b"PK"),
        ("empty.pdf", b""),
    )
    assert len(result["accepted"]) == 3
    assert {r["filename"] for r in result["rejected"]} == {"fake.pdf", "notes.docx", "empty.pdf"}
    run_jobs()
    seen = items(client)
    assert {n: i["status"] for n, i in seen.items()} == {
        "good.pdf": "done",
        "broken.pdf": "failed",
        "scan.pdf": "needs_bid_number",
    }
    bid = client.get(f"/api/bids/{seen['good.pdf']['bid_id']}").json()
    assert bid["bid_number"] == NUMBER
    assert bid["title"] is None and bid["quantity"] is None  # unknown, not guessed

    link = client.get(f"/api/bids/{bid['id']}/documents/{bid['documents'][0]['file_id']}/link").json()["url"]
    assert client.get(link).content == good
    assert client.get(link[:-1] + ("0" if link[-1] != "0" else "1")).status_code == 403


def test_same_pdf_twice_is_stored_once(db, login, executive, run_jobs):
    client = login(executive)
    pdf = make_pdf(f"Bid Number: {NUMBER}")
    upload(client, ("a.pdf", pdf), ("b.pdf", pdf))
    run_jobs()
    for model in (Bid, StoredFile, BidDocument):
        assert db.scalar(select(func.count()).select_from(model)) == 1


def test_missing_bid_number_can_be_typed_in(login, executive, run_jobs):
    client = login(executive)
    accepted = upload(client, ("scan.pdf", make_pdf("nothing")))["accepted"]
    run_jobs()
    url = f"/api/uploads/{accepted[0]}/bid-number"
    assert client.post(url, json={"bid_number": "hello"}).status_code == 400
    response = client.post(url, json={"bid_number": NUMBER.lower()})
    assert response.json()["status"] == "done"
    assert (
        client.get(f"/api/bids/{response.json()['bid_id']}").json()["documents"][0]["filename"] == "scan.pdf"
    )


def test_two_bid_numbers_need_a_person(login, executive, run_jobs):
    client = login(executive)
    upload(client, ("two.pdf", make_pdf(f"{NUMBER}\nGEM/2026/B/1111111")))
    run_jobs()
    assert items(client)["two.pdf"]["status"] == "needs_bid_number"


CSV = (
    "Bid No,Items,Qty,Estimated Bid Value,Bid End Date,Reverse Auction,Unrelated\n"
    f'{NUMBER},"कुर्सी (Chairs)","1,200","₹12,50,000.50",31/12/2030 15:00:00,Yes,x\n'
    "not-a-number,Tables,5,,,,\n"
    "GEM/2026/B/2222222,Fans,abc,,,,\n"
    "GEM/2026/B/3333333,Lamps,,,31-12-2030,,\n"
    ",,,,,,\n"
)


def test_csv_reports_bad_rows_and_saves_the_rest(db, login, executive, run_jobs):
    client = login(executive)
    upload(client, ("list.csv", CSV.encode("utf-8-sig")))
    run_jobs()
    result = items(client)["list.csv"]["result"]
    assert (result["created"], result["failed"]) == (2, 2)
    assert result["errors"][0].startswith("Row 3: Bid number")
    assert "Row 4: Quantity: 'abc'" in result["errors"][1]
    bid = db.scalars(select(Bid).where(Bid.bid_number == NUMBER)).one()
    assert (str(bid.quantity), str(bid.estimated_value)) == ("1200.000", "1250000.50")
    assert bid.closes_at == datetime(2030, 12, 31, 9, 30, tzinfo=UTC) and bid.reverse_auction is True
    lamp = db.scalars(select(Bid).where(Bid.bid_number == "GEM/2026/B/3333333")).one()
    assert lamp.quantity is None and lamp.closes_at == datetime(2030, 12, 31, 18, 29, tzinfo=UTC)

    upload(client, ("list.csv", CSV.encode("utf-8-sig")))
    run_jobs()
    assert client.get("/api/uploads").json()["items"][0]["result"]["unchanged"] == 2


def test_xlsx_list(db, login, executive, run_jobs):
    book = openpyxl.Workbook()
    book.active.append(["Bid Number", "Item", "Quantity"])
    book.active.append([NUMBER, "Chairs", 12.5])
    buffer = BytesIO()
    book.save(buffer)
    client = login(executive)
    upload(client, ("list.xlsx", buffer.getvalue()))
    run_jobs()
    assert str(db.scalars(select(Bid)).one().quantity) == "12.500"


def test_list_without_bid_number_column_fails_clearly_and_can_be_retried(login, executive, run_jobs):
    client = login(executive)
    accepted = upload(client, ("list.csv", b"Item,Qty\nChairs,4\n"))["accepted"]
    run_jobs()
    item = items(client)["list.csv"]
    assert item["status"] == "failed" and "Bid number" in item["error"]
    retry, dismiss = (f"/api/uploads/{accepted[0]}/{action}" for action in ("retry", "dismiss"))
    assert client.post(retry).json()["status"] == "queued"
    assert client.post(dismiss).status_code == 409
    run_jobs()
    assert client.get("/api/home").json()["tasks"][0]["link"] == "/uploads"
    assert client.post(dismiss).json()["status"] == "dismissed"
    assert not [t for t in client.get("/api/home").json()["tasks"] if t["link"] == "/uploads"]


@pytest.mark.parametrize("text", ["05/02/2027", "05-02-2027", "2027-02-05", "05.02.2027"])
def test_dates_are_day_first(text):
    assert parse_date(text).date().isoformat() == "2027-02-05"


@pytest.fixture
def source(db, company):
    config = {"count": 30, "seed": 3, "anchor": utcnow().isoformat()}
    source = DataSource(company_id=company.id, kind="mock", name="Mock", config=config)
    db.add(source)
    db.commit()
    return source


def test_sync_is_idempotent_and_labelled(db, source, run_jobs):
    for _ in range(2):
        assert queue_sync(db, source.id)
        assert not queue_sync(db, source.id)  # already waiting
        db.commit()
        run_jobs()
    runs = db.scalars(select(SyncRun).order_by(SyncRun.id)).all()
    assert [(r.created_count, r.unchanged_count, r.status) for r in runs] == [
        (30, 0, "succeeded"),
        (0, 30, "succeeded"),
    ]
    assert db.scalar(select(func.count()).select_from(Bid).where(Bid.is_mock)) == 30
    db.refresh(source)
    assert source.last_success_at


def test_failed_sync_retries_then_succeeds(db, source, run_jobs, monkeypatch):
    calls = []

    class Flaky:
        key, is_mock = "flaky", True

        def __init__(self, config):
            pass

        def fetch(self):
            calls.append(1)
            yield {"bid_number": NUMBER}
            if len(calls) == 1:
                raise ConnectionError("secret-token in address")

    monkeypatch.setitem(SOURCE_KINDS, "mock", Flaky)
    queue_sync(db, source.id)
    db.commit()
    run_jobs()
    job = db.scalars(select(Job).execution_options(populate_existing=True)).one()
    assert job.status == "queued" and job.run_at > utcnow()
    run = db.scalars(select(SyncRun)).one()
    assert run.status == "failed" and "secret" not in run.error
    db.execute(update(Job).values(run_at=utcnow()))
    db.commit()
    run_jobs()
    assert db.scalars(select(SyncRun.status).order_by(SyncRun.id)).all() == ["failed", "succeeded"]


def test_schedule_waits_for_the_interval(db, source, run_jobs):
    assert queue_due_syncs(db) == 0  # manual only
    source.interval_minutes = 60
    db.commit()
    assert queue_due_syncs(db) == 1
    run_jobs()
    assert queue_due_syncs(db) == 0
    db.execute(update(SyncRun).values(started_at=utcnow() - timedelta(minutes=61)))
    assert queue_due_syncs(db) == 1


def test_job_from_a_dead_worker_is_picked_up(db, factory):
    jobs.enqueue(db, "x", {})
    db.commit()
    assert jobs.claim(db).attempts == 1
    assert jobs.claim(db) is None
    db.execute(update(Job).values(lease_until=utcnow() - timedelta(seconds=1)))
    db.commit()
    assert jobs.claim(db).attempts == 2


def test_job_stops_after_its_last_attempt(db, factory):
    def always_fails(*_):
        raise RuntimeError("no")

    jobs.enqueue(db, "x", {})
    db.commit()
    for _ in range(5):
        db.execute(update(Job).values(run_at=utcnow()))
        db.commit()
        assert jobs.run_next({"x": always_fails}, factory)
    assert db.scalar(select(Job.status)) == "failed"


def test_local_storage_stays_in_its_folder():
    with pytest.raises(ValueError, match="outside"):
        get_storage().read("../../etc/passwd")


def test_s3_storage_round_trip(monkeypatch):
    from moto import mock_aws

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    with mock_aws():
        storage = S3Storage("bids", None, "ap-south-1")
        storage.client.create_bucket(
            Bucket="bids", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"}
        )
        storage.put("1/ab/abc", BytesIO(b"data"), "application/pdf")
        assert storage.read("1/ab/abc") == b"data"
        file = StoredFile(id=1, storage_key="1/ab/abc", filename="बोली.pdf")
        assert "X-Amz-Signature" in storage.link(file)
