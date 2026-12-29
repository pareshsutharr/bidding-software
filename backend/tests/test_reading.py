"""The AI reader, with an invented reader in place of Claude."""

from datetime import datetime
from decimal import Decimal

import anthropic
import httpx2
import pytest

from app import reading
from app.config import get_settings
from app.details import proven
from app.llm import AiBusy, AiError, Answer, AnthropicProvider
from app.models import Bid, BidRequirement, BidSourceDetails, DocumentRead
from app.reading import Pages, Reading, convert, quote_shows
from app.sources.manual import IST
from tests.conftest import make_pdf

PAGE = """Bid Number: {number}
Items: Sofa, Revolving Chair
Organisation: Test Police Office
State: Gujarat
Total quantity: 65
EMD amount: 18,960
Minimum turnover: 2800000
Bid end: 04-01-2030 15:00
Sample required: No
Documents: Experience Criteria, Bidder Turnover, ISO certificate"""
PAGE_2 = "Line: Sofa (V3) x 20\nATC: Supplier must give two years warranty."


@pytest.fixture
def client(login, executive):
    return login(executive)


@pytest.fixture
def start(client, run_jobs):
    def go(bid, *pages, name="bid.pdf", run=True):
        pdf = make_pdf(*(p.format(number=bid.bid_number) for p in pages))
        added = client.post(f"/api/bids/{bid.id}/documents", files=[("files", (name, pdf))])
        assert added.status_code == 201, added.text
        file_id = added.json()["file_id"]
        asked = client.post(f"/api/bids/{bid.id}/documents/{file_id}/read")
        assert asked.status_code == 202, asked.text
        if run:
            run_jobs()
        return file_id

    return go


def reads(client, bid):
    return client.get(f"/api/bids/{bid.id}/reads").json()


def facts(client, bid):
    details = client.get(f"/api/bids/{bid.id}/source-details").json()
    return details, {f["key"]: f for f in details["facts"]}


# --- small rules -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "text", "value"),
    [
        ("money", "18,960", Decimal(18960)), ("money", "₹ 1,00,000.50", Decimal("100000.50")),
        ("money", "28 Lakh", None), ("number", "-3", None), ("number", "NaN", None),
        ("yes_no", "Yes", True), ("yes_no", "maybe", None), ("text", "  ", None),
        ("date", "2030-01-04T15:00", datetime(2030, 1, 4, 15, tzinfo=IST)), ("date", "soon", None),
        ("date", "2030-01-04T09:30:00+00:00", datetime(2030, 1, 4, 15, tzinfo=IST)),
    ],
)  # fmt: skip
def test_convert(kind, text, value):
    assert convert(kind, text) == value


@pytest.mark.parametrize(
    ("kind", "value", "quote", "ok"),
    [
        ("money", Decimal(2800000), "Minimum Average Annual Turnover 28 Lakh (s)", True),
        ("money", Decimal(2800000), "Turnover 18 Lakh (s)", False),
        ("money", Decimal(18960), "EMD Amount 18960", True),
        ("money", Decimal(18960), "EMD Amount 1,18,960", False),
        ("date", datetime(2030, 1, 4, 15, tzinfo=IST), "Bid End 04-01-2030 15:00:00", True),
        ("date", datetime(2030, 1, 4, 15, tzinfo=IST), "Bid End 04-01-2030 03:00 PM", True),
        ("date", datetime(2030, 1, 5, 15, tzinfo=IST), "Bid End 04-01-2030 15:00:00", False),
        ("yes_no", True, "Sample required", True),
    ],
)
def test_quote_must_hold_the_value(kind, value, quote, ok):
    assert quote_shows(kind, value, quote) is ok


def test_quote_is_looked_up_in_the_pdf():
    pages = Pages(make_pdf("Cover", "EMD  Amount:  18960"))
    assert pages.find("EMD amount: 18960", 2) == 2
    assert pages.find("EMD Amount 18960", 1) == 2  # wrong page number is put right
    assert pages.find("EMD Amount 99999", 2) is None
    assert pages.find("...", 1) is None


# --- whole readings --------------------------------------------------------------------------------


