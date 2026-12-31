"""AI mode: AI reads by itself, and a document that has to wait says why and goes on without anyone."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app import ai_reader
from app.db import utcnow
from app.llm import AiBusy, AiError, Answer
from app.mock_llm import MockProvider
from app.models import AuditEvent, Bid, Company, DocumentRead, StoredFile, UploadItem, User, WorkerBeat
from tests.conftest import make_pdf
from tests.gem_layout import whole_bid

PAGE = "Bid Number: {number}\nItems: Sofa\nEMD amount: 18,960\nDocuments: ISO certificate\nATC: Two years."
LIMITS = {"per_day": 50, "usd_per_month": "20.00"}


@pytest.fixture
def boss(login, make_user):
    return login(make_user("manager", "admin"))


@pytest.fixture
def add(boss, db):
    """Add a PDF to a bid. Returns the id of the file."""

    def go(bid, text=PAGE):
        data = text if isinstance(text, bytes) else make_pdf(text.format(number=bid.bid_number))
        added = boss.post(f"/api/bids/{bid.id}/documents", files=[("files", ("bid.pdf", data))])
        assert added.status_code == 201, added.text
        db.expire_all()
        return added.json()["file_id"]

    return go


@pytest.fixture
def ai(monkeypatch):
    """The invented reader, which can be made to fail. `ai.asked` counts what would have been paid for."""

    class Ai(MockProvider):
        problem: Exception | None = None
        cost: Decimal | None = None
        asked = 0

        def read_pdf(self, *args):
            self.asked += 1
            if self.problem:
                raise self.problem
            found = super().read_pdf(*args)
            return Answer(found.data, "mock", 0, 0, self.cost)

    made = Ai()
    monkeypatch.setattr(ai_reader, "get_llm", lambda: made)
    return made


def switch(boss, on=True, **limits):
    out = boss.put("/api/reader", json={"on": on, **LIMITS, **limits})
    assert out.status_code == 200, out.text
    return out.json()


def reads(boss, bid):
    return boss.get(f"/api/bids/{bid.id}/reads").json()


def rows(db):
    db.expire_all()
    return db.scalars(select(DocumentRead).order_by(DocumentRead.id)).all()


# --- the switch --------------------------------------------------------------------------------------


def test_it_is_off_until_an_admin_turns_it_on(boss, login, executive, add, make_bid, run_jobs, db, ai):
    bid = make_bid("PREPARING")
    add(bid)
    run_jobs()
    seen = boss.get("/api/reader").json()
    assert (seen["on"], seen["would_read"], seen["documents"], rows(db)) == (False, 1, [], [])
    worker = login(executive)
    assert worker.get("/api/reader").status_code == 403
    assert worker.put("/api/reader", json={"on": True, **LIMITS}).status_code == 403
    assert worker.post("/api/reader/try").status_code == 403

    seen = switch(boss)
    assert (seen["on"], seen["would_read"]) == (True, 0)
    assert [(d["bid_number"], d["status"]) for d in seen["documents"]] == [(bid.bid_number, "queued")]
    event = db.scalar(select(AuditEvent).where(AuditEvent.action == "ai_mode.changed"))
    assert event.details == {"ai_mode": True}
    run_jobs()
    assert [r.status for r in rows(db)] == ["succeeded"] and ai.asked == 1


@pytest.mark.parametrize(
    "bad", [{"per_day": 0}, {"per_day": 5000}, {"usd_per_month": "-1"}, {"usd_per_month": "2000"}]
)
def test_limits_have_limits(boss, bad):
    assert boss.put("/api/reader", json={"on": True, **LIMITS, **bad}).status_code == 422


def test_it_cannot_be_turned_on_without_a_key(boss, monkeypatch, db, company):
    monkeypatch.setattr(ai_reader, "get_llm", lambda: None)
    refused = boss.put("/api/reader", json={"on": True, **LIMITS})
    assert refused.status_code == 409 and "ANTHROPIC_API_KEY" in refused.json()["detail"]
    db.expire_all()
    assert db.get_one(Company, company.id).ai_mode is False


def test_the_key_is_only_needed_where_the_worker_runs(boss, monkeypatch, db):
    monkeypatch.setattr(ai_reader, "get_llm", lambda: None)  # as on the public site
    db.add(WorkerBeat(id=1, seen_at=utcnow(), reader="claude-opus-5-6"))
    db.commit()
    seen = switch(boss)
    assert (seen["on"], seen["ready"], seen["model"], seen["wait"]) == (True, True, "claude-opus-5-6", None)


# --- what it reads -----------------------------------------------------------------------------------


def test_accepting_a_bid_is_enough(boss, add, make_bid, run_jobs, db, ai):
    switch(boss)
    bid = make_bid("NEW", bid_number="GEM/2025/B/6543210")
    add(bid, whole_bid(bid.bid_number))
    run_jobs()
    assert rows(db) == []  # the app read GeM's own layout itself, at no cost

    assert boss.post(f"/api/bids/{bid.id}/accept", json={}).status_code == 200
    assert [i["status"] for i in reads(boss, bid)["items"]] == ["queued"]  # to be seen at once
    run_jobs()
    [read] = rows(db)
    assert (read.status, read.created_by, read.next_at) == ("succeeded", None, None)
    event = db.scalar(select(AuditEvent).where(AuditEvent.action == "bid.document_read"))
    assert event.actor_id is None
    db.expire_all()
    assert db.get_one(Bid, bid.id).status == "PREPARING"  # reading never moves a bid
    ai_reader.plan(db)
    assert len(rows(db)) == 1  # once is enough


def test_what_the_app_cannot_read_itself_is_read_at_once(boss, add, make_bid, run_jobs, db, ai):
    switch(boss)
    bid = make_bid("NEW")
    add(bid)  # not GeM's layout, for example the buyer's own file
    assert reads(boss, bid)["items"][0]["status"] == "queued"
    run_jobs()
    names = [r["name"] for r in boss.get(f"/api/bids/{bid.id}/requirements").json()]
    assert "ISO certificate" in names and rows(db)[0].status == "succeeded"


@pytest.mark.parametrize("fields", [
    {"status": "REJECTED"}, {"status": "SUBMITTED"}, {"closes_at": utcnow() - timedelta(hours=1)},
    {"documents_ready_at": utcnow()},  # the papers are settled, and AI must not open them again
])  # fmt: skip
def test_nothing_is_paid_for_a_bid_that_does_not_need_it(boss, add, make_bid, run_jobs, db, ai, fields):
    bid = make_bid("PREPARING")
    add(bid)
    switch(boss)
    assert [r.status for r in rows(db)] == ["queued"]
    db.execute(update(Bid).where(Bid.id == bid.id).values(**fields))
    ai_reader.plan(db)
    db.commit()
    run_jobs()
    assert rows(db) == [] and ai.asked == 0


def test_a_removed_file_is_not_read(boss, add, make_bid, db):
    file_id = add(make_bid("PREPARING"))
    db.execute(update(StoredFile).where(StoredFile.id == file_id).values(removed_at=utcnow()))
    db.commit()
    assert switch(boss)["documents"] == []


def test_turning_it_off_keeps_what_a_person_asked_for(boss, add, make_bid, run_jobs, db, ai):
    switch(boss)
    mine, other = make_bid("PREPARING"), make_bid("NEW")
    add(mine)
    switch(boss, on=False)
    assert rows(db) == []
    file_id = add(other)
    assert boss.post(f"/api/bids/{other.id}/documents/{file_id}/read").status_code == 202
    ai_reader.plan(db)
    db.commit()
    run_jobs()
    assert [(r.bid_id, r.status) for r in rows(db)] == [(other.id, "succeeded")]


def test_another_company_is_left_alone(boss, add, make_bid, make_user, login, db, run_jobs, ai):
    switch(boss)
    other = Company(name="Other")
    db.add(other)
    db.commit()
    bid = make_bid("PREPARING", company_id=other.id)
    client = login(make_user("manager", "admin", email="other@example.com", company_id=other.id))
    data = make_pdf(PAGE.format(number=bid.bid_number))
    assert client.post(f"/api/bids/{bid.id}/documents", files=[("files", ("a.pdf", data))]).status_code == 201
    run_jobs()
    assert rows(db) == [] and client.get("/api/reader").json()["on"] is False


def test_a_persons_wish_comes_first_and_then_the_closest_deadline(boss, add, make_bid, factory, db, ai):
    now = utcnow()
    late, soon, wish = (make_bid("PREPARING", closes_at=now + timedelta(days=d)) for d in (9, 2, 20))
    for bid in (late, soon):
        add(bid)
    file_id = add(wish)
    assert boss.post(f"/api/bids/{wish.id}/documents/{file_id}/read").status_code == 202
    switch(boss)
    order = []
    while ai_reader.read_next(factory):
        done = {r.bid_id for r in rows(db) if r.status == "succeeded"}
        order += done - set(order)
    assert order == [wish.id, soon.id, late.id]


# --- waiting, with the reason ------------------------------------------------------------------------


def test_the_daily_limit_lets_them_wait_and_midnight_starts_them(boss, add, make_bid, run_jobs, db, ai):
    switch(boss, per_day=1)
    first, second = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=1)), make_bid("PREPARING")
    add(first), add(second)
    run_jobs()
    assert reads(boss, first)["items"][0]["status"] == "succeeded"
    seen = reads(boss, second)
    assert seen["items"][0]["status"] == "queued" and seen["left_today"] == 0
    assert seen["wait"]["cause"] == "day" and "limit of 1 AI readings" in seen["wait"]["why"]
    assert "by itself at midnight" in seen["wait"]["then"]
    state = boss.get("/api/intake").json()
    assert (state["waiting"], state["wait"]["cause"], state["readings_left"]) == (1, "day", 0)

    db.execute(update(DocumentRead).where(DocumentRead.bid_id == first.id).values(
        started_at=utcnow() - timedelta(days=1)))  # fmt: skip
    db.commit()
    run_jobs()  # nobody pressed anything
    assert [r.status for r in rows(db)] == ["succeeded", "succeeded"] and ai.asked == 2
    assert boss.get("/api/intake").json()["waiting"] == 0


def test_raising_the_limit_starts_them_too(boss, add, make_bid, run_jobs, db, ai):
    switch(boss, per_day=1)
    for _ in range(2):
        add(make_bid("PREPARING"))
    run_jobs()
    assert sorted(r.status for r in rows(db)) == ["queued", "succeeded"]
    assert switch(boss, per_day=2)["wait"] is None
    run_jobs()
    assert {r.status for r in rows(db)} == {"succeeded"}


def test_the_money_of_a_month_is_never_passed_by_more_than_one_reading(boss, add, make_bid, run_jobs, db, ai):
    ai.cost = Decimal("0.60")
    switch(boss, usd_per_month="1.00")
    for _ in range(4):
        add(make_bid("PREPARING"))
    run_jobs()
    seen = boss.get("/api/reader").json()
    assert ai.asked == 2 and Decimal(seen["month_usd"]) == Decimal("1.20") and seen["month"] == 2
    assert seen["wait"]["cause"] == "month" and "$1.00" in seen["wait"]["why"]
    assert [d["status"] for d in seen["documents"]] == ["queued", "queued"]


def test_no_credit_pauses_everything_and_goes_on_by_itself(boss, add, make_bid, run_jobs, db, ai, company):
    ai.problem = AiBusy("The Claude account has no credit left.", minutes=60)
    switch(boss)
    bids = [make_bid("PREPARING"), make_bid("PREPARING")]
    for bid in bids:
        add(bid)
    run_jobs()
    assert ai.asked == 1  # not asked again for each document
    seen = boss.get("/api/reader").json()
    assert (seen["wait"]["cause"], seen["today"]) == ("claude", 0) and "no credit" in seen["wait"]["why"]
    assert "tried again by itself at" in seen["wait"]["then"]
    assert {(r.status, r.attempts, r.error) for r in rows(db)} == {("queued", 0, None)}

    ai.problem = None
    run_jobs()
    assert ai.asked == 1  # still paused
    db.execute(update(Company).values(ai_paused_until=utcnow() - timedelta(seconds=1)))
    db.commit()
    run_jobs()
    assert {r.status for r in rows(db)} == {"succeeded"}
    assert boss.get("/api/reader").json()["wait"] is None


def test_try_now_does_not_wait_for_the_hour(boss, add, make_bid, run_jobs, db, ai):
    ai.problem = AiBusy("Claude did not accept the API key.", minutes=60)
    switch(boss)
    add(make_bid("PREPARING"))
    run_jobs()
    ai.problem = None
    assert boss.post("/api/reader/try").json()["wait"] is None
    run_jobs()
    assert rows(db)[0].status == "succeeded"


def test_one_document_that_does_not_work_does_not_stop_the_others(boss, add, make_bid, run_jobs, db, ai):
    switch(boss)
    first, second = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=1)), make_bid("PREPARING")
    add(first)
    ai.problem = AiBusy("Claude is not available right now.")
    run_jobs()
    ai.problem = None
    add(second)
    run_jobs()
    waiting, done = rows(db)
    assert (waiting.status, waiting.attempts, done.status) == ("queued", 1, "succeeded")
    assert "not available" in waiting.error and "by itself at" in waiting.error
    assert reads(boss, first)["wait"] is None

    ai.problem = AiBusy("Claude is not available right now.")
    for _ in range(ai_reader.TRIES):
        db.execute(update(DocumentRead).values(next_at=None))
        db.commit()
        run_jobs()
    last = rows(db)[0]
    assert (last.status, last.attempts, last.error) == ("failed", 6, "Claude is not available right now.")
    ai_reader.plan(db)
    assert len(rows(db)) == 2  # it does not go round and round


def test_what_cannot_be_read_says_why(boss, add, make_bid, run_jobs, db, ai):
    ai.problem = AiError("The document is too long to read in one go.")
    switch(boss)
    bid = make_bid("PREPARING")
    add(bid)
    run_jobs()
    [shown] = boss.get("/api/reader").json()["documents"]
    assert (shown["status"], shown["why"]) == ("failed", "The document is too long to read in one go.")


def test_a_computer_that_is_off_is_named(boss, add, make_bid, db, company):
    switch(boss)
    add(make_bid("PREPARING"))
    db.add(WorkerBeat(id=1, seen_at=utcnow() - timedelta(hours=2), reader="mock"))
    file = db.scalar(select(StoredFile))
    db.add(UploadItem(
        company_id=company.id, file_id=file.id, filename="a.pdf", kind="bid_pdf", status="queued",
        created_by=db.scalar(select(User.id)),
    ))  # fmt: skip
    db.commit()
    state = boss.get("/api/intake").json()
    assert (state["waiting"], state["wait"]["cause"]) == (
        2,
        "computer",
    )  # also the file that AI does not need
    assert "off or asleep since" in state["wait"]["why"] and "as soon as" in state["wait"]["then"]
    assert boss.get("/api/uploads").json()["wait"]["cause"] == "computer"

    ai_reader.beat(db)
    state = boss.get("/api/intake").json()
    assert (state["waiting"], state["wait"]) == (0, None)


def test_a_second_worker_without_a_key_does_not_speak_over_the_one_that_reads(db, company, monkeypatch):
    ai_reader.beat(db)
    seen = db.scalar(select(WorkerBeat.seen_at))
    monkeypatch.setattr(ai_reader, "get_llm", lambda: None)
    ai_reader.beat(db)
    assert db.execute(select(WorkerBeat.seen_at, WorkerBeat.reader)).one() == (seen, "mock")
    assert ai_reader.why_waiting(db, company.id) is None

    db.execute(update(WorkerBeat).values(seen_at=utcnow() - timedelta(hours=1)))  # the other one is off
    db.commit()
    ai_reader.beat(db)
    assert ai_reader.why_waiting(db, company.id).cause == "key"


def test_the_next_step_of_the_bid_says_that_its_pdf_waits(boss, add, make_bid, run_jobs, db, ai):
    ai.cost = Decimal("5")
    switch(boss, usd_per_month="1.00")
    add(make_bid("PREPARING", closes_at=utcnow() + timedelta(days=1)))
    run_jobs()
    bid = make_bid("PREPARING")

    def step():
        flow = boss.get(f"/api/bids/{bid.id}/flow").json()
        return flow["next"], next(s for s in flow["steps"] if s["key"] == "papers")

    assert step()[0]["title"] == "Add the bid PDF"
    add(bid)
    now, papers = step()
    assert (now["title"], now["waiting"], now["button"]) == ("The bid PDF waits for AI", "app", None)
    assert "$1.00 for AI this month is used up" in now["detail"] and papers["state"] == "wait"
    db.execute(update(DocumentRead).where(DocumentRead.status == "queued").values(status="running"))
    db.commit()
    assert step()[0]["title"] == "AI is reading the bid PDF"
    db.execute(update(DocumentRead).where(DocumentRead.status == "running").values(status="queued"))
    db.commit()
    switch(boss, usd_per_month="100")
    assert "by itself in a moment" in step()[0]["detail"]
    run_jobs()
    assert "paper" in step()[0]["title"]  # read, so now it is about our papers


# --- a worker that stops in the middle -----------------------------------------------------------------


def test_what_was_paid_for_is_never_paid_for_again(boss, add, make_bid, run_jobs, db, ai, monkeypatch):
    switch(boss)
    add(make_bid("PREPARING"))
    real = ai_reader.apply_reading
    monkeypatch.setattr(ai_reader, "apply_reading", lambda *a, **k: 1 / 0)
    run_jobs()
    [read] = rows(db)
    assert (read.status, ai.asked) == ("queued", 1) and read.result and read.started_at  # and it counts
    monkeypatch.setattr(ai_reader, "apply_reading", real)
    db.execute(update(DocumentRead).values(next_at=None))
    db.commit()
    run_jobs()
    assert (rows(db)[0].status, ai.asked) == ("succeeded", 1)


def test_a_reading_left_behind_is_taken_over(boss, add, make_bid, run_jobs, db, ai):
    switch(boss)
    add(make_bid("PREPARING"))
    lease = utcnow() + timedelta(minutes=3)
    db.execute(update(DocumentRead).values(status="running", attempts=1, next_at=lease))
    db.commit()
    run_jobs()
    assert (rows(db)[0].status, ai.asked) == ("running", 0)  # somebody else is at it
    db.execute(update(DocumentRead).values(next_at=utcnow() - timedelta(seconds=1)))
    db.commit()
    run_jobs()
    assert (rows(db)[0].status, ai.asked) == ("succeeded", 1)
