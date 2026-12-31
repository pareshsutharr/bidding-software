"""The tender tracker. Apify is replaced by a stand-in here, so no test costs anything."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apify_client.errors import ApifyApiError
from impit import ConnectError
from pydantic import SecretStr
from sqlalchemy import select, update

from app import tracker
from app.config import get_settings
from app.db import utcnow
from app.models import Company, Notification, TenderStage, TrackerCheck, TrackerRun, TrackerSettings
from app.sources.apify_gem import RunInfo
from app.sources.gem_stage import Stage, UnknownStage, read_answer

URL = "/api/tender-tracker"
A, B = "GEM/2026/B/8000001", "GEM/2026/B/8000002"


def row(number, stage="Not evaluated", status="closed", parent=None):
    return {"bidNumber": number, "parentBidNumber": parent, "status": status, "evaluationStage": stage}


class FakeApify:
    def __init__(self):
        self.answers, self.asked, self.runs = {}, [], {}
        self.start_errors, self.look_errors, self.end, self.output = [], 0, "SUCCEEDED", {}
        self.unfinished = 0

    def start(self, run_input, max_charge, timeout):
        self.asked.append(run_input["bidNumber"])
        if self.start_errors:
            raise self.start_errors.pop(0)
        run_id = f"run{len(self.asked)}"
        self.runs[run_id] = run_input["bidNumber"]
        return self._info(run_id, "RUNNING")

    def _info(self, run_id, status):
        return RunInfo(run_id, status, run_id, run_id, Decimal("0.005"), False)

    def look(self, run_id):
        if self.look_errors:
            self.look_errors -= 1
            raise ConnectionError("lost")
        if self.unfinished:
            self.unfinished -= 1
            return self._info(run_id, "RUNNING")
        return self._info(run_id, self.end)

    def summary(self, run):
        return self.output

    def rows(self, run):
        return self.answers.get(self.runs[run.id], [])


def api_error(code):
    error = Exception.__new__(ApifyApiError)
    Exception.__init__(error, "refused")
    error.status_code = code
    return error


@pytest.fixture
def fake(monkeypatch):
    fake = FakeApify()
    monkeypatch.setattr(tracker, "make_gateway", lambda: fake)
    monkeypatch.setattr(get_settings(), "apify_token", SecretStr("token"))
    return fake


@pytest.fixture
def submitted(make_bid):
    """A bid that was submitted, and closed yesterday."""

    def make(number=A, status="SUBMITTED", closed=timedelta(days=1), **fields):
        now = utcnow()
        fields = {"closes_at": now - closed, "submission_recorded_at": now - timedelta(days=2)} | fields
        return make_bid(status, bid_number=number, **fields)

    return make


@pytest.fixture
def work(db):
    """The worker, until nothing is left. Waiting times are skipped."""

    def run(steps=200):
        for _ in range(steps):
            db.execute(update(TrackerCheck).values(next_at=TrackerCheck.next_at - timedelta(hours=1)))
            db.commit()
            if not tracker.advance(db):
                break
        else:
            assert steps < 200, "the update never ends"
        db.expire_all()

    return run


@pytest.fixture
def client(login, executive):
    return login(executive)


def later(db):
    """As if the last check was a day ago."""
    db.execute(update(TenderStage).values(checked_at=utcnow() - timedelta(days=1)))
    db.commit()


def at(monkeypatch, hour, day=15):
    """Some day of next month in India, when nothing was spent yet."""
    first = (utcnow().replace(day=1) + timedelta(days=32)).replace(day=day)
    now = first.replace(hour=hour, minute=0, tzinfo=tracker.IST).astimezone(UTC)
    monkeypatch.setattr(tracker, "utcnow", lambda: now)


# --- GeM's words --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "stage", "auction"),
    [
        (row(A, status="open"), Stage.OPEN, None),
        (row(A), Stage.AWAITING, None),
        (row(A, "Technical evaluation"), Stage.TECHNICAL, None),
        (row(A, "Financial evaluation"), Stage.FINANCIAL, None),
        (row(A, "Awarded"), Stage.AWARDED, None),
        (row(A, status="cancelled"), Stage.CANCELLED, None),
        (row("GEM/2026/R/700001", "Awarded", parent=A), Stage.AWARDED, "GEM/2026/R/700001"),
        (row("GEM/2026/R/700001", status="open", parent=A), Stage.FINANCIAL, "GEM/2026/R/700001"),
    ],
)
def test_gems_words_become_a_stage(answer, stage, auction):
    found = read_answer(A, [answer])
    assert (found.stage, found.auction_number) == (stage, auction)


def test_nothing_is_guessed():
    assert read_answer(A, []) is None
    assert read_answer(A, [row(B, "Awarded")]) is None  # the answer is about another bid
    for unknown in (row(A, "Something new"), row(A, None), row(A, status="paused")):
        with pytest.raises(UnknownStage):
            read_answer(A, [unknown])


# --- the categories -----------------------------------------------------------------------------------


def test_every_bid_is_in_one_category(db, fake, client, make_bid, submitted, company):
    for status in ("SHORTLISTED", "GO_PENDING", "PREPARING", "RATE_PENDING", "READY_TO_SUBMIT"):
        make_bid(status)
    for status in ("NEW", "MISSED", "REJECTED", "FILTERED_OUT", "CANCELLED"):
        make_bid(status)  # never submitted, so not in the tracker
    open_bid = submitted("GEM/2026/B/9000001", closes_at=utcnow() + timedelta(days=2))
    waiting = submitted("GEM/2026/B/9000002")
    won = submitted("GEM/2026/B/9000003", status="WON")
    submitted("GEM/2026/B/9000004", status="CANCELLED")
    now = utcnow()
    for number, stage in enumerate(("technical", "financial", "awarded", "cancelled", "open"), 5):
        bid = submitted(f"GEM/2026/B/900000{number}")
        db.add(
            TenderStage(
                bid_id=bid.id,
                company_id=company.id,
                stage=stage,
                gem_text="x",
                changed_at=now,
                checked_at=now,
            )
        )
    db.commit()
    data = client.get(URL).json()
    assert data["counts"] == {
        "preparing": 5, "submitted": 2, "awaiting": 2, "technical": 1, "financial": 1, "awarded": 1,
        "cancelled": 2,
    }  # fmt: skip
    assert data["participated"] == 7  # submitted to awarded, without the cancelled ones
    assert client.get(f"{URL}/bids").json()["total"] == 14
    assert client.get(f"{URL}/bids?participated=true").json()["total"] == 7

    def shown(name):
        return {b["id"] for b in client.get(f"{URL}/bids?category={name}").json()["items"]}

    assert open_bid.id in shown("submitted") and shown("awaiting") == {waiting.id, won.id}
    for name, n in data["counts"].items():
        assert len(shown(name)) == n


def test_companies_do_not_see_each_other(db, fake, client, submitted, work):
    other = Company(name="Other")
    db.add(other)
    db.commit()
    bid = submitted(company_id=other.id)
    assert client.get(URL).json()["participated"] == 0
    assert client.get(f"{URL}/bids").json()["total"] == 0
    assert client.get(f"{URL}/bids/{bid.id}/history").status_code == 404
    assert client.post(f"{URL}/update").status_code == 409


# --- the button ---------------------------------------------------------------------------------------


def test_one_press_updates_every_bid_that_can_have_moved(db, fake, client, submitted, make_bid, work):
    first, second = submitted(A), submitted(B)
    submitted("GEM/2026/B/8000003", closes_at=utcnow() + timedelta(days=1))  # still open
    submitted("GEM/2026/B/8000004", is_mock=True)
    make_bid("PREPARING")
    fake.answers = {A: [row(A, "Technical evaluation")], B: [row(B, "Awarded")]}
    answer = client.post(f"{URL}/update")
    assert answer.status_code == 202
    assert (answer.json()["running"]["total"], answer.json()["to_check"]) == (2, 2)
    assert fake.asked == []  # the button only makes the list
    assert client.post(f"{URL}/update").json()["running"]["id"] == answer.json()["running"]["id"]
    work()
    assert sorted(fake.asked) == [A, B]
    data = client.get(URL).json()
    assert data["running"] is None and data["last"]["status"] == "succeeded"
    assert (data["last"]["checked"], data["last"]["changed"], data["last"]["failed"]) == (2, 2, 0)
    assert Decimal(data["last"]["cost_usd"]) == Decimal("0.012")
    assert data["counts"]["technical"] == data["counts"]["awarded"] == 1
    assert data["to_check"] == 1  # the awarded one is finished
    db.refresh(first), db.refresh(second)
    assert first.status == second.status == "SUBMITTED"  # who won is for a person to say


def test_the_same_stage_again_changes_only_the_time(db, fake, client, submitted, work):
    bid = submitted()
    fake.answers = {A: [row(A, "Technical evaluation")]}
    client.post(f"{URL}/update")
    work()
    since = db.get(TenderStage, bid.id).changed_at
    again = client.post(f"{URL}/update")
    assert again.status_code == 409 and "15 minutes" in again.json()["detail"]
    later(db)
    assert client.post(f"{URL}/update").status_code == 202
    work()
    stage = db.get(TenderStage, bid.id)
    assert stage.changed_at == since and utcnow() - stage.checked_at < timedelta(minutes=1)
    last = client.get(URL).json()["last"]
    assert (last["changed"], last["unchanged"]) == (0, 1)
    fake.answers = {A: [row("GEM/2026/R/700001", "Financial evaluation", parent=A)]}
    later(db)
    client.post(f"{URL}/update")
    work()
    history = client.get(f"{URL}/bids/{bid.id}/history").json()
    assert [(h["old"], h["new"]) for h in history] == [("technical", "financial"), (None, "technical")]
    assert client.get(f"{URL}/bids").json()["items"][0]["auction_number"] == "GEM/2026/R/700001"


def test_who_may_do_what(fake, login, make_user, submitted):
    submitted()
    admin, executive = login(make_user("admin")), login(make_user("executive"))
    body = {"daily": False, "daily_limit_usd": "2", "monthly_limit_usd": "9"}
    assert admin.post(f"{URL}/update").status_code == 403
    assert executive.put(f"{URL}/settings", json=body).status_code == 403
    assert login().get(URL).status_code == 401
    saved = admin.put(f"{URL}/settings", json=body).json()["settings"]
    assert (saved["daily"], Decimal(saved["monthly_limit_usd"])) == (False, 9)


# --- when something goes wrong ------------------------------------------------------------------------


def test_no_connection_is_tried_again_and_costs_nothing(db, fake, client, submitted, work):
    submitted()
    fake.answers = {A: [row(A)]}
    fake.start_errors = [ConnectError("no"), api_error(429)]
    client.post(f"{URL}/update")
    work()
    last = client.get(URL).json()["last"]
    assert (last["status"], len(fake.asked), Decimal(last["cost_usd"])) == ("succeeded", 3, Decimal("0.006"))


def test_it_gives_up_after_three_attempts_and_goes_on_with_the_others(
    db, fake, client, submitted, admin, work
):
    bid = submitted(A)
    submitted(B, closed=timedelta(hours=1))
    fake.answers = {B: [row(B)]}
    fake.start_errors = [ConnectError("no")]
    fake.output = {}
    client.post(f"{URL}/update")
    work()
    last = client.get(URL).json()["last"]
    assert (last["status"], last["checked"], last["failed"]) == ("partial", 1, 1)
    assert last["problems"] == [
        {"bid_id": bid.id, "bid_number": A, "error": "GeM's search did not find this bid number."}
    ]
    alert = db.scalars(select(Notification).where(Notification.user_id == admin.id)).one()
    assert "1 bid could not be checked" in alert.message
    shown = {b["bid_number"]: b for b in client.get(f"{URL}/bids").json()["items"]}
    assert shown[A]["error"] and shown[A]["checked_at"] is None and shown[B]["error"] is None


def test_an_unclear_start_counts_at_its_maximum(db, fake, client, submitted, work):
    submitted()
    fake.start_errors = [RuntimeError("?")] * 3
    client.post(f"{URL}/update")
    work()
    last = client.get(URL).json()["last"]
    assert (last["status"], len(fake.asked), Decimal(last["cost_usd"])) == ("failed", 3, Decimal("0.06"))


def test_a_crash_in_the_middle_is_picked_up(db, fake, client, submitted, work):
    submitted()
    fake.answers = {A: [row(A)]}
    client.post(f"{URL}/update")
    db.execute(update(TrackerCheck).values(status="starting", attempts=1, reserved_usd=Decimal("0.02")))
    db.commit()
    work()
    last = client.get(URL).json()["last"]
    assert (last["status"], Decimal(last["cost_usd"])) == ("succeeded", Decimal("0.026"))


def test_a_lost_answer_is_looked_up_again_not_asked_again(db, fake, client, submitted, work):
    submitted()
    fake.answers, fake.look_errors, fake.unfinished = {A: [row(A)]}, 4, 3
    client.post(f"{URL}/update")
    work()
    assert client.get(URL).json()["last"]["status"] == "succeeded" and fake.asked == [A]


@pytest.mark.parametrize("how", ["blocked", "refused"])
def test_a_problem_for_every_bid_stops_the_update(db, fake, client, submitted, work, how):
    for n in range(6):
        submitted(f"GEM/2026/B/810000{n}")
    if how == "blocked":
        fake.output = {"reasonCode": "sourceBlocked"}
    else:
        fake.start_errors = [api_error(402)]
    client.post(f"{URL}/update")
    work()
    last = client.get(URL).json()["last"]
    assert (last["status"], last["skipped"], last["checked"]) == ("failed", 6, 0)
    assert last["message"] and len(fake.asked) <= tracker.AT_ONCE


def test_an_unknown_stage_keeps_the_old_one(db, fake, client, submitted, work):
    bid = submitted()
    fake.answers = {A: [row(A, "Technical evaluation")]}
    client.post(f"{URL}/update")
    work()
    later(db)
    fake.answers = {A: [row(A, "Something new")]}
    client.post(f"{URL}/update")
    work()
    assert db.get(TenderStage, bid.id).stage == "technical"
    assert "Something new" in client.get(f"{URL}/bids").json()["items"][0]["error"]


def test_the_spending_limit_holds(db, fake, client, submitted, company, work):
    for n in range(5):
        submitted(f"GEM/2026/B/810000{n}")
    db.add(TrackerSettings(company_id=company.id, daily_limit_usd=Decimal("0.03")))
    db.commit()
    client.post(f"{URL}/update")
    work()
    last = client.get(URL).json()["last"]
    assert "spending limit" in last["message"] and last["status"] == "failed"
    assert Decimal(last["cost_usd"]) <= Decimal("0.03")
    assert "spending limit" in client.post(f"{URL}/update").json()["detail"]


def test_only_a_few_questions_are_open_at_once(db, fake, client, submitted, work):
    for n in range(8):
        submitted(f"GEM/2026/B/810000{n}")
    fake.unfinished = 1000
    client.post(f"{URL}/update")
    work(steps=30)
    assert len(fake.asked) == tracker.AT_ONCE


def test_a_row_belongs_to_one_worker_at_a_time(db, fake, client, submitted):
    submitted()
    client.post(f"{URL}/update")
    assert tracker._claim(db) is not None
    assert tracker._claim(db) is None  # until the lease is over


def test_without_a_token_the_button_says_so(fake, client, submitted, monkeypatch):
    submitted()
    monkeypatch.setattr(get_settings(), "apify_token", SecretStr(""))
    answer = client.post(f"{URL}/update")
    assert answer.status_code == 409 and "APIFY_TOKEN" in answer.json()["detail"]


# --- every day ----------------------------------------------------------------------------------------


def test_once_every_day_by_itself(db, fake, submitted, monkeypatch, work):
    submitted()
    fake.answers = {A: [row(A)]}
    at(monkeypatch, 8)
    assert tracker.start_daily(db) == 0  # too early
    at(monkeypatch, 9)
    assert tracker.start_daily(db) == 1
    run = db.scalars(select(TrackerRun)).one()
    assert run.daily and run.started_by is None and run.status == "running"
    db.execute(update(TrackerRun).values(status="succeeded"))
    db.commit()
    at(monkeypatch, 20)
    assert tracker.start_daily(db) == 0  # done for today
    at(monkeypatch, 14, day=16)
    assert tracker.start_daily(db) == 1  # the computer was off in the morning


def test_a_day_with_nothing_to_check_is_logged_without_alert(db, fake, admin, client, monkeypatch):
    at(monkeypatch, 9)
    assert tracker.start_daily(db) == 1
    log = client.get(f"{URL}/runs").json()
    assert (log["total"], log["items"][0]["status"], log["items"][0]["total"]) == (1, "succeeded", 0)
    assert fake.asked == [] and db.scalars(select(Notification)).all() == []


def test_a_daily_update_that_cannot_start_is_reported_once(db, fake, admin, submitted, monkeypatch):
    submitted()
    monkeypatch.setattr(get_settings(), "apify_token", SecretStr(""))
    at(monkeypatch, 9)
    assert tracker.start_daily(db) == 1 and tracker.start_daily(db) == 0
    run = db.scalars(select(TrackerRun)).one()
    assert run.status == "failed" and "APIFY_TOKEN" in run.message
    assert len(db.scalars(select(Notification).where(Notification.user_id == admin.id)).all()) == 1


def test_turning_it_off_and_on(db, fake, login, admin, submitted, monkeypatch):
    submitted()
    client = login(admin)
    limits = {"daily_limit_usd": "1", "monthly_limit_usd": "5"}
    at(monkeypatch, 7)
    client.put(f"{URL}/settings", json={"daily": False, **limits})
    at(monkeypatch, 10)
    assert tracker.start_daily(db) == 0
    client.put(f"{URL}/settings", json={"daily": True, **limits})
    assert tracker.start_daily(db) == 0  # the switch itself never spends money
    at(monkeypatch, 10, day=16)
    assert tracker.start_daily(db) == 1


def test_the_page_says_when_the_worker_is_not_there(db, fake, client, submitted):
    submitted()
    client.post(f"{URL}/update")
    assert client.get(URL).json()["stalled"] is False
    db.execute(update(TrackerRun).values(progress_at=datetime.now(UTC) - timedelta(minutes=11)))
    db.commit()
    assert client.get(URL).json()["stalled"] is True