def test_reading_fills_blanks_and_lists_documents(client, start, make_bid, db):
    bid = make_bid("SHORTLISTED")
    start(bid, PAGE, PAGE_2)
    state = reads(client, bid)
    assert (state["items"][0]["status"], state["items"][0]["pages"], state["is_mock"]) == (
        "succeeded",
        2,
        True,
    )
    body = client.get(f"/api/bids/{bid.id}").json()
    assert (body["title"], body["quantity"], body["emd_amount"]) == (
        "Sofa, Revolving Chair",
        "65.000",
        "18960.00",
    )
    assert datetime.fromisoformat(body["closes_at"]) == datetime(2030, 1, 4, 15, tzinfo=IST)
    details, found = facts(client, bid)
    emd = found["emd_amount"]["values"][0]
    assert (emd["source"], emd["page"], emd["checked"]) == ("pdf", 1, True)
    assert found["minimum_turnover"]["values"][0]["value"] == "2800000"
    assert details["boq"][0]["quantity"] == "20"
    assert [(t["text"], t["page"]) for t in details["terms"]] == [
        ("Supplier must give two years warranty.", 2)
    ]
    rows = client.get(f"/api/bids/{bid.id}/requirements").json()
    assert [(r["doc_type"], r["page"], r["quote_found"]) for r in rows] == [
        ("experience", 1, True), ("turnover", 1, True), ("iso", 1, True)
    ]  # fmt: skip
    letter = client.get(f"/api/bids/{bid.id}/letter").json()
    assert letter["terms"] == 1 and "1. Supplier must give two years warranty." in letter["body"]


def test_pdf_never_overwrites_what_the_bid_says(client, start, make_bid):
    bid = make_bid("SHORTLISTED", emd_amount=Decimal(500))
    start(bid, PAGE)
    _, found = facts(client, bid)
    assert [v["source"] for v in found["emd_amount"]["values"]] == ["manual", "pdf"]
    assert (
        found["emd_amount"]["differs"] and client.get(f"/api/bids/{bid.id}").json()["emd_amount"] == "500.00"
    )
    assert client.post(f"/api/bids/{bid.id}/facts/emd_amount/use").status_code == 204
    body = client.get(f"/api/bids/{bid.id}").json()
    assert body["emd_amount"] == "18960.00" and "page 1" in body["versions"][0]["reason"]
    assert client.post(f"/api/bids/{bid.id}/facts/category/use").status_code == 404


def test_a_value_the_quote_does_not_prove_is_shown_but_not_used(client, start, make_bid, db, monkeypatch):
    class Wrong:
        def read_pdf(self, pdf, system, question, shape):
            fact = {"key": "emd_amount", "value": "99999", "page": 1, "quote": "EMD amount: 18,960"}
            made_up = {"key": "quantity", "value": "7", "page": 1, "quote": "Quantity is 7"}
            term = {"key": "minimum_turnover", "value": "5", "page": 1, "quote": "Turnover is 5"}
            data = dict(facts=[fact, made_up, term], items=[], required_documents=[], added_terms=[])
            return Answer(shape.model_validate(data), "mock", 1, 1, None)

    monkeypatch.setattr(reading, "get_llm", Wrong)
    bid = make_bid("SHORTLISTED")
    start(bid, PAGE)
    body = client.get(f"/api/bids/{bid.id}").json()
    assert body["emd_amount"] is None and body["quantity"] is None
    _, found = facts(client, bid)
    assert found["emd_amount"]["values"][0]["checked"] is False and not found["emd_amount"]["in_use"]
    assert found["minimum_turnover"]["values"][0]["value"] == "5" and not found["minimum_turnover"]["in_use"]
    row = db.query(BidSourceDetails).filter_by(bid_id=bid.id, source="pdf").one()
    assert "minimum_turnover" not in proven(row)  # so it cannot change the score
    # A person who has looked at the PDF can confirm it.
    url = f"/api/bids/{bid.id}/facts/minimum_turnover"
    assert client.put(url, json={"value": "5"}).status_code == 204
    assert facts(client, bid)[1]["minimum_turnover"]["in_use"]


def test_correction_wins_and_can_be_taken_back(client, start, make_bid):
    bid = make_bid("SHORTLISTED")
    start(bid, PAGE)
    url = f"/api/bids/{bid.id}/facts/"
    assert client.put(url + "sample_required", json={"value": True}).status_code == 204
    _, found = facts(client, bid)
    assert [(v["source"], v["value"]) for v in found["sample_required"]["values"]] == [
        ("manual", True), ("pdf", False)
    ]  # fmt: skip
    assert client.put(url + "sample_required", json={"value": None}).status_code == 204
    assert facts(client, bid)[1]["sample_required"]["values"][0]["source"] == "pdf"
    assert client.put(url + "minimum_turnover", json={"value": "lots"}).status_code == 400
    assert client.put(url + "emd_amount", json={"value": "5"}).status_code == 400
    assert client.put(url + "nonsense", json={"value": "5"}).status_code == 404


