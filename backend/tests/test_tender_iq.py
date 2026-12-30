"""Copying from GeM Tender IQ: what is unknown stays unknown, and what people decided is kept."""

import copy as copying
import io
import json
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app import tender_iq
from app.alerts import bid_deadlines
from app.bids import mark_missed_bids
from app.db import utcnow
from app.models import AuditEvent, Bid, BidSourceDetails, BidVersion, Job, Keyword, Notification
from app.scoring import Profile, Weights, score_bid
from app.timezone import IST
from app.workflow import transition

SOON = (utcnow().astimezone(IST) + timedelta(days=1)).date().isoformat()


def row(number="GEM/2026/B/8230006", **changes):
    return {
        "id": number,
        "title": "Blackout curtains\nof various sizes",
        "department": "NA",
        "organization": "Indian Coast Guard",
        "state": "Not stated",
        "category": "Furniture",
        "tender_type": "GEM_BID",
        "status": "REJECTED",
        "estimated_value": 0,
        "emd": 0,
        "published_date": "2026-12-11",
        "closing_date": SOON,
        "bid_opening_date": SOON,
        "delivery_period": "Not stated",
        "required_experience_years": None,
        "description": "Items: Blackout curtains. Total quantity: 174. Reserved for MSE sellers. Documents "
        "sought from the seller: Past Performance, Certificate (Requested in ATC). Estimated value is not "
        "stated in the bid document.",
        "source_url": "https://bidplus.gem.gov.in/showbidDocument/10115308",
        "bid_facts": None,
        "gem_info": None,
        "approved_by": None,
        "approved_at": None,
        "rejected_reason": None,
    } | changes


def said(number="GEM/2026/B/8230006", kind="REJECTED", who="Asha", when="2026-12-14T07:59:00+00:00"):
    return {"tender_id": number, "type": kind, "actor": who, "timestamp": when}


SENT = row(
    "GEM/2026/B/8230007",
    status="SUBMITTED",
    approved_by="Ravi",
    approved_at="2026-12-12T07:00:00+00:00",
    estimated_value=Decimal("125000.5"),
    emd=35000,
)
SENT_LOG = said(SENT["id"], "PACKAGE_SUBMITTED", "Asha", "2026-12-15T08:43:00+00:00")
AUCTION = row(
    "GEM/2026/R/796169",
    tender_type="REVERSE_AUCTION",
    rejected_reason="Reverse auction: nothing to submit",
    source_url="https://bidplus.gem.gov.in/all-bids",
)


@pytest.fixture
def run(db, company):
    def go(*tenders, activity=(), keywords=()):
        data = {"tenders": tenders, "activity": activity, "keywords": keywords}
        done, problems = tender_iq.copy(db, company.id, copying.deepcopy(data))
        db.commit()
        return done, problems

    return go


def bid_of(db, number="GEM/2026/B/8230006"):
    db.expire_all()
    return db.scalars(select(Bid).where(Bid.bid_number == number)).one()


def facts(db, bid):
    return db.scalars(select(BidSourceDetails.data).where(BidSourceDetails.bid_id == bid.id)).one()


# --- keywords ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("term", "text", "leave_out"),
    [
        ("Towel", "Towel", []),
        ("Sofa -branded -Bed", "Sofa", ["branded", "Bed"]),
        ('Dressing Table -Urinal -"Office Table"', "Dressing Table", ["Urinal", "Office Table"]),
        ("Desk Set for Class-room / Training", "Desk Set for Class-room / Training", []),
    ],
)
def test_words_to_leave_out_are_taken_from_the_keyword(term, text, leave_out):
    found = tender_iq.keyword({"term": term, "category": "Furniture", "enabled": False})
    assert (found.text, found.exclude, found.enabled, found.match) == (text, leave_out, False, "contains")


