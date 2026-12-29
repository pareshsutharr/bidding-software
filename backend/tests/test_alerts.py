"""Who is alerted, once only, and the emails that go out. The mail server here is a fake on this computer."""

from datetime import timedelta

import pytest
from sqlalchemy import update

from app import alerts, scoring, worker
from app.config import get_settings
from app.db import utcnow
from app.models import AlertDelivery, BidScore, CompanyDocument, DataSource, Job, Notification
from app.timezone import IST
from tests.fake_smtp import FakeSmtp

HOUR = timedelta(hours=1)


@pytest.fixture
def mail(monkeypatch):
    server = FakeSmtp().start()
    settings = get_settings()
    for name, value in {
        "smtp_host": "127.0.0.1", "smtp_port": server.port, "smtp_security": "none",
        "email_from": "bids@company.in", "app_url": "https://bids.company.in/",
    }.items():  # fmt: skip
        monkeypatch.setattr(settings, name, value)
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def owner(make_user):
    return make_user("executive", email="owner@company.in")


@pytest.fixture
def boss(make_user):
    return make_user("manager", email="boss@company.in")


@pytest.fixture
def deliver(db, run_jobs):
    def run():
        alerts.queue_deliveries(db)
        count = run_jobs()
        db.expire_all()
        return count

    return run


def told(db, user, kind=None):
    rows = db.query(Notification).filter_by(user_id=user.id).order_by(Notification.id)
    return [n.message for n in rows if kind is None or n.kind == kind]


def high(db, bid, total=90):
    db.merge(
        BidScore(
            bid_id=bid.id, company_id=bid.company_id, total=total, level="high", matched=[], lines=[],
            version_no=1, computed_at=utcnow(),
        )
    )  # fmt: skip
    db.commit()


# --- new tenders ------------------------------------------------------------------------------------


def test_one_message_for_all_new_high_tenders(db, make_bid, owner, boss, admin):
    for n in range(3):
        high(db, make_bid(title=f"Chair {n}"), 80 + n)
    high(db, make_bid(closes_at=utcnow() - HOUR))
    high(db, make_bid(bid_number="GEM/2026/R/7777777"))
    high(db, make_bid("SHORTLISTED"))
    assert alerts.new_high_bids(db) == 3
    assert alerts.new_high_bids(db) == 0
    assert len(told(db, owner)) == len(told(db, boss)) == 1 and told(db, admin) == []
    assert (
        told(db, owner)[0].startswith("3 new tenders with a high score. The best is")
        and "Chair 2" in told(db, owner)[0]
    )


def test_a_new_score_does_not_repeat_the_alert(db, make_bid, owner):
    bid = make_bid(title="Sofa")
    high(db, bid)
    alerts.new_high_bids(db)
    db.execute(update(BidScore).values(stale=True))
    db.commit()
    scoring.rescore(db)
    db.execute(update(BidScore).values(level="high"))
    db.commit()
    assert alerts.new_high_bids(db) == 0 and len(told(db, owner)) == 1


# --- deadlines --------------------------------------------------------------------------------------


def test_each_deadline_step_is_told_once(db, make_bid, owner):
    start = utcnow()
    bid = make_bid("PREPARING", closes_at=start + 80 * HOUR, owner_id=owner.id)
    sent = []
    for passed in (0, 9, 10, 57, 58, 75, 76, 81):
        sent.append(alerts.bid_deadlines(db, start + passed * HOUR))
    assert sent == [0, 1, 0, 1, 0, 1, 0, 0]
    assert ["71 hours" in told(db, owner)[0], "23 hours" in told(db, owner)[1]] == [True, True]
    assert "closes in 5 hours" in told(db, owner)[2] and "still being prepared" in told(db, owner)[2]
    bid.closes_at = start + 100 * HOUR  # the buyer extended it: the steps start again
    db.commit()
    assert alerts.bid_deadlines(db, start + 81 * HOUR) == 1


def test_a_late_start_sends_only_the_closest_step(db, make_bid, owner):
    make_bid("SHORTLISTED", closes_at=utcnow() + 3 * HOUR, owner_id=owner.id)
    assert [alerts.bid_deadlines(db), alerts.bid_deadlines(db)] == [1, 0]


def test_who_hears_of_a_deadline(db, make_bid, owner, boss, admin):
    soon = utcnow() + 5 * HOUR
    make_bid("PREPARING", closes_at=soon, owner_id=owner.id)
    assert (len(told(db, owner)), alerts.bid_deadlines(db), len(told(db, boss))) == (0, 1, 0)
    make_bid("RATE_PENDING", closes_at=soon, owner_id=owner.id)
    assert alerts.bid_deadlines(db) == 2  # the manager must act too
    make_bid("SHORTLISTED", closes_at=soon)
    assert alerts.bid_deadlines(db) == 2  # nobody owns it, so everyone who works on bids
    for status in ("NEW", "SUBMITTED", "REJECTED"):
        make_bid(status, closes_at=soon, owner_id=owner.id)
    assert alerts.bid_deadlines(db) == 0 and told(db, admin) == []