def test_reading_again_keeps_what_a_person_did(client, start, make_bid, run_jobs, db):
    bid = make_bid("SHORTLISTED")
    file_id = start(bid, PAGE)
    rows = client.get(f"/api/bids/{bid.id}/requirements").json()
    body = {"name": rows[0]["name"], "doc_type": "experience", "not_needed_reason": "Exempt as MSE"}
    client.put(f"/api/requirements/{rows[0]['id']}", json=body)
    db.query(BidRequirement).filter_by(id=rows[1]["id"]).update({"name": "Old wording"})
    db.commit()
    client.post(f"/api/bids/{bid.id}/documents/{file_id}/read")
    run_jobs()
    again = client.get(f"/api/bids/{bid.id}/requirements").json()
    assert sorted(r["name"] for r in again) == ["Bidder Turnover", "Experience Criteria", "ISO certificate"]
    assert next(r for r in again if r["id"] == rows[0]["id"])["status"] == "not_needed"


def test_pdf_of_another_bid_is_refused_before_paying(client, start, make_bid):
    bid = make_bid("SHORTLISTED")
    start(bid, "Bid Number: GEM/2026/B/9999999\nEMD amount: 5")
    item = reads(client, bid)["items"][0]
    assert item["status"] == "failed" and "GEM/2026/B/9999999" in item["error"] and item["model"] is None


def test_double_click_and_daily_limit(client, start, make_bid, monkeypatch):
    bid = make_bid("SHORTLISTED")
    file_id = start(bid, PAGE, run=False)
    url = f"/api/bids/{bid.id}/documents/{file_id}/read"
    assert client.post(url).status_code == 409
    monkeypatch.setattr(get_settings(), "ai_reads_per_day", 1)
    other = make_bid()
    assert client.post(f"/api/bids/{other.id}/documents/{file_id}/read").status_code == 404
    pdf = [("files", ("b.pdf", make_pdf("Another document")))]
    second = client.post(f"/api/bids/{other.id}/documents", files=pdf).json()["file_id"]
    limited = client.post(f"/api/bids/{other.id}/documents/{second}/read")
    assert limited.status_code == 409 and "limit of 1" in limited.json()["detail"]
    assert reads(client, bid)["left_today"] == 0


def test_without_a_key_it_says_so(client, make_bid, monkeypatch):
    monkeypatch.setattr(reading, "get_llm", lambda: None)
    bid = make_bid()
    pdf = make_pdf("x")
    file_id = client.post(f"/api/bids/{bid.id}/documents", files=[("files", ("a.pdf", pdf))]).json()[
        "file_id"
    ]
    response = client.post(f"/api/bids/{bid.id}/documents/{file_id}/read")
    assert response.status_code == 409 and "ANTHROPIC_API_KEY" in response.json()["detail"]


@pytest.mark.parametrize(
    ("error", "status", "text"),
    [(AiBusy("Claude is down."), "queued", "tried again"), (AiError("No credit."), "failed", "No credit.")],
)  # fmt: skip
def test_failures_are_shown_and_never_look_finished(
    client, start, make_bid, monkeypatch, db, error, status, text
):
    class Broken:
        def read_pdf(self, *_):
            raise error

    monkeypatch.setattr(reading, "get_llm", Broken)
    bid = make_bid("SHORTLISTED")
    start(bid, PAGE)
    item = reads(client, bid)["items"][0]
    assert item["status"] == status and text in item["error"]
    assert client.get(f"/api/bids/{bid.id}/requirements").json() == []


# --- the real provider, with the network replaced --------------------------------------------------


def provider(answer: httpx2.Response) -> AnthropicProvider:
    made = AnthropicProvider("test-key", "claude-opus-5-6")
    transport = httpx2.MockTransport(lambda request: answer)
    made.client = anthropic.Anthropic(
        api_key="test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=transport)
    )
    return made


@pytest.mark.parametrize(
    ("code", "message", "expected", "text"),
    [
        (401, "bad key", AiError, "API key"), (429, "slow down", AiBusy, "too many"),
        (529, "overloaded", AiBusy, "not available"),
        (400, "Your credit balance is low", AiError, "credit"),
        (400, "bad pdf", AiError, "error 400"), (404, "no model", AiError, "LLM_MODEL"),
    ],
)  # fmt: skip
def test_api_errors_become_plain_messages(code, message, expected, text):
    body = {"type": "error", "error": {"type": "x", "message": message}}
    with pytest.raises(expected, match=text):
        provider(httpx2.Response(code, json=body)).read_pdf(b"%PDF", "s", "q", Reading)