def test_keywords_are_copied_once_with_their_switch(db, run):
    words = [
        {"term": "Sofa", "category": "Furniture", "enabled": True},
        {"term": "Sofa -Bed", "category": "Furniture", "enabled": False},
    ]
    done, problems = run(keywords=words)
    assert (done["keywords created"], done["keywords on"], done["keywords off"], problems) == (2, 1, 1, [])
    db.scalars(select(Keyword).where(Keyword.enabled)).one().enabled = False  # changed here afterwards
    done, _ = run(keywords=words)
    assert done["keywords unchanged"] == 2 and done["keywords created"] == 0
    assert db.scalar(select(func.count()).select_from(Keyword).where(Keyword.enabled)) == 0


# --- tenders ----------------------------------------------------------------------------------------


def test_what_is_not_stated_stays_unknown(db, run):
    run(row(), activity=[said()])
    bid = bid_of(db)
    assert (bid.title, bid.quantity) == ("Blackout curtains of various sizes", 174)
    assert (bid.state, bid.department, bid.estimated_value, bid.emd_amount) == (None,) * 4
    assert (bid.category, bid.bid_type, bid.reverse_auction) == (None,) * 3  # their label is not GeM's
    assert bid.closes_at.astimezone(IST).strftime("%Y-%m-%d %H:%M") == f"{SOON} 23:59"
    data = facts(db, bid)
    assert data["required_documents"] == "Past Performance, Certificate (Requested in ATC)"
    assert data["reserved_for"] == "MSE sellers"
    assert not {"emd_required", "delivery_period", "experience_years", "gem_status", "boq"} & set(data)


def test_every_fact_is_copied(db, run, executive, login):
    found = {
        "bidKind": "BOQ",
        "emdRequired": False,
        "emdExemptionAllowed": True,
        "sampleRequired": True,
        "bisRequired": False,
        "installationRequired": True,
        "brands": ["Godrej", "Godrej", "Durian"],
        "stateRestriction": {"kind": "STATE_GST", "state": "Tamil Nadu"},
        "officeRequired": {},
        "retender": True,
        "preBid": {"date": "2026-11-27 14:00", "venue": "UNKNOWN"},
    }
    gem = {
        "quantity": 12,
        "status": {"code": "OPEN", "label": "Open for bidding", "checkedAt": "2026-12-13T20:00:00.000Z"},
        "items": [{"name": "Curtain (V2)", "unit": "pieces", "quantity": 12}],
    }
    run(
        row(bid_facts=found, gem_info=gem, delivery_period="15 days", required_experience_years=3),
        activity=[said()],
    )
    bid = bid_of(db)
    data = facts(db, bid)
    assert (bid.bid_type, bid.quantity) == ("boq", 12)
    expected = {
        "emd_required": False,
        "emd_exemption": True,
        "sample_required": True,
        "bis_required": False,
        "installation_required": True,
        "office_required": True,
        "brand_required": "Godrej, Durian",
        "state_rule": "The seller needs a GST registration in Tamil Nadu",
        "corrigendum": "Re-tender",
        "pre_bid_meeting": "27 Nov 2026, 14:00 IST",
        "gem_status": "Open for bidding (on 14 Dec 2026)",
        "delivery_period": "15 days",
        "experience_years": 3,
        "document_url": "https://bidplus.gem.gov.in/showbidDocument/10115308",
        "boq": [{"title": "Curtain (V2)", "quantity": "12", "unit": "pieces"}],
    }
    assert {k: data.get(k) for k in expected} == expected
    shown = login(executive).get(f"/api/bids/{bid.id}/source-details").json()
    assert shown["document_read_at"] is None and shown["document_url"] == expected["document_url"]
    by_key = {f["key"]: f for f in shown["facts"]}
    assert {v["source"] for f in shown["facts"] for v in f["values"]} == {"tender_iq"}
    assert not any(f["differs"] for f in shown["facts"])
    assert by_key["closes_at"]["in_use"] and by_key["sample_required"]["values"][0]["value"] is True