def test_hidden_mock_bids_are_silent_and_never_mailed(db, make_bid, owner, company, mail):
    make_bid("PREPARING", closes_at=utcnow() + HOUR, owner_id=owner.id, is_mock=True)
    source = DataSource(company_id=company.id, kind="mock", name="Mock", enabled=False)
    db.add(source)
    db.commit()
    assert alerts.bid_deadlines(db) == 0
    source.enabled = True
    db.commit()
    assert alerts.bid_deadlines(db) == 1 and db.query(AlertDelivery).count() == 0


# --- questions, documents, approvals, changes -------------------------------------------------------


def test_questions_from_the_buyer(db, make_bid, owner, boss, login):
    bid = make_bid("SUBMITTED", owner_id=owner.id)
    client = login(owner)
    ask = {"question": "Send the proof", "due_at": (utcnow() + 20 * HOUR).isoformat()}
    row = client.post(f"/api/bids/{bid.id}/clarifications", json=ask).json()["clarifications"][0]
    assert "has a question. Answer by" in told(db, boss, "question")[0]
    assert alerts.question_deadlines(db) == 2 and alerts.question_deadlines(db) == 0
    assert alerts.question_deadlines(db, utcnow() + 21 * HOUR) == 2
    assert "is not marked as given" in told(db, owner)[-1]
    client.put(f"/api/clarifications/{row['id']}/answer", json={"answered": True})
    assert alerts.question_deadlines(db, utcnow() + 16 * HOUR) == 0
    link = login(boss).get("/api/notifications").json()["items"][0]["link"]
    assert link == f"/bids/{bid.id}?tab=results"


def test_expiring_documents(db, company, owner):
    today = utcnow().astimezone(IST).date()

    def paper(title, days, **more):
        row = CompanyDocument(
            company_id=company.id, title=title, doc_type="iso", created_by=owner.id,
            expires_on=today + timedelta(days=days), **more,
        )  # fmt: skip
        db.add(row)
        db.commit()
        return row

    paper("ISO", 25)
    paper("Far", 60)
    paper("Old", -40)
    paper("Gone", 5, archived_at=utcnow())
    assert [alerts.expiring_documents(db), alerts.expiring_documents(db)] == [1, 0]
    assert "ISO expires in 25 days" in told(db, owner)[0]
    for later, words in ((20, "in 5 days"), (25, None), (26, "expired on")):
        count = alerts.expiring_documents(db, utcnow() + timedelta(days=later))
        assert count == (1 if words else 0)
        assert not words or words in told(db, owner)[-1]


def test_managers_hear_of_both_approvals_and_the_asker_does_not(db, make_bid, make_user, owner, boss, login):
    other = make_user("manager", email="other@company.in")
    bid = make_bid("SHORTLISTED", owner_id=owner.id)
    body = {"action": "request_decision", "from_status": "SHORTLISTED", "reason": "Good fit"}
    assert login(boss).post(f"/api/bids/{bid.id}/transition", json=body).status_code == 200
    assert told(db, boss) == told(db, owner) == []
    assert "go decision is waiting for your approval" in told(db, other, "approval")[0]


# --- email ------------------------------------------------------------------------------------------


def test_alerts_for_one_person_are_one_email(db, make_bid, owner, boss, mail, deliver):
    for _ in range(2):
        make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=owner.id)
    alerts.bid_deadlines(db)
    assert deliver() == 1 and deliver() == 0
    sent = mail.mails[0]
    assert (len(mail.mails), sent["To"], sent["Subject"]) == (1, "owner@company.in", "2 alerts from GeM Bids")
    assert "https://bids.company.in/bids/" in sent.get_content()
    assert {d.status for d in db.query(AlertDelivery)} == {"sent"}


def test_a_title_cannot_add_mail_headers(db, make_bid, owner, mail, deliver):
    high(db, make_bid(title="Chair\r\nBcc: spy@elsewhere.in\r\n\r\nकुर्सी"))
    alerts.new_high_bids(db)
    deliver()
    sent = mail.mails[0]
    assert sent["Bcc"] is None and "Bcc: spy" in sent["Subject"] and "कुर्सी" in sent.get_content()


