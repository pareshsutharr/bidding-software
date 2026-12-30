"""Recording a submission, evaluation, the final result, and the figures drawn from them."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.bids import mark_missed_bids
from app.db import utcnow
from app.models import AuditEvent, Bid, BidResult, Company, Notification, PastPrice, Submission
from app.sources.manual import IST
from app.workflow import RULES
from tests.conftest import make_pdf
from tests.test_pricing import boss, costs, decide, propose, ready, send, staff  # noqa: F401


def day(days=0):
    return (utcnow().astimezone(IST).date() + timedelta(days=days)).isoformat()


def at(**ago):
    return (utcnow() - timedelta(**ago)).isoformat()


@pytest.fixture
def approved(ready, staff, boss):  # noqa: F811
    """A bid with 10 chairs at 1180 each, approved: 11,800 in all."""
    bid, line = ready
    version = propose(staff, bid, line).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    assert decide(boss, bid, version).status_code == 200
    return bid


def record(client, bid, **changes):
    body = {"submitted_at": at(), "reference": "ACK-1", "total": "11800"} | changes
    return client.post(f"/api/bids/{bid.id}/submission", json=body)


def technical(client, bid, qualified=True, **extra):
    body = {"qualified": qualified, "decided_on": day(), **extra}
    return client.post(f"/api/bids/{bid.id}/result/technical", json=body)


def final(client, bid, won=True, **extra):
    body = {"won": won, "decided_on": day(), **extra}
    return client.post(f"/api/bids/{bid.id}/result/final", json=body)


def bidders(client, bid, total=None, rank=None, *others):
    body = {"ours": {"total": total, "rank": rank}, "others": list(others)}
    return client.put(f"/api/bids/{bid.id}/result/bidders", json=body)


def rival(name="Rival", total="11000", rank=1, **extra):
    return {"name": name, "total": total, "rank": rank, **extra}


def step(client, bid, action, status, reason="because"):
    body = {"action": action, "from_status": status, "reason": reason}
    return client.post(f"/api/bids/{bid.id}/transition", json=body)


def status(db, bid):
    db.expire_all()
    return db.get(Bid, bid.id).status


# --- submission -------------------------------------------------------------------------------------


def test_the_screen_shows_what_to_submit(approved, staff):  # noqa: F811
    body = staff.get(f"/api/bids/{approved.id}/submission").json()
    assert body["blocked"] is None and body["record"] is None and body["total"] == "11800.00"
    assert (body["products"][0]["rate"], body["products"][0]["amount"]) == ("1180.00", "11800.00")
    failed = [c["label"] for c in body["checks"] if not c["ok"]]
    assert "The papers are not put together yet" in failed and "The price is approved" not in failed


def test_a_submission_is_recorded_with_its_facts(approved, staff, db):  # noqa: F811
    response = record(staff, approved)
    assert response.status_code == 201, response.text
    saved = response.json()["record"]
    assert (saved["reference"], saved["total"], saved["rate_version"]) == ("ACK-1", "11800.00", 1)
    assert "The papers are not put together yet" in saved["not_ready"]
    assert status(db, approved) == "SUBMITTED"
    assert db.get(Bid, approved.id).submission_recorded_at
    actions = db.scalars(select(AuditEvent.action).where(AuditEvent.bid_id == approved.id)).all()
    assert actions[-2:] == ["submission.recorded", "bid.record_submission"]
    assert any("submitted on GeM." in n.message for n in db.query(Notification))
    assert record(staff, approved).status_code == 409


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"submitted_at": (utcnow() + timedelta(hours=1)).isoformat()}, "future"),
        ({"total": "11799.99"}, "not the approved total"),
        ({"reference": "  "}, "reference"),
        ({"total": "0"}, "total"),
        ({"submitted_at": "2026-01-01T10:00:00"}, "timezone"),
    ],
)
def test_wrong_facts_are_refused(approved, staff, db, changes, words):  # noqa: F811
    response = record(staff, approved, **changes)
    assert response.status_code in (400, 422) and words in response.json()["detail"]
    assert status(db, approved) == "READY_TO_SUBMIT" and db.query(Submission).count() == 0


def test_a_different_total_needs_a_note_and_tells_the_manager_without_figures(approved, staff, db):  # noqa: F811
    assert record(staff, approved, total="11900", note="GeM rounded it").status_code == 201
    message = db.scalars(select(Notification.message).order_by(Notification.id.desc())).first()
    assert "not at the approved total" in message and "11" not in message.replace(approved.bid_number, "")


def test_nothing_is_recorded_without_an_approved_rate(staff, make_bid):  # noqa: F811
    for state in ("PREPARING", "RATE_PENDING", "READY_TO_SUBMIT", "MISSED", "NEW"):
        assert record(staff, make_bid(state)).status_code == 409


def test_late_recording_after_the_deadline(approved, staff, db):  # noqa: F811
    db.get(Bid, approved.id).closes_at = utcnow() - timedelta(minutes=10)
    db.commit()
    mark_missed_bids(db, utcnow())
    assert status(db, approved) == "MISSED"
    late = record(staff, approved)
    assert late.status_code == 400 and "after the closing time" in late.json()["detail"]
    assert record(staff, approved, submitted_at=at(hours=1)).status_code == 201
    assert staff.get("/api/reports").json()["missed"] == 0


def test_corrections_keep_the_old_values(approved, staff, db):  # noqa: F811
    record(staff, approved)
    url = f"/api/bids/{approved.id}/submission"
    body = {"submitted_at": at(minutes=5), "reference": "ACK-2", "total": "11800"}
    assert staff.put(url, json=body).status_code == 422  # a reason is needed
    fixed = staff.put(url, json=body | {"reason": "Typing mistake"}).json()
    assert fixed["record"]["reference"] == "ACK-2"
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "submission.corrected")).one()
    assert (event.details["old"]["reference"], event.reason) == ("ACK-1", "Typing mistake")


def test_acknowledgement_file(approved, staff, db):  # noqa: F811
    url = f"/api/bids/{approved.id}/submission/acknowledgement"
    pdf = [("files", ("ack.pdf", make_pdf("Acknowledgement")))]
    assert staff.post(url, files=pdf).status_code == 409
    record(staff, approved)
    assert staff.get(f"{url}/link").status_code == 404
    assert staff.post(url, files=[("files", ("a.pdf", b"not a pdf"))]).status_code == 400
    assert staff.post(url, files=pdf).json()["record"]["acknowledgement"] == "ack.pdf"
    assert staff.get(f"{url}/link").json()["url"]


def test_only_a_manager_undoes_a_submission(approved, staff, boss, db):  # noqa: F811
    record(staff, approved)
    assert step(staff, approved, "withdraw_submission", "SUBMITTED").status_code == 403
    assert step(boss, approved, "withdraw_submission", "SUBMITTED").status_code == 200
    assert status(db, approved) == "READY_TO_SUBMIT"
    assert db.query(Submission).count() == 0 and db.get(Bid, approved.id).submission_recorded_at is None
    assert staff.get("/api/reports").json()["submitted"] == 0
    assert record(staff, approved, reference="ACK-9").status_code == 201


def test_moves_that_need_facts_cannot_be_made_without_them(boss, make_bid):  # noqa: F811
    for action, rule in RULES.items():
        if rule.form:
            source = next(iter(rule.moves))
            response = step(boss, make_bid(source), action, source)
            assert response.status_code == 409 and "step for it" in response.json()["detail"], action


# --- results ----------------------------------------------------------------------------------------


@pytest.fixture
def sent(approved, staff):  # noqa: F811
    assert record(staff, approved).status_code == 201
    return approved


def test_from_submission_to_won(sent, staff, db):  # noqa: F811
    assert final(staff, sent).status_code == 409  # not before the technical result
    assert bidders(staff, sent, "11800", 1).status_code == 409
    assert technical(staff, sent).json()["qualified"] is True
    assert status(db, sent) == "FINANCIAL_EVALUATION"
    body = bidders(
        staff, sent, "11800", 1, rival(total="12500", rank=2), rival("Out", "9000", None, qualified=False)
    )
    assert body.status_code == 200, body.text
    assert (body.json()["our_rank"], body.json()["gap_percent"], body.json()["warnings"]) == (1, "0.0", [])
    done = final(staff, sent, order_value="11800").json()
    assert (done["outcome"], done["order_value"], done["result_on"]) == ("won", "11800.00", day())
    assert status(db, sent) == "WON"
    past = db.query(PastPrice).one()
    assert (past.our_rate, past.l1_rate, past.quantity) == (Decimal(1180), Decimal(1180), Decimal(10))


def test_a_loss_teaches_the_l1_rate(sent, staff, db):  # noqa: F811
    technical(staff, sent)
    assert final(staff, sent, False).status_code == 400  # a reason is needed
    assert final(staff, sent, False, reason="other").status_code == 400  # "other" needs words
    assert final(staff, sent, False, reason="nonsense").status_code == 400
    assert final(staff, sent, False, reason="price").json()["loss_reason"] == "Our price was higher"
    assert db.query(PastPrice).one().l1_rate is None
    # The prices are often published later. The price history follows them.
    out = bidders(staff, sent, "11800", 2, rival()).json()
    assert out["gap_percent"] == "7.3"
    db.expire_all()
    assert db.query(PastPrice).one().l1_rate == Decimal(1100)


def test_the_app_never_decides_from_price(sent, staff):  # noqa: F811
    technical(staff, sent)
    out = bidders(staff, sent, "11800", 1, rival(total="11000", rank=2)).json()
    assert out["outcome"] is None and "cheaper" in out["warnings"][0]
    refused = final(staff, sent, False, reason="preference")
    assert refused.status_code == 400 and "We were L1" in refused.json()["detail"]
    assert final(staff, sent, False, reason="preference", note="MSE bidder matched L1").status_code == 200


def test_disqualified_bidders_have_no_rank(sent, staff):  # noqa: F811
    assert technical(staff, sent, False).status_code == 400
    out = technical(staff, sent, False, reason="document", note="Turnover paper").json()
    assert (out["qualified"], out["technical_reason"]) == (False, "Document missing or not accepted")
    assert bidders(staff, sent, "11800", 2).status_code == 400
    assert bidders(staff, sent, None, None, rival(qualified=False)).status_code == 422
    assert bidders(staff, sent, None, None, rival(), rival("RIVAL", rank=2)).status_code == 422
    assert bidders(staff, sent, None, None, rival()).json()["gap_percent"] is None


@pytest.mark.parametrize(("shift", "words"), [(1, "future"), (-3, "before the bid was submitted")])
def test_result_dates_must_make_sense(sent, staff, shift, words):  # noqa: F811
    response = technical(staff, sent, decided_on=day(shift))
    assert response.status_code == 400 and words in response.json()["detail"]


def test_only_a_manager_corrects_a_result(sent, staff, boss, db):  # noqa: F811
    technical(staff, sent)
    final(staff, sent, order_value="11800")
    assert step(staff, sent, "correct_result", "WON").status_code == 403
    assert step(boss, sent, "correct_result", "WON").status_code == 200
    db.expire_all()
    result = db.get(BidResult, sent.id)
    assert (result.qualified, result.result_on, result.order_value) == (True, None, None)
    assert db.query(PastPrice).count() == 0
    assert boss.get("/api/reports").json()["won"] == 0  # a corrected mistake is not a win
    assert step(boss, sent, "correct_result", "FINANCIAL_EVALUATION").status_code == 200
    db.expire_all()
    assert db.get(BidResult, sent.id).qualified is None
    assert technical(staff, sent, False, reason="terms").status_code == 200
    assert step(boss, sent, "reinstate", "DISQUALIFIED").status_code == 200
    db.expire_all()
    assert db.get(BidResult, sent.id).technical_reason is None


def test_multi_item_bids_save_only_certain_rates(sent, staff, db):  # noqa: F811
    row = db.query(Submission).one()
    line = row.rate_version.lines[0]
    row.rate_version.lines = [line, line | {"line_id": 0, "title": "Table", "rate": "50.00"}]
    db.commit()
    technical(staff, sent)
    bidders(staff, sent, "11800", 2, rival())
    final(staff, sent, False, reason="price")
    assert [(p.our_rate, p.l1_rate) for p in db.query(PastPrice)] == [(1180, None), (50, None)]
    bidders(staff, sent, "11500", 2, rival())  # changed in the auction: no item rate is certain now
    db.expire_all()
    assert db.query(PastPrice).count() == 0


# --- clarifications and deadlines -------------------------------------------------------------------


def test_clarifications(sent, staff, make_bid, db):  # noqa: F811
    url = f"/api/bids/{sent.id}/clarifications"
    ask = {"question": "Send the turnover proof", "due_at": (utcnow() + timedelta(days=2)).isoformat()}
    assert staff.post(f"/api/bids/{make_bid('PREPARING').id}/clarifications", json=ask).status_code == 409
    row = staff.post(url, json=ask).json()["clarifications"][0]
    listed = staff.get("/api/deadlines").json()
    assert [(d["kind"], d["bid_id"]) for d in listed["items"]] == [("clarification", sent.id)]
    assert staff.get("/api/submissions").json()["items"][0]["question_due"]
    late = ask | {"due_at": at(days=1)}
    assert staff.put(f"/api/clarifications/{row['id']}", json=late).status_code == 200
    assert staff.get("/api/deadlines").json()["total"] == 1  # late answers stay on the list
    answer = {"answered": True, "answer": "Uploaded on GeM"}
    done = staff.put(f"/api/clarifications/{row['id']}/answer", json=answer).json()["clarifications"][0]
    assert done["answered_at"] and done["answer"] == "Uploaded on GeM"
    assert staff.put(f"/api/clarifications/{row['id']}/answer", json=answer).status_code == 409
    assert staff.get("/api/deadlines").json()["total"] == 0


def test_deadlines_come_soonest_first(staff, make_bid):  # noqa: F811
    later = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=3))
    soon = make_bid("SHORTLISTED", closes_at=utcnow() + timedelta(hours=5))
    make_bid("PREPARING", closes_at=utcnow() + timedelta(days=30))
    make_bid("NEW", closes_at=utcnow() + timedelta(hours=1))
    assert [d["bid_id"] for d in staff.get("/api/deadlines").json()["items"]] == [soon.id, later.id]


# --- figures ----------------------------------------------------------------------------------------


@pytest.fixture
def finished(make_bid, db, company, staff):  # noqa: F811
    def make(outcome, category="Chairs", ours=None, first=None, reason=None):
        bid = make_bid("FINANCIAL_EVALUATION", category=category, organisation="Buyer A")
        if outcome == "DISQUALIFIED":
            bid.status = "TECHNICAL_EVALUATION"
            db.commit()
            assert technical(staff, bid, False, reason=reason).status_code == 200
        else:
            assert final(staff, bid, outcome == "WON", reason=reason).status_code == 200
            if first:
                assert bidders(staff, bid, ours, 2, rival(total=first)).status_code == 200
        return bid

    return make


def test_analytics(finished, staff):  # noqa: F811
    finished("WON")
    finished("WON", "chairs ")
    finished("LOST", ours="110", first="100", reason="price")
    finished("LOST", ours="130", first="100", reason="price")
    finished("LOST", "Tables", reason="auction")
    assert staff.get("/api/reports/results").json()["by_category"][0]["percent"] is None  # only 4 results
    finished("DISQUALIFIED", reason="document")
    body = staff.get("/api/reports/results").json()
    assert body["overall"] == {"name": None, "won": 2, "finished": 6, "percent": 33}
    chairs, tables = body["by_category"]
    assert (chairs["won"], chairs["finished"], chairs["percent"]) == (2, 5, 40)
    assert (tables["name"], tables["finished"], tables["percent"]) == ("Tables", 1, None)
    assert body["by_buyer"][0]["finished"] == 6
    assert body["loss_reasons"][0] == {"reason": "Our price was higher", "tenders": 2}
    assert body["disqualified_reasons"] == [{"reason": "Document missing or not accepted", "tenders": 1}]
    assert (body["gap_percent"], body["gap_bids"], body["gap_unknown"]) == ("20.0", 2, 1)
    report = staff.get("/api/reports").json()
    assert (report["won"], report["lost"], report["disqualified"]) == (2, 3, 1)


def test_the_funnel_never_widens(sent, staff, make_bid):  # noqa: F811
    make_bid("NEW")
    funnel = dict(staff.get("/api/reports/results").json()["funnel"])
    assert (funnel["Found"], funnel["Submitted"], funnel["Won"]) == (2, 1, 0)
    technical(staff, sent)
    final(staff, sent)
    funnel = dict(staff.get("/api/reports/results?period=all").json()["funnel"])
    assert (funnel["Submitted"], funnel["Technically qualified"], funnel["Won"]) == (1, 1, 1)


def test_csv_and_lists_show_the_result(sent, staff):  # noqa: F811
    waiting = staff.get("/api/submissions").json()
    assert (waiting["total"], waiting["items"][0]["reference"]) == (1, "ACK-1")
    technical(staff, sent)
    bidders(staff, sent, "11800", 2, rival())
    final(staff, sent, False, reason="price")
    row = staff.get("/api/submissions?stage=finished").json()["items"][0]
    assert (row["our_rank"], row["gap_percent"], row["reason"]) == (2, "7.3", "Our price was higher")
    text = staff.get("/api/reports/tenders.csv?period=all").text
    assert "ACK-1" in text and ",11800,L2,11000," in text


# --- who may see and do what ------------------------------------------------------------------------


def test_admin_reads_and_another_company_sees_nothing(sent, login, admin, make_user, db):
    viewer = login(admin)
    assert viewer.get(f"/api/bids/{sent.id}/submission").status_code == 200
    assert record(viewer, sent).status_code == 403
    assert technical(viewer, sent).status_code == 403
    other = Company(name="Other")
    db.add(other)
    db.commit()
    stranger = login(make_user("executive", "manager", company_id=other.id, email="x@example.com"))
    for path in ("submission", "submission/acknowledgement/link", "result"):
        assert stranger.get(f"/api/bids/{sent.id}/{path}").status_code == 404
    for response in (record(stranger, sent), technical(stranger, sent), bidders(stranger, sent, "1", 1)):
        assert response.status_code == 404
    assert stranger.get("/api/submissions").json()["total"] == 0
    assert stranger.get("/api/reports/results").json()["overall"]["finished"] == 0
    assert login().get(f"/api/bids/{sent.id}/result").status_code == 401