def test_email_addresses_are_dropped(db, run):
    run(row(title="Curtains, ask buyer.one@example.gov.in first"), activity=[said()])
    assert bid_of(db).title == "Curtains, ask first"
    assert "@" not in json.dumps(facts(db, bid_of(db)))


def test_a_rejection_keeps_its_reason_person_and_time(db, run, executive, login):
    first = said(who="Ravi", when="2026-12-01T07:00:00+00:00")
    run(row(rejected_reason="( PAC Only )\n"), activity=[said(), first])
    client = login(executive)
    listed = client.get("/api/bids?view=rejected&closing=all").json()["items"]
    assert [(b["status"], b["decision_reason"]) for b in listed] == [("FILTERED_OUT", "( PAC Only )")]
    event = client.get(f"/api/bids/{listed[0]['id']}/activity").json()[0]
    assert (event["action"], event["actor"], event["reason"]) == ("bid.taken_over", None, "( PAC Only )")
    d = event["details"]
    assert (d["by"], d["at"], d["filed_under"]) == ("Asha", "2026-12-14T07:59:00+00:00", "Furniture")
    # A person can take it back into the inbox, and copying again does not reject it again.
    moved = {"action": "restore", "from_status": "FILTERED_OUT"}
    assert client.post(f"/api/bids/{listed[0]['id']}/transition", json=moved).status_code == 200
    run(row(rejected_reason="( PAC Only )\n"), activity=[said(), first])
    assert bid_of(db).status == "NEW"


def test_auctions_stay_with_the_auctions(db, run, executive, login):
    run(AUCTION)
    bid = bid_of(db, AUCTION["id"])
    assert bid.status == "NEW" and bid.reverse_auction is True
    client = login(executive)
    assert client.get("/api/bids?view=rejected&closing=all").json()["total"] == 1
    assert client.get("/api/bids?view=inbox&closing=all").json()["total"] == 0
    assert "document_url" not in facts(db, bid)  # their link is only GeM's list of all bids


def test_an_open_tender_comes_into_the_inbox(db, run):
    run(row(status="NEW"))
    assert bid_of(db).status == "NEW"
    assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.bid_id.is_not(None))) == 0


def test_a_submitted_tender_invents_no_reference_or_price(db, run, manager, login):
    run(SENT, activity=[SENT_LOG])
    bid = bid_of(db, SENT["id"])
    assert (bid.status, bid.estimated_value, bid.emd_amount) == ("SUBMITTED", Decimal("125000.50"), 35000)
    client = login(manager)
    screen = client.get(f"/api/bids/{bid.id}/submission").json()
    assert screen["record"] is None and screen["checks"] == [] and screen["blocked"] is None
    marked = datetime.fromisoformat(SENT_LOG["timestamp"])
    assert (screen["elsewhere"]["app"], screen["elsewhere"]["by"]) == ("GeM Tender IQ", "Asha")
    assert datetime.fromisoformat(screen["elsewhere"]["at"]) == marked
    waiting = client.get("/api/submissions?stage=waiting").json()["items"]
    assert [(w["submitted_at"], w["reference"], w["total"]) for w in waiting] == [(None, None, None)]
    assert datetime.fromisoformat(waiting[0]["marked_at"]) == marked
    assert mark_missed_bids(db, utcnow() + timedelta(days=30)) == 0


def test_the_result_of_a_copied_submission_can_be_recorded(db, run, manager, login):
    run(SENT, activity=[SENT_LOG])
    client, bid = login(manager), bid_of(db, SENT["id"])
    today = utcnow().astimezone(IST).date().isoformat()
    body = {"qualified": True, "decided_on": today}
    assert client.post(f"/api/bids/{bid.id}/result/technical", json=body).status_code == 200
    body = {"won": False, "decided_on": today, "reason": "price"}
    result = client.post(f"/api/bids/{bid.id}/result/final", json=body)
    assert result.status_code == 200 and result.json()["submitted_total"] is None
    assert bid_of(db, SENT["id"]).status == "LOST"


