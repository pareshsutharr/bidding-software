"""The button "Fetch bids". Apify is replaced by a stand-in here, so no test costs anything."""

import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from apify_client.errors import ApifyApiError
from impit import ConnectError
from pydantic import SecretStr
from sqlalchemy import select, update

import app
from app import apify
from app.apify import Config, judge
from app.bids import MANUAL_EDIT, BidRecord, apply_record
from app.config import get_settings
from app.db import utcnow
from app.models import Bid, BidRequirement, BidSourceDetails, Keyword, Notification, SyncRun
from app.sources.apify_gem import FIELDS, RunInfo, clean, convert, web_link
from tests.conftest import make_pdf

NUMBER = "GEM/2026/B/8123845"
TOKEN = "apify_api_do-not-leak"


def row(number=NUMBER, **changes):
    """One bid, shaped like the tool's published output."""
    return {
        "bidNumber": number,
        "bidKind": "bid",
        "items": "Sofa Set (V3)",
        "quantity": 24,
        "ministry": "Ministry of Railways",
        "department": "Indian Railways",
        "startAt": "2026-12-20T17:00:00+05:30",
        "endAt": "2030-01-10T15:00:00+05:30",
        "status": "open",
        "isBoq": False,
        "url": "https://bidplus.gem.gov.in/showbidDocument/9988996",
        "detailsParsed": True,
        "bidOpeningAt": "2030-01-10T15:30:00+05:30",
        "offerValidityDays": 90,
        "organisation": "Western Railway",
        "estimatedBidValue": 346668.5,
        "emdRequired": True,
        "emdAmount": 10000,
        "epbgPercent": 3,
        "minimumTurnover": 1500000,
        "eligibility": {"msePurchasePreference": True, "startupRelaxation": False},
        "requiredDocumentsText": "Experience Criteria. Write to buyer.x@railnet.gov.in",
        "documentLinks": [{"url": "https://fulfilment.gem.gov.in/a.csv", "page": 2}, {"url": "javascript:x"}],
        "boqLineItems": [{"itemNumber": "1", "title": "Sofa", "quantity": "12", "unit": "pieces"}],
        **changes,
    }


class FakeApify:
    """Each keyword has its own rows. A run is over once it was looked at `looks` times."""

    def __init__(self):
        self.rows, self.output, self.end = {}, {"stopReason": "complete"}, "SUCCEEDED"
        self.starts, self.aborted, self.runs = [], [], {}
        self.start_error, self.look_errors, self.looks = None, 0, 1
        self.cost, self.cost_final = None, False

    def start(self, run_input, max_charge, timeout):
        self.starts.append((run_input, max_charge))
        if self.start_error:
            raise self.start_error
        run_id = f"run{len(self.starts)}"
        self.runs[run_id] = {"word": run_input["keyword"], "left": self.looks, "status": "RUNNING"}
        return self._info(run_id)

    def _info(self, run_id):
        return RunInfo(run_id, self.runs[run_id]["status"], run_id, run_id, self.cost, self.cost_final)

    def look(self, run_id):
        if self.look_errors:
            self.look_errors -= 1
            raise ConnectionError(f"lost, token {TOKEN}")
        run = self.runs[run_id]
        run["left"] -= 1
        if run["left"] <= 0 and run["status"] == "RUNNING":
            run["status"] = self.end
        return self._info(run_id)

    def abort(self, run_id):
        self.aborted.append(run_id)
        self.runs[run_id]["status"] = "ABORTED"

    def summary(self, run):
        return self.output

    def items(self, run, offset, limit):
        return self.rows.get(self.runs[run.id]["word"], [])[offset : offset + limit]


@pytest.fixture
def fake(monkeypatch):
    fake = FakeApify()
    monkeypatch.setattr(apify, "make_gateway", lambda: fake)
    monkeypatch.setattr(get_settings(), "apify_token", SecretStr(TOKEN))
    return fake


@pytest.fixture
def keyword(db, company):
    def add(text, enabled=True, leave_out=()):
        db.add(
            Keyword(
                company_id=company.id, text=text, match="contains", exclude=list(leave_out), enabled=enabled
            )
        )
        db.commit()

    return add