def test_a_busy_server_is_tried_again(db, make_bid, owner, mail, deliver):
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=owner.id)
    alerts.bid_deadlines(db)
    mail.busy = True
    deliver()
    assert db.query(AlertDelivery).one().status == "waiting" and db.query(Job).one().status == "queued"
    mail.busy = False
    db.query(Job).one().run_at = utcnow()
    db.commit()
    deliver()
    assert db.query(AlertDelivery).one().status == "sent" and len(mail.mails) == 1


def test_giving_up_is_shown_to_the_admin(db, make_bid, make_user, admin, mail, deliver, login):
    lost = make_user("executive", email="nobody@company.in")
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=lost.id)
    alerts.bid_deadlines(db)
    deliver()
    status = login(admin).get("/api/alerts/status").json()
    assert (status["failed"], status["sent"], status["email_ready"]) == (1, 0, True)
    assert status["failures"][0]["error"] == "The mail server refused this address."
    mail.shutdown()
    mail.server_close()  # now nothing answers at all
    db.query(AlertDelivery).one().status = "waiting"
    db.commit()
    with pytest.raises(OSError):
        alerts.send_alerts(db, {"user_id": lost.id, "channel": "email"}, 5, True)
    db.expire_all()
    assert "could not be reached" in db.query(AlertDelivery).one().error
    assert deliver() == 0  # it is not tried for ever


def test_nothing_is_queued_without_a_mail_server_or_for_demo_logins(
    db, make_bid, owner, executive, monkeypatch
):
    assert get_settings().smtp_host == ""
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=owner.id)
    alerts.bid_deadlines(db)
    monkeypatch.setattr(get_settings(), "smtp_host", "127.0.0.1")
    monkeypatch.setattr(get_settings(), "email_from", "a@company.in")
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=executive.id)
    alerts.bid_deadlines(db)
    assert len(told(db, owner)) == len(told(db, executive)) == 1
    assert db.query(AlertDelivery).count() == 0


def test_people_choose_their_emails(db, make_bid, owner, boss, admin, login, mail):
    client = login(owner)
    seen = client.get("/api/alerts/preferences").json()
    assert seen["channels"] == {"email": "Email"} and seen["reachable"]
    assert "approval" not in {k["kind"] for k in seen["kinds"]}
    assert "approval" in {k["kind"] for k in login(boss).get("/api/alerts/preferences").json()["kinds"]}
    assert client.put("/api/alerts/preferences", json={"muted": {"pigeon": []}}).status_code == 400
    assert client.put("/api/alerts/preferences", json={"muted": {"email": ["nonsense"]}}).status_code == 422
    saved = client.put("/api/alerts/preferences", json={"muted": {"email": ["deadline"]}}).json()
    assert [k["kind"] for k in saved["kinds"] if k["muted"]] == ["deadline"]
    db.expire_all()
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=owner.id)
    alerts.bid_deadlines(db)
    assert len(told(db, owner)) == 1 and db.query(AlertDelivery).count() == 0  # still shown in the app
    assert client.get("/api/alerts/status").status_code == 403
    assert client.post("/api/alerts/test").status_code == 403


def test_test_email_goes_to_the_admin_only(make_user, login, mail, monkeypatch):
    client = login(make_user("admin", email="chief@company.in"))
    assert client.post("/api/alerts/test").status_code == 204
    assert [m["To"] for m in mail.mails] == ["chief@company.in"]
    monkeypatch.setattr(get_settings(), "smtp_password", "hush-hush")
    monkeypatch.setattr(get_settings(), "smtp_security", "starttls")
    refused = client.post("/api/alerts/test")  # the fake server has no encryption
    assert refused.status_code == 400 and "secure connection" in refused.json()["detail"]
    assert "hush-hush" not in refused.text + client.get("/api/alerts/status").text
    monkeypatch.setattr(get_settings(), "smtp_host", "")
    assert "not set up" in client.post("/api/alerts/test").json()["detail"]


def test_someone_who_left_gets_no_email(db, make_bid, owner, mail, deliver):
    make_bid("PREPARING", closes_at=utcnow() + 5 * HOUR, owner_id=owner.id)
    alerts.bid_deadlines(db)
    owner.is_active = False
    db.commit()
    deliver()
    assert mail.mails == [] and db.query(AlertDelivery).one().status == "failed"


def test_the_worker_runs_every_check(monkeypatch, factory):
    ran = []
    monkeypatch.setattr(worker, "SessionLocal", factory)
    checks = ["new_high_bids", "bid_deadlines", "question_deadlines", "expiring_documents"]
    for name in [*checks, "queue_deliveries"]:
        monkeypatch.setattr(alerts, name, lambda db, name=name: ran.append(name))
    worker.tick()
    assert ran == [*checks, "queue_deliveries"] and worker.HANDLERS["send_alerts"] is alerts.send_alerts