def test_a_copied_submission_can_be_undone(db, run, manager, login):
    run(SENT, activity=[SENT_LOG])
    client, bid = login(manager), bid_of(db, SENT["id"])
    body = {"action": "withdraw_submission", "from_status": "SUBMITTED", "reason": "Marked by mistake"}
    assert client.post(f"/api/bids/{bid.id}/transition", json=body).status_code == 200
    screen = client.get(f"/api/bids/{bid.id}/submission").json()
    assert screen["elsewhere"] is None and "No price was approved" in screen["blocked"]
    run(SENT, activity=[SENT_LOG])
    assert bid_of(db, SENT["id"]).status == "READY_TO_SUBMIT"


# --- bids that were here before ---------------------------------------------------------------------


def test_our_own_values_and_decisions_win(db, run, make_bid, executive):
    closes = datetime.fromisoformat(f"{SOON}T13:00:00+05:30")
    bid = make_bid(bid_number="GEM/2026/B/8230006", title="Our title", quantity=9, closes_at=closes)
    transition(db, bid, "shortlist", executive)
    db.commit()
    done, _ = run(row(), activity=[said()])
    assert done["tenders created"] == 0 and done["kept as SHORTLISTED: GEM/2026/B/8230006"] == 1
    bid = bid_of(db)
    assert (bid.status, bid.title, bid.quantity, bid.closes_at) == ("SHORTLISTED", "Our title", 9, closes)
    assert bid.organisation == "Indian Coast Guard"  # it was not known here
    data = facts(db, bid)
    assert data["title"] == "Blackout curtains of various sizes"  # shown beside ours
    assert "closes_at" not in data  # the same day, but without the time we know


def test_an_undecided_bid_takes_over_the_decision(db, run, make_bid):
    make_bid(bid_number="GEM/2026/B/8230006")
    run(row(), activity=[said()])
    assert bid_of(db).status == "FILTERED_OUT"


def test_copying_again_changes_nothing_but_follows_a_new_closing_date(db, run):
    rows, log = [row(), SENT, AUCTION], [said(), SENT_LOG]
    done, _ = run(*rows, activity=log)
    assert done["tenders created"] == 3
    models = (Bid, BidVersion, AuditEvent, BidSourceDetails, Notification)
    before = [db.scalar(select(func.count()).select_from(m)) for m in models]
    done, _ = run(*rows, activity=log)
    assert done == {"tenders unchanged": 3}
    assert [db.scalar(select(func.count()).select_from(m)) for m in models] == before
    later = (utcnow().astimezone(IST) + timedelta(days=9)).date().isoformat()
    done, _ = run(row(closing_date=later), activity=log)
    assert done["tenders updated"] == 1 and bid_of(db).status == "FILTERED_OUT"
    assert bid_of(db).closes_at.astimezone(IST).date().isoformat() == later


# --- all or nothing ---------------------------------------------------------------------------------


@pytest.fixture
def command(db, company, monkeypatch, capsys):
    db.commit()

    class Same:
        def __enter__(self):
            return db

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(tender_iq, "SessionLocal", Same)

    def go(data, *options):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data, default=str)))
        monkeypatch.setattr("sys.argv", ["tender_iq", *options])
        return tender_iq.main(), capsys.readouterr().out

    return go


def test_a_status_nobody_explained_is_not_guessed(run):
    assert run(row())[1] == ["GEM/2026/B/8230006: its status is not explained by its history"]


def test_a_try_saves_nothing(db, command):
    data = {"tenders": [row()], "activity": [said()], "keywords": []}
    code, text = command(data)
    assert code == 0 and "1  tenders created" in text and "Nothing was saved" in text
    assert db.scalar(select(func.count()).select_from(Bid)) == 0
    code, text = command(data, "--save")
    assert code == 0 and text.endswith("Saved.\n")
    assert db.scalar(select(func.count()).select_from(Bid)) == 1