@pytest.fixture
def press(login, executive):
    client = login(executive)

    def button(url="/api/gem/fetch"):
        return client.post(url)

    button.client = client
    button.status = lambda: client.get("/api/gem/fetch").json()
    return button


@pytest.fixture
def work(db):
    """The worker, until there is nothing left to do. Or only some steps of it."""

    def run(steps=300):
        for _ in range(steps):
            if not apify.advance(db):
                break
        else:
            assert steps < 300, "the fetch never ends"
        db.expire_all()

    return run


@pytest.fixture
def limits(login, admin):
    client = login(admin)

    def change(daily="1.00", monthly="5.00", enabled=True):
        body = {"enabled": enabled, "daily_limit_usd": daily, "monthly_limit_usd": monthly}
        return client.put("/api/gem/settings", json=body)

    change.read = lambda: client.get("/api/gem/settings")
    return change


def bids(db):
    return {b.bid_number: b for b in db.scalars(select(Bid).order_by(Bid.bid_number))}


def runs(db):
    return db.scalars(select(SyncRun).order_by(SyncRun.id)).all()


# --- one press ----------------------------------------------------------------------------------------


def test_one_press_brings_the_bids_of_every_active_keyword(db, fake, keyword, press, work, run_jobs):
    keyword("Sofa")
    keyword("Revolving Chair")
    keyword("Towel", enabled=False)
    fake.rows = {
        "Sofa": [row(), row("GEM/2026/B/8000001")],
        "Revolving Chair": [row("GEM/2026/B/8000002", items="Revolving Chair"), row()],
    }
    assert press.status()["keywords"] == 2 and press.status()["fetch"] is None
    answer = press()
    assert answer.status_code == 202
    assert (answer.json()["fetch"]["state"], answer.json()["fetch"]["of"]) == ("running", 2)
    assert fake.starts == []  # the button only leaves a note for the worker
    work()
    assert [i["keyword"] for i, _ in fake.starts] == ["Sofa", "Revolving Chair"]
    fetch = press.status()["fetch"]
    assert (fetch["state"], fetch["message"], fetch["notes"]) == ("finished", "", [])
    assert fetch["counts"] == {"created": 3, "updated": 0, "unchanged": 1, "left_out": 0, "failed": 0}
    assert len(bids(db)) == 3
    assert [r.status for r in runs(db)] == ["succeeded", "succeeded"]
    assert run_jobs() >= 1  # the new bids get their score