def test_one_reading_is_recorded_with_its_requester(client, start, make_bid, db, executive):
    bid = make_bid("NEW")
    start(bid, PAGE)
    read = db.query(DocumentRead).filter_by(bid_id=bid.id).one()
    assert read.created_by == executive.id and read.finished_at
    assert db.get(Bid, bid.id).status == "NEW"  # reading never moves a bid


# --- bid PDFs that a person downloaded from GeM ----------------------------------------------------


def bring(client, *files, read="yes"):
    sent = client.post("/api/uploads", files=[("files", f) for f in files], data={"read": read})
    assert sent.status_code == 202, sent.text
    return sent.json()["accepted"]


def uploads(client):
    return {i["filename"]: i for i in client.get("/api/uploads").json()["items"]}


def test_a_pdf_from_gem_becomes_a_full_tender_at_once(client, run_jobs, db):
    number = "GEM/2026/B/7654321"
    assert client.get("/api/intake").json() == {"last_added": None, "last_pdf": None, "readings_left": 50}
    bring(
        client,
        ("bid.pdf", make_pdf(PAGE.format(number=number), PAGE_2)),
        ("list.csv", f"Bid number\n{number}".encode()),
    )
    run_jobs()
    seen = uploads(client)
    item = seen["bid.pdf"]
    assert (item["status"], item["reading"], item["reading_problem"]) == ("done", "succeeded", None)
    assert seen["list.csv"]["reading"] is None  # only bid PDFs are read
    bid = client.get(f"/api/bids/{item['bid_id']}").json()
    assert bid["bid_number"] == number and bid["title"] == "Sofa, Revolving Chair"
    assert Decimal(bid["emd_amount"]) == 18960 and bid["closes_at"].startswith("2030-01-04T15:00")
    state = client.get("/api/intake").json()
    assert state["readings_left"] == 49 and state["last_pdf"] and state["last_added"]
    assert db.query(DocumentRead).count() == 1


def test_the_same_pdf_is_never_paid_for_twice(client, run_jobs, db):
    pdf = make_pdf(PAGE.format(number="GEM/2026/B/7654321"))
    bring(client, ("a.pdf", pdf), ("b.pdf", pdf))
    run_jobs()
    bring(client, ("c.pdf", pdf))
    run_jobs()
    assert {i["reading"] for i in uploads(client).values()} == {"succeeded"}
    assert db.query(DocumentRead).count() == 1


def test_a_pdf_is_read_only_if_asked(client, run_jobs, db):
    bring(client, ("a.pdf", make_pdf(PAGE.format(number="GEM/2026/B/7654321"))), read="no")
    run_jobs()
    item = uploads(client)["a.pdf"]
    assert item["status"] == "done" and item["reading"] is None and item["reading_problem"] is None
    assert db.query(DocumentRead).count() == 0


def test_a_pdf_that_cannot_be_read_now_is_kept_and_says_why(client, run_jobs, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_reads_per_day", 1)
    pdfs = [(f"{n}.pdf", make_pdf(PAGE.format(number=f"GEM/2026/B/765432{n}"))) for n in (1, 2)]
    bring(client, *pdfs)
    run_jobs()
    seen = uploads(client)
    assert (seen["1.pdf"]["reading"], seen["2.pdf"]["reading"]) == ("succeeded", None)
    assert seen["2.pdf"]["status"] == "done" and seen["2.pdf"]["bid_id"]
    assert "limit of 1" in seen["2.pdf"]["reading_problem"]
    assert client.get("/api/intake").json()["readings_left"] == 0


def test_a_scan_is_read_once_its_number_is_typed_in(client, run_jobs):
    (item_id,) = bring(client, ("scan.pdf", make_pdf("nothing")))
    run_jobs()
    assert uploads(client)["scan.pdf"]["status"] == "needs_bid_number"
    typed = client.post(f"/api/uploads/{item_id}/bid-number", json={"bid_number": "GEM/2026/B/7654321"})
    assert typed.json()["status"] == "done" and typed.json()["reading"] == "queued"
    run_jobs()
    assert uploads(client)["scan.pdf"]["reading"] == "succeeded"