def test_one_unreadable_tender_stops_the_whole_copy(db, command):
    bad = row("GEM/2026/B/8230009", closing_date="soon")
    code, text = command({"tenders": [row(), bad], "activity": [said()], "keywords": []}, "--save")
    assert code == 1 and "GEM/2026/B/8230009: Closing time: 'soon' is not valid" in text
    assert "Nothing was saved." in text and "Saved.\n" not in text.replace("Nothing was saved.\n", "")
    assert db.scalar(select(func.count()).select_from(Bid)) == 0


# --- what other screens make of it ------------------------------------------------------------------


def test_reports_count_what_people_did_there(db, run, executive, login):
    old = (utcnow() - timedelta(days=60)).isoformat()
    recent = (utcnow() - timedelta(days=5)).isoformat()
    second = row("GEM/2026/B/8230010", rejected_reason="PAC only")
    run(
        row(rejected_reason="Too small"),
        second,
        SENT | {"approved_at": recent},
        AUCTION,
        activity=[said(when=old), said(second["id"], when=recent), SENT_LOG | {"timestamp": recent}],
    )
    client = login(executive)
    month = client.get("/api/reports?period=30").json()
    assert (month["added"], month["turned_down"], month["submitted"]) == (4, 1, 1)
    assert (month["accepted"], month["approved"]) == (1, 1)
    assert month["reasons"] == [{"reason": "PAC only", "tenders": 1}]
    assert client.get("/api/reports?period=all").json()["turned_down"] == 2
    funnel = dict(client.get("/api/reports/results?period=all").json()["funnel"])
    assert [funnel[k] for k in ("Found", "Accepted", "Approved", "Submitted")] == [4, 1, 1, 1]
    lines = client.get("/api/reports/tenders.csv?period=all&view=all").text.splitlines()
    assert any(datetime.fromisoformat(SOON).strftime(",%d-%m-%Y,") in line for line in lines)
    assert not any("23:59" in line for line in lines)


def test_the_company_log_has_one_entry_for_the_whole_copy(run, executive, login):
    run(row(), SENT, AUCTION, activity=[said(), SENT_LOG])
    log = login(executive).get("/api/activity").json()
    assert [e["action"] for e in log] == ["tender_iq.copied"]
    assert log[0]["details"] == {"app": "GeM Tender IQ", "keywords": 0, "tenders": 3, "known": 0}


def test_copying_sends_no_alerts(db, run, run_jobs, executive):
    run(row(), SENT, AUCTION, activity=[said(), SENT_LOG])
    run_jobs()
    assert db.scalar(select(func.count()).select_from(Job).where(Job.status == "failed")) == 0
    assert db.scalar(select(func.count()).select_from(Notification)) == 0


def test_a_deadline_without_a_time_is_said_so(db, run, executive, login):
    run(row(status="NEW"))
    client, bid = login(executive), bid_of(db)
    transition(db, bid, "shortlist", executive)
    db.commit()
    assert bid_deadlines(db, bid.closes_at - timedelta(hours=3)) == 1
    message = db.scalars(select(Notification.message)).one()
    date = datetime.fromisoformat(SOON).strftime("%d %b %Y")
    assert f"closes on {date}. The time is not known here, so check it on GeM." in message
    assert "hours" not in message
    labels = [c["label"] for c in client.get(f"/api/bids/{bid.id}/submission").json()["checks"]]
    assert "The closing date has not passed, but its time is not known. Check it on GeM" in labels


def test_the_score_uses_the_copied_facts():
    profile = Profile(min_delivery_days=20)
    bid = Bid(bid_number="GEM/2026/B/1234567", title="Curtain")
    copied = {"delivery_period": "15 days", "emd_required": False}
    lines = {x.key: x for x in score_bid(bid, copied, [], profile, Weights()).lines}
    assert (lines["delivery"].result, lines["delivery"].note) == ("no", "15 days allowed")
    assert (lines["emd"].result, lines["emd"].note) == ("yes", "No EMD")