def test_everything_the_document_says_is_saved(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows = {"Sofa": [row()]}
    press()
    work()
    bid = bids(db)[NUMBER]
    assert bid.closes_at == datetime(2030, 1, 10, 9, 30, tzinfo=UTC)  # 15:00 IST
    assert (bid.title, bid.quantity, bid.emd_amount) == ("Sofa Set (V3)", 24, 10000)
    assert (str(bid.estimated_value), bid.organisation) == ("346668.50", "Western Railway")
    data = press.client.get(f"/api/bids/{bid.id}/source-details").json()
    shown = {f["label"]: f["values"] for f in data["facts"]}
    assert [(v["source"], v["value"]) for v in shown["EMD"]] == [("apify", "10000")]
    assert shown["Minimum yearly turnover"][0]["value"] == "1500000"
    assert shown["ePBG required"] == []  # not found, not guessed
    assert (data["boq"][0]["quantity"], data["boq"][0]["unit"]) == ("12", "pieces")
    assert data["links"] == [{"url": "https://fulfilment.gem.gov.in/a.csv", "page": 2}]
    assert data["document_url"] == "https://bidplus.gem.gov.in/showbidDocument/9988996"
    assert data["document_read_at"]


def test_apify_is_asked_for_every_detail_and_only_for_what_is_new(db, fake, keyword, press, work):
    keyword("Sofa")
    press()
    work()
    db.execute(update(SyncRun).values(cost_usd=0))
    config = apify.find_source(db, runs(db)[0].company_id)
    config.config = {**config.config, "searched": {}}
    db.commit()
    assert press().status_code == 202
    work()
    (first, charge), (second, _) = fake.starts
    assert first == second  # with other values, Apify would send, and charge, everything again
    assert first["onlyNewSinceLastRun"] is True and 10 < len(first["stateKey"]) <= 64
    assert (first["status"], first["maxResults"]) == ("open", 750)
    asked = ("Details", "Eligibility", "QualificationText", "DocumentLinks", "BoqLineItems")
    assert all(first[f"include{name}"] is True for name in asked)
    assert charge == Decimal("1.00")
    assert apify.run_input("Sofa", "a")["stateKey"] == apify.run_input(" sofa", "a")["stateKey"]
    assert apify.run_input("Sofa", "a")["stateKey"] != apify.run_input("Bed", "a")["stateKey"]


def test_bids_show_up_while_a_run_still_goes_on(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.looks = 50
    fake.rows = {"Sofa": [row()]}
    press()
    work(2)
    assert len(bids(db)) == 1
    fake.rows["Sofa"].append(row("GEM/2026/B/8000009"))
    work(1)
    fetch = press.status()["fetch"]
    assert (fetch["state"], fetch["keyword"], fetch["counts"]["created"]) == ("running", "Sofa", 2)
    work(3)
    assert len(bids(db)) == 2 and press.status()["fetch"]["counts"]["unchanged"] == 0


def test_a_second_press_while_it_runs_starts_nothing(db, fake, keyword, press, work):
    keyword("Sofa")
    press()
    work(1)
    assert press().status_code == 202
    work()
    assert len(fake.starts) == 1


def test_the_same_keyword_waits_fifteen_minutes(db, fake, keyword, press, work, monkeypatch):
    keyword("Sofa")
    press()
    work()
    again = press()
    assert again.status_code == 409 and "minutes ago" in again.json()["detail"]
    keyword("Bed")
    press()
    work()
    assert [i["keyword"] for i, _ in fake.starts] == ["Sofa", "Bed"]
    later = utcnow() + timedelta(minutes=16)
    monkeypatch.setattr(apify, "utcnow", lambda: later)
    press()
    work()
    assert len(fake.starts) == 4


def test_what_a_keyword_leaves_out_and_reverse_auctions_do_not_come_in(db, fake, keyword, press, work):
    keyword("Sofa", leave_out=["repair"])
    others = [
        row("GEM/2026/R/700001", bidKind="reverseAuction"),
        row("GEM/2026/B/8000003", items="Sofa Repair"),
    ]
    fake.rows = {"Sofa": [row(), *others]}
    press()
    work()
    assert list(bids(db)) == [NUMBER] and press.status()["fetch"]["counts"]["left_out"] == 2


def test_a_word_that_is_no_longer_left_out_brings_its_bids_back(
    db, fake, keyword, press, work, monkeypatch, company
):
    keyword("Sofa", leave_out=["repair"])
    word = db.scalars(select(Keyword)).one()
    names, later = [], utcnow()
    for leave_out in (["repair"], ["repair", "hire"], ["hire"], ["hire"]):
        word.exclude, later = leave_out, later + timedelta(minutes=20)
        db.commit()
        monkeypatch.setattr(apify, "utcnow", lambda now=later: now)
        press()
        work()
        names.append(fake.starts[-1][0]["stateKey"])
    # One word more to leave out changes nothing at Apify. One less makes it send every bid again.
    assert len(names) == 4 and names[0] == names[1] != names[2] == names[3]


def test_a_bad_row_is_named_and_the_others_are_saved(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows = {"Sofa": [row(None), row("GEM/2026/B/5555555", endAt="tomorrow"), row()]}
    press()
    work()
    fetch = press.status()["fetch"]
    assert list(bids(db)) == [NUMBER] and fetch["counts"]["failed"] == 1
    assert fetch["counts"]["left_out"] == 1  # without a number it is no bid
    assert "GEM/2026/B/5555555" in fetch["notes"][0]


def test_a_word_that_is_too_short_is_left_out_and_said(db, fake, keyword, press, work):
    keyword("AC")
    keyword("Sofa")
    press()
    work()
    assert [i["keyword"] for i, _ in fake.starts] == ["Sofa"]
    assert "“AC”" in press.status()["fetch"]["notes"][0]


def test_many_rows_come_in_page_by_page_and_none_is_lost(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows = {"Sofa": [row(f"GEM/2026/B/{9000000 + i}") for i in range(120)]}
    press()
    work()
    assert len(bids(db)) == 120 and press.status()["fetch"]["counts"]["created"] == 120


# --- bids that are here already -----------------------------------------------------------------------


def test_a_known_bid_keeps_what_people_and_the_pdf_said(db, fake, keyword, press, work, company, executive):
    record = BidRecord(bid_number=NUMBER, quantity=5, closes_at=datetime(2030, 1, 5, 9, 30, tzinfo=UTC))
    apply_record(db, company_id=company.id, record=record, source=MANUAL_EDIT, actor=executive)
    db.commit()
    keyword("Sofa")
    fake.rows = {"Sofa": [row()]}
    press()
    work()
    bid = bids(db)[NUMBER]
    assert (bid.quantity, bid.ministry) == (5, "Ministry of Railways")  # only blanks are filled
    assert bid.closes_at == datetime(2030, 1, 10, 9, 30, tzinfo=UTC)  # GeM moved the closing time


def asked_for(db):
    db.expire_all()
    return {r.name: (r.doc_type, r.source) for r in db.scalars(select(BidRequirement))}


def test_what_the_buyer_asks_for_is_listed_and_matched_before_the_pdf_is_read(
    db, fake, keyword, press, work, monkeypatch
):
    keyword("Sofa")
    text = "Past Performance,Bidder Turnover,Certificate (Requested, in ATC),Bidder  Turnover *In case any, x"
    fake.rows = {"Sofa": [row(requiredDocumentsText=text)]}
    files = [("files", ("Past Performance - Sofa.pdf", make_pdf("x")))]
    paper = press.client.post("/api/documents", files=files).json()["added"][0]
    press()
    work()
    first = {
        "Past Performance": ("past_performance", "apify"),
        "Bidder Turnover": ("turnover", "apify"),
        "Certificate (Requested, in ATC)": ("membership", "apify"),
    }
    assert asked_for(db) == first
    listed = press.client.get(f"/api/bids/{bids(db)[NUMBER].id}/requirements").json()
    assert (listed[0]["status"], listed[0]["suggestion"]["id"]) == ("confirm", paper["id"])
    assert [r["status"] for r in listed[1:]] == ["missing", "missing"]

    # A person takes one away. The same list again does not bring it back, a longer one only adds.
    monkeypatch.setattr(apify, "SAME_WORD_AFTER", timedelta(0))
    press.client.delete(f"/api/requirements/{listed[2]['id']}")
    press()
    work()
    assert set(asked_for(db)) == {"Past Performance", "Bidder Turnover"}
    fake.rows = {"Sofa": [row(requiredDocumentsText="Bidder Turnover,OEM Annual Turnover")]}
    press()
    work()
    assert set(asked_for(db)) == {"Past Performance", "Bidder Turnover", "OEM Annual Turnover"}


def test_without_a_list_nothing_is_made_up(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows = {"Sofa": [row(requiredDocumentsText=None)]}
    press()
    work()
    assert asked_for(db) == {}


def test_a_bid_missing_from_a_later_fetch_is_left_alone(db, fake, keyword, press, work, make_bid):
    bid = make_bid(bid_number="GEM/2026/B/7777777")
    keyword("Sofa")
    press()
    work()
    db.refresh(bid)
    assert bid.status == "NEW"


def test_emails_are_neither_requested_nor_kept(db, fake, keyword, press, work):
    assert not {"buyerEmail", "hodEmail", "contactEmail", "contactName", "contacts"} & set(FIELDS)
    keyword("Sofa")
    fake.rows = {"Sofa": [row()]}
    press()
    work()
    stored = str(db.scalars(select(BidSourceDetails.data)).all())
    assert "railnet" not in stored and "[email removed]" in stored
    assert clean("write to a.b[at]gov[dot]in now") == "write to [email removed] now"


# --- stopping, and what counts as complete ------------------------------------------------------------


def test_stop_ends_the_paid_run_and_keeps_what_came(db, fake, keyword, press, work):
    keyword("Sofa")
    keyword("Bed")
    fake.looks = 1000
    fake.rows = {"Sofa": [row()]}
    press()
    work(2)
    assert press("/api/gem/fetch/stop").status_code == 202
    work()
    fetch = press.status()["fetch"]
    assert fake.aborted == ["run1"] and len(fake.starts) == 1
    assert (fetch["state"], fetch["keyword"], fetch["message"]) == (
        "stopped",
        "Sofa",
        "Someone pressed Stop.",
    )
    assert len(bids(db)) == 1 and runs(db)[0].status == "partial"
    press()  # and it can be started again at once
    assert press.status()["fetch"]["state"] == "running"


@pytest.mark.parametrize(
    ("status", "output", "rows", "expected", "goes_on"),
    [
        ("SUCCEEDED", {"sources": {}}, 3, "succeeded", True),
        ("SUCCEEDED", {"stopReason": "complete"}, 115, "succeeded", True),  # as it really came on 29 Dec 2026
        ("SUCCEEDED", {"stopReason": "complete"}, 0, "succeeded", True),
        ("SUCCEEDED", {}, 3, "partial", True),
        ("SUCCEEDED", {"sources": {}}, 750, "partial", True),
        ("SUCCEEDED", {"stopReason": "somethingNew"}, 3, "partial", True),
        ("SUCCEEDED", {"stopReason": "fetchError"}, 3, "partial", False),
        ("SUCCEEDED", {"stopReason": "fetchError"}, 0, "failed", False),
        ("SUCCEEDED", {"reasonCode": "sourceBlocked"}, 0, "failed", False),
        ("TIMED-OUT", {}, 3, "partial", False),
        ("FAILED", {}, 0, "failed", False),
        ("ABORTED", {"sources": {}}, 2, "partial", False),
    ],
)
def test_a_run_is_complete_only_with_evidence(status, output, rows, expected, goes_on):
    verdict = judge(RunInfo("r", status, "d", "k", None), output, rows, used_up=False)
    assert (verdict[0], verdict[2]) == (expected, goes_on)
    assert verdict[1] or expected == "succeeded"


@pytest.mark.parametrize("status", ["SUCCEEDED", "ABORTED"])
def test_a_keyword_that_used_up_its_part_does_not_stop_the_others(status):
    verdict = judge(RunInfo("r", status, "d", "k", None), {"stopReason": "any"}, 9, used_up=True)
    assert (verdict[0], verdict[2]) == ("partial", True) and "Fetch again" in verdict[1]
    blocked = judge(RunInfo("r", status, "d", "k", None), {"stopReason": "fetchError"}, 9, used_up=True)
    assert blocked[2] is False


def test_when_gem_refuses_it_stops_at_once_and_tells_the_admins(db, fake, keyword, press, work, admin):
    keyword("Sofa")
    keyword("Bed")
    fake.output = {"reasonCode": "sourceBlocked"}
    press()
    work()
    fetch = press.status()["fetch"]
    assert fetch["state"] == "stopped" and "GeM did not let Apify in" in fetch["message"]
    assert len(fake.starts) == 1
    assert "“Sofa”" in db.scalar(select(Notification.message).where(Notification.user_id == admin.id))
    assert apify.find_source(db, admin.company_id).last_success_at is None


def test_an_incomplete_keyword_is_said_and_can_be_fetched_again_at_once(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows, fake.output = {"Sofa": [row()]}, {"stopReason": "timeLimit"}
    press()
    work()
    fetch = press.status()["fetch"]
    assert fetch["state"] == "finished" and "timeLimit" in fetch["notes"][0]
    assert press().status_code == 202


# --- never paying twice -------------------------------------------------------------------------------


@pytest.fixture
def clock(monkeypatch):
    """Time that moves on by itself, `step` with every look at it."""

    class Clock:
        now, step = utcnow(), timedelta(seconds=2)

        def __call__(self):
            self.now += self.step
            return self.now

    clock = Clock()
    monkeypatch.setattr(apify, "utcnow", clock)
    return clock


def test_after_a_lost_connection_it_goes_on_with_the_same_run(db, fake, keyword, press, work, clock, caplog):
    keyword("Sofa")
    fake.rows, fake.look_errors = {"Sofa": [row()]}, 8
    press()
    with caplog.at_level(logging.DEBUG):
        while fake.look_errors > 2:
            work(1)
        waiting = press.status()["fetch"]
        assert waiting["state"] == "running" and "keeps trying" in waiting["message"]
        work()
    assert len(fake.starts) == 1 and len(bids(db)) == 1  # what was paid for is not lost
    fetch = press.status()["fetch"]
    assert (fetch["state"], fetch["message"]) == ("finished", "") and TOKEN not in caplog.text


def test_it_gives_up_when_apify_does_not_answer_for_days(db, fake, keyword, press, work, clock):
    keyword("Sofa")
    fake.look_errors, clock.step = 10_000, timedelta(minutes=10)
    press()
    work()
    assert "does not answer" in press.status()["fetch"]["message"] and len(fake.starts) == 1


def test_stop_also_works_while_apify_does_not_answer(db, fake, keyword, press, work, clock):
    keyword("Sofa")
    fake.look_errors = 10_000
    press()
    work(5)
    press("/api/gem/fetch/stop")
    work()
    assert press.status()["fetch"]["state"] == "stopped"


def refused(code):
    class Refused(ApifyApiError):
        def __new__(cls):
            return Exception.__new__(cls)

        def __init__(self):
            self.status_code = code

    return Refused()


@pytest.mark.parametrize(
    ("error", "text", "cost"),
    [
        (refused(401), "APIFY_TOKEN", "0"),
        (refused(402), "no credit left", "0"),
        (ConnectError(TOKEN), "could not be reached", "0"),
        (refused(503), "unclear", "1.00"),
        (TimeoutError(TOKEN), "unclear", "1.00"),
    ],
)
def test_a_start_that_fails_is_never_repeated(db, fake, keyword, press, work, error, text, cost):
    keyword("Sofa")
    fake.start_error = error
    press()
    work()
    fetch = press.status()["fetch"]
    assert fetch["state"] == "stopped" and text in fetch["message"] and TOKEN not in str(fetch)
    assert len(fake.starts) == 1
    assert apify.spent(db, runs(db)[0].company_id)[0] == Decimal(cost)


def test_a_crash_while_starting_is_not_paid_twice(db, fake, keyword, press, work):
    keyword("Sofa")
    press()
    work(1)
    db.execute(update(SyncRun).values(external_run_id=None))
    db.commit()
    work()
    assert "unclear" in press.status()["fetch"]["message"] and len(fake.starts) == 1


# --- spending -----------------------------------------------------------------------------------------


def many(start, count):
    return [row(f"GEM/2026/B/{start + i}") for i in range(count)]


def test_the_limit_is_shared_between_the_keywords(db, fake, keyword, press, work, limits):
    for text in ("Sofa", "Bed", "Desk"):
        keyword(text)
    limits(daily="0.12")
    fake.rows = {"Sofa": many(8000000, 8), "Bed": many(8100000, 1)}
    press()
    work()
    # A start costs 0.005, and a bid with its document 0.004. What Bed does not need goes to Desk.
    assert [charge for _, charge in fake.starts] == [Decimal("0.04"), Decimal("0.04"), Decimal("0.07")]
    fetch = press.status()["fetch"]
    assert fetch["state"] == "finished" and fetch["counts"]["created"] == 9
    assert len(fetch["notes"]) == 1 and "“Sofa”: its part of the spending limit" in fetch["notes"][0]
    press()  # only the one that is not complete goes on
    work()
    assert [i["keyword"] for i, _ in fake.starts][3:] == ["Sofa"]


def test_nothing_starts_when_a_limit_is_reached(db, fake, keyword, press, work, limits):
    keyword("Sofa")
    keyword("Bed")
    limits(daily="0.05")
    fake.rows = {"Sofa": many(8000000, 8)}  # more than its part, as if Apify had counted late
    press()
    work()
    fetch = press.status()["fetch"]
    assert len(fake.starts) == 1
    assert (fetch["state"], fetch["keyword"]) == ("stopped", "Bed")
    assert "limit for today" in fetch["message"]
    assert "limit for today" in press().json()["detail"]
    limits(daily="5.00", monthly="0.05")
    assert "limit for this month" in press().json()["detail"]
    assert Decimal(press.status()["left_today"]) == Decimal("0.013")


def test_the_real_cost_is_taken_over_once_apify_has_counted_everything(db, fake, keyword, press, work):
    keyword("Sofa")
    fake.rows = {"Sofa": [row()]}
    press()
    work()
    run = runs(db)[0]
    assert run.cost_usd == Decimal("0.009")  # our own count, until Apify's is final
    fake.cost = Decimal("0.005")
    apify.settle_costs(db)
    db.expire_all()
    assert run.cost_usd == Decimal("0.009")
    fake.cost, fake.cost_final = Decimal("0.012"), True
    apify.settle_costs(db)
    db.expire_all()
    assert run.cost_usd == Decimal("0.012")
    assert apify.read_config(apify.find_source(db, run.company_id)).unsettled == []


def test_every_morning_only_after_an_admin_asked_for_it(
    db, fake, keyword, press, work, login, admin, executive, monkeypatch, limits
):
    keyword("Sofa")
    clock = {"now": datetime(2027, 1, 4, 6, tzinfo=UTC)}  # 11:30 in India
    monkeypatch.setattr(apify, "utcnow", lambda: clock["now"])
    assert apify.start_daily(db) == 0 and press.status()["daily"] is False
    assert press.client.put("/api/gem/daily", json={"on": True}).status_code == 403
    boss = login(admin)
    assert boss.put("/api/gem/daily", json={"on": True}).json()["daily"] is True
    assert apify.start_daily(db) == 0  # the switch itself spends nothing: it begins tomorrow

    clock["now"] = datetime(2027, 1, 5, 2, tzinfo=UTC)  # 07:30 in India
    assert apify.start_daily(db) == 0
    clock["now"] = datetime(2027, 1, 5, 3, tzinfo=UTC)  # 08:30
    assert [apify.start_daily(db), apify.start_daily(db)] == [1, 0]
    work()
    assert len(fake.starts) == 1

    limits(daily="0.00")
    clock["now"] += timedelta(days=1)
    assert apify.start_daily(db) == 0
    assert "limit for today" in press.status()["daily_problem"]
    assert apify.start_daily(db) == 0 and len(fake.starts) == 1
    limits(enabled=False)
    clock["now"] += timedelta(days=1)
    assert apify.start_daily(db) == 0
    limits()
    boss.put("/api/gem/daily", json={"on": False})
    assert apify.start_daily(db) == 0


def test_days_and_months_follow_indian_time(db, fake, keyword, press, work, monkeypatch):
    keyword("Sofa")
    press()
    work()
    # 20:00 UTC on 31 December is already 1 January in India.
    db.execute(update(SyncRun).values(started_at=datetime(2026, 12, 31, 20, 0, tzinfo=UTC), cost_usd=1))
    company_id = runs(db)[0].company_id
    monkeypatch.setattr(apify, "utcnow", lambda: datetime(2027, 1, 1, 6, tzinfo=UTC))
    assert apify.spent(db, company_id) == (1, 1)
    monkeypatch.setattr(apify, "utcnow", lambda: datetime(2027, 1, 1, 19, tzinfo=UTC))
    assert apify.spent(db, company_id) == (0, 1)


# --- who may do what ----------------------------------------------------------------------------------


def test_only_people_who_work_on_bids_can_fetch(fake, keyword, login, admin, executive):
    keyword("Sofa")
    client = login(admin)
    assert client.post("/api/gem/fetch").status_code == 403
    assert client.post("/api/gem/fetch/stop").status_code == 403
    assert client.get("/api/gem/fetch").status_code == 200
    assert login(executive).get("/api/gem/settings").status_code == 403


def test_without_a_token_or_a_keyword_it_says_what_is_missing(fake, keyword, press, limits, monkeypatch):
    assert "No keyword is active" in press().json()["detail"]
    keyword("Sofa")
    limits(enabled=False)
    assert "turned this off" in press().json()["detail"]
    limits()
    monkeypatch.setattr(get_settings(), "apify_token", SecretStr(""))
    assert "APIFY_TOKEN" in press().json()["detail"]
    status = press.status()
    assert status["ready"] is False and "APIFY_TOKEN" in status["problem"]


def test_the_token_never_leaves_the_server(db, fake, keyword, press, work, limits, caplog):
    keyword("Sofa")
    fake.start_error = RuntimeError(TOKEN)
    with caplog.at_level(logging.DEBUG):
        press()
        work()
        text = limits.read().text + str(press.status())
    assert '"connected":true' in text and TOKEN not in text + caplog.text + repr(get_settings())
    assert '"cost_usd":null' in text  # an unknown cost is not shown as nothing


def test_nothing_but_the_apify_client_can_reach_the_internet_for_bids():
    files = list(Path(app.__file__).parent.rglob("*.py"))
    assert len(files) > 40
    # tender_iq.py and apify_gem.py only compare links with GeM's address.
    names_gem = {f.name for f in files if "gem.gov.in" in f.read_text()}
    assert names_gem <= {"tender_iq.py", "apify_gem.py"}
    can_send = re.compile(
        r"^\s*(?:import|from)\s+(?:httpx|httpx2|requests|aiohttp|urllib3|urllib\.request|http\.client"
        r"|websockets|playwright|selenium|pyppeteer)\b|socket\.(?:socket|create_connection)",
        re.MULTILINE,
    )
    # One file may: it gets the company's own price sheets, and test_price_sheets.py shows from where.
    assert [f.name for f in files if can_send.search(f.read_text())] == ["google_sheets.py"]
    sheets = next(f for f in files if f.name == "google_sheets.py").read_text()
    assert re.findall(r"httpx2\.(\w+)\(|client\.(\w+)\((.*)\)", sheets) == [
        ("Client", "", ""),
        ("", "stream", '"GET", url'),
    ]
    # One other program may be started: Tesseract on this computer, always with the same words after its name.
    starts = re.compile(
        r"\b(?:subprocess|pty)\b|\bos\.(?:system|popen|exec|spawn|posix_spawn)|create_subprocess"
    )
    assert [f.name for f in files if starts.search(f.read_text())] == ["ocr.py"]
    ocr = next(f for f in files if f.name == "ocr.py").read_text()
    assert re.findall(r"subprocess\.(?!TimeoutExpired|CalledProcessError)(\w+)\(\s*(?:#.*\s*)?(.*)", ocr) == [
        ("run", '[PROGRAM, "stdin", "stdout", "-l", LANGUAGES, "--psm", "1", "tsv"],')
    ]
    assert 'PROGRAM = "tesseract"' in ocr
    asks_apify = re.compile(r"^\s*(?:import|from)\s+apify_client(?!\.errors)", re.MULTILINE)
    assert [f.name for f in files if asks_apify.search(f.read_text())] == ["apify_gem.py"]


# --- what a row means ---------------------------------------------------------------------------------


def test_conversion_does_not_guess():
    bare = {"emdRequired": None, "emdAmount": None}
    assert convert(row(emdRequired=False, emdAmount=None))["emd_amount"] == 0  # stated outright
    assert convert(row(**bare))["emd_amount"] is None
    assert convert(row(quantity=0))["quantity"] is None
    assert convert(row(estimatedBidValue="n/a"))["estimated_value"] is None
    assert convert(row(isBoq=False))["bid_type"] is None
    assert len(convert(row(items="x" * 5000))["title"]) == 2000


@pytest.mark.parametrize(
    "bad", ["javascript:alert(1)", "https://gem.gov.in.evil.com/x", "https://gem.gov.in@evil.com", None, "x"]
)
def test_only_real_gem_links_are_kept(bad):
    assert web_link(bad, gem_only=True) is None
    assert web_link("https://bidplus.gem.gov.in/showbidDocument/1", gem_only=True)


def test_first_limits():
    assert (Config().daily_limit_usd, Config().monthly_limit_usd) == (Decimal("1.00"), Decimal("5.00"))
