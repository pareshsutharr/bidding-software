"""Costs, limits, rates and past prices. The leak test at the end matters most."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest

from app.db import utcnow
from app.models import AuditEvent, Bid, Notification
from tests.conftest import make_pdf
from tests.test_catalogue import add_item, add_line, confirm, sheet

SETTINGS = {
    "overhead_percent": "5",
    "finance_percent": "12",
    "emd_days": 365,
    "epbg_days": 730,
    "portal_percent": "1",
    "portal_free_up_to": "500",
    "portal_maximum": "1000",
}


@pytest.fixture
def staff(login, executive):
    return login(executive)


@pytest.fixture
def boss(login, manager):
    return login(manager)


@pytest.fixture
def ready(staff, make_bid, db):
    """A bid at the rate step with one confirmed item: 10 chairs with 18% GST."""
    bid = make_bid("PREPARING", estimated_value=Decimal(20000), documents_ready_at=utcnow())
    line = add_line(staff, bid)
    assert confirm(staff, line, add_item(staff)).status_code == 200
    assert staff.post(f"/api/bids/{bid.id}/catalogue/complete").status_code == 200
    return bid, line


def propose(client, bid, line, rate="1180", **extra):
    body = {"rates": [{"line_id": line["id"], "rate": rate}], **extra}
    return client.post(f"/api/bids/{bid.id}/rates", json=body)


def costs(client, bid, line, bid_terms=None, **changes):
    row = {
        "line_id": line["id"], "purchase": "700", "freight": "50", "installation": "0", "warranty": "30",
        "other": "20", "floor_rate": "1062", "ceiling_rate": "1298",
    } | changes  # fmt: skip
    terms = bid_terms or {"emd_paid": "1000", "epbg_percent": "5"}
    return client.put(f"/api/bids/{bid.id}/costs", json={"lines": [row], **terms})


def send(client, bid):
    response = client.post(
        f"/api/bids/{bid.id}/transition", json={"action": "request_rate", "from_status": "PREPARING"}
    )
    assert response.status_code == 200, response.text


def decide(client, bid, version, what="approve", **body):
    return client.post(f"/api/bids/{bid.id}/rates/{version['id']}/{what}", json=body)


def test_margin_is_worked_out_to_the_paisa(ready, staff, boss):
    bid, line = ready
    missing = boss.get(f"/api/bids/{bid.id}/costs").json()
    assert missing["at_latest"] is None and "Charges: Overhead %" in missing["missing"]
    assert boss.put("/api/cost-settings", json=SETTINGS).status_code == 200
    propose(staff, bid, line)
    body = costs(boss, bid, line).json()
    assert body["missing"] == []
    # 10 x 1180 = 11800; without 18% GST 10000. Goods 8000, overhead 400,
    # finance (1000 x 365 + 590 x 730) x 12% / 365 = 261.60, portal 1% = 118.
    assert body["at_latest"] == {
        "total": "11800.00", "before_gst": "10000.00", "goods": "8000.00", "overhead": "400.00",
        "finance": "261.60", "portal": "118.00", "cost": "8779.60", "margin": "1220.40",
        "margin_percent": "12.20",
    }  # fmt: skip
    assert body["at_floor"]["total"] == "10620.00"
    assert boss.get("/api/cost-settings").json()["portal_maximum"] == "1000.00"


def test_blank_costs_are_never_counted_as_zero(ready, boss):
    bid, line = ready
    boss.put("/api/cost-settings", json=SETTINGS)
    body = costs(boss, bid, line, freight=None).json()
    assert body["at_floor"] is None
    assert body["missing"] == ["Item 1: freight cost"]
    no_terms = costs(boss, bid, line, bid_terms={"emd_paid": None, "epbg_percent": None}).json()
    assert "ePBG % for this bid" in no_terms["missing"]
    assert costs(boss, bid, line, floor_rate="1300").status_code == 422


@pytest.mark.parametrize(("rate", "portal"), [("50", "0.00"), ("1180", "118.00"), ("20000", "1000.00")])
def test_portal_charge_has_a_free_limit_and_a_maximum(ready, staff, boss, rate, portal):
    bid, line = ready
    boss.put("/api/cost-settings", json=SETTINGS)
    propose(staff, bid, line, rate)
    assert costs(boss, bid, line).json()["at_latest"]["portal"] == portal


def test_rates_wait_for_the_catalogue_and_cover_every_item(staff, make_bid, ready):
    early = make_bid("PREPARING")
    line = add_line(staff, early)
    assert propose(staff, early, line).status_code == 409
    bid, line = ready
    assert propose(staff, bid, {"id": line["id"] + 999}).status_code == 409
    assert propose(staff, bid, line, "0").status_code == 422
    assert propose(staff, bid, line, "10.555").status_code == 422
    body = propose(staff, bid, line, "2000.10").json()
    assert body["versions"][0]["total"] == "20001.00"
    assert body["above_estimate"] is True


def test_approval_inside_the_limits_makes_the_bid_ready(ready, staff, boss, db):
    bid, line = ready
    version = propose(staff, bid, line).json()["versions"][0]
    assert decide(boss, bid, version).status_code == 409  # not at the rate step yet
    send(staff, bid)
    assert "waiting for your approval" in db.query(Notification).one().message
    unset = decide(boss, bid, version)
    assert unset.status_code == 409 and "lowest and highest" in unset.json()["detail"]
    costs(boss, bid, line)
    assert decide(staff, bid, version).status_code == 403
    body = decide(boss, bid, version).json()
    assert body["approved"] is True and body["versions"][0]["decided_by"] == "manager"
    db.expire_all()
    assert db.get(Bid, bid.id).status == "READY_TO_SUBMIT"
    assert costs(boss, bid, line).status_code == 409
    assert propose(staff, bid, line).status_code == 409


@pytest.mark.parametrize("rate", ["1000", "1400"])
def test_outside_the_limits_needs_a_reason(ready, staff, boss, db, rate):
    bid, line = ready
    version = propose(staff, bid, line, rate).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    assert decide(boss, bid, version).status_code == 409
    assert decide(boss, bid, version, override_reason="  ").status_code == 409
    assert decide(boss, bid, version, override_reason="Key customer").status_code == 200
    event = db.query(AuditEvent).filter_by(action="rate.override").one()
    assert event.is_commercial and event.reason == "Key customer"


def test_rejecting_asks_for_new_rates_and_old_versions_cannot_be_approved(ready, staff, boss, db):
    bid, line = ready
    first = propose(staff, bid, line).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    assert decide(boss, bid, first, "reject", reason="").status_code == 422
    body = decide(boss, bid, first, "reject", reason="Please recheck freight").json()
    assert body["versions"][0]["decision_note"] == "Please recheck freight"
    second = propose(staff, bid, line, "1200", note="Freight fixed").json()["versions"]
    assert [v["version_no"] for v in second] == [2, 1]
    assert decide(boss, bid, first).status_code == 409
    assert decide(boss, bid, second[0]).status_code == 200


def test_changed_items_need_new_rates(ready, staff, boss):
    bid, line = ready
    version = propose(staff, bid, line).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    item = staff.get(f"/api/bids/{bid.id}/lines").json()["lines"][0]["item"]
    assert confirm(staff, line, item, quantity="12").status_code == 200
    staff.post(f"/api/bids/{bid.id}/catalogue/complete")
    assert staff.get(f"/api/bids/{bid.id}/rates").json()["outdated"] is True
    assert decide(boss, bid, version).status_code == 409


def test_sent_back_rate_can_be_approved_again(ready, staff, boss):
    bid, line = ready
    version = propose(staff, bid, line).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    decide(boss, bid, version)
    back = {"action": "send_back", "from_status": "READY_TO_SUBMIT", "reason": "Check once more"}
    assert boss.post(f"/api/bids/{bid.id}/transition", json=back).status_code == 200
    assert staff.get(f"/api/bids/{bid.id}/rates").json()["approved"] is False
    assert decide(boss, bid, version).json()["approved"] is True


def test_unfinished_documents_stop_the_approval(ready, staff, boss, db):
    bid, line = ready
    version = propose(staff, bid, line).json()["versions"][0]
    send(staff, bid)
    costs(boss, bid, line)
    db.get(Bid, bid.id).documents_ready_at = None
    db.commit()
    refused = decide(boss, bid, version)
    assert refused.status_code == 409 and "documents" in refused.json()["detail"]
    assert staff.get(f"/api/bids/{bid.id}/rates").json()["versions"][0]["decision"] is None


def test_auction_sheet_stops_at_the_lowest_rate(ready, staff, boss):
    bid, line = ready
    url = f"/api/bids/{bid.id}/auction?step=500"
    assert "Proposed rates for every item" in boss.get(url).json()["missing"]
    boss.put("/api/cost-settings", json=SETTINGS)
    propose(staff, bid, line)
    costs(boss, bid, line)
    steps = boss.get(url).json()["steps"]
    assert [s["total"] for s in steps] == ["11800.00", "11300.00", "10800.00", "10620.00"]
    assert [s["is_minimum"] for s in steps] == [False, False, False, True]
    assert steps[0]["margin"] == "1220.40"
    margins = [Decimal(s["margin"]) for s in steps]
    assert margins == sorted(margins, reverse=True)
    assert boss.get(f"/api/bids/{bid.id}/auction?step=0").status_code == 422
    assert staff.get(url).status_code == 403


def past(day, l1, **changes):
    return {
        "item_name": "Revolving Chairs", "quantity": "12", "our_rate": "1100", "l1_rate": str(l1),
        "decided_on": (utcnow().date() - timedelta(days=day)).isoformat(),
    } | changes  # fmt: skip


def test_past_prices_suggest_a_range_only_with_enough_results(ready, staff):
    _, line = ready
    for day, l1 in enumerate((1000, 1010, 1020, 1030)):
        assert staff.post("/api/past-prices", json=past(day, l1)).status_code == 204
    for ignored in (
        past(1, 10, quantity="5000"),
        past(2000, 10),
        past(1, 10, item_name="Steel Table"),
        past(1, None, l1_rate=None),
    ):
        assert staff.post("/api/past-prices", json=ignored).status_code == 204
    few = staff.get(f"/api/lines/{line['id']}/past-prices").json()
    assert (few["samples"], few["needed"], few["low"]) == (4, 5, None)
    assert len(few["items"]) == 5  # the one without an L1 rate is shown but not counted
    staff.post("/api/past-prices", json=past(5, 1040))
    enough = staff.get(f"/api/lines/{line['id']}/past-prices").json()
    assert (enough["low"], enough["middle"], enough["high"]) == ("1010.00", "1020.00", "1030.00")
    assert enough["items"][0]["gap_percent"] == "10.00"


def test_past_prices_import_skips_what_is_already_here(staff):
    rows = (
        ["Item", "Quantity", "Our rate", "L1 rate", "Date", "State"],
        ["Chair", 10, 1000, 950.5, "01-06-2026", "Gujarat"],
        ["Chair", 10, None, None, "01-06-2026", None],
        ["Chair", "ten", 5, 5, "01-06-2026", None],
        ["Chair", 10, 5, 5, "01-06-2126", None],
    )
    first = staff.post("/api/past-prices/import", files=sheet(*rows)).json()
    assert (first["created"], first["failed"]) == (1, 3)
    assert staff.post("/api/past-prices/import", files=sheet(*rows)).json()["unchanged"] == 1
    page = staff.get("/api/past-prices?q=gujarat").json()
    assert page["total"] == 1
    assert (page["items"][0]["l1_rate"], page["items"][0]["decided_on"]) == ("950.50", "2026-06-01")
    assert staff.post("/api/past-prices/import", files=sheet(["Item"], ["x"])).status_code == 400
    assert staff.delete(f"/api/past-prices/{page['items'][0]['id']}").status_code == 204


def test_same_papers_can_be_confirmed_again_after_a_send_back(staff, make_bid, db):
    from tests.test_documents import add, fill, need
    from tests.test_documents import confirm as attach

    bid = make_bid("PREPARING")
    doc = add(staff)
    fill(staff, doc, no_expiry=True)
    staff.post(f"/api/documents/{doc['id']}/verify", json={"verified": True, "version_no": 1})
    attach(staff, need(staff, bid, "ISO", "iso"), doc)
    url = f"/api/bids/{bid.id}/packages"
    assert staff.post(url).json()["ready"] is True
    assert staff.post(url).status_code == 409
    db.expire_all()
    db.get(Bid, bid.id).documents_ready_at = None
    db.commit()
    assert staff.get(url).json()["ready"] is False
    again = staff.post(url).json()
    assert again["ready"] is True and len(again["items"]) == 1


def test_no_cost_or_limit_ever_reaches_an_executive(ready, staff, boss, login, admin, db):
    """Every number and word below is commercial. None may appear in anything an executive can open."""
    bid, line = ready
    boss.put("/api/cost-settings", json=SETTINGS | {"overhead_percent": "7.123"})
    item = staff.get("/api/catalogue").json()["items"][0]
    boss.put(f"/api/catalogue/{item['id']}/cost", json={"purchase": "4321.09"})
    costs(boss, bid, line, purchase="4321.09", floor_rate="1777.77", ceiling_rate="1888.88")
    version = propose(staff, bid, line, "1500").json()["versions"][0]
    send(staff, bid)
    refused = decide(boss, bid, version, override_reason="SECRETREASON")
    assert refused.status_code == 200, refused.text

    paths = [
        f"bids/{bid.id}", f"bids/{bid.id}/lines", f"bids/{bid.id}/rates", f"bids/{bid.id}/packages",
        f"bids/{bid.id}/activity", f"bids/{bid.id}/requirements", f"bids/{bid.id}/source-details",
        f"bids/{bid.id}/flow", "work", "home",
        "bids", "catalogue", "past-prices", "notifications", "alerts/preferences", "reports",
        "reports/tenders.csv", "requirements", "requirements/missing-summary",
        "catalogue-template.csv", "deadlines", "reports/results",
        "submissions?stage=ready",
        f"bids/{bid.id}/submission", f"bids/{bid.id}/result",
        f"lines/{line['id']}/suggestions", f"lines/{line['id']}/past-prices",
        f"lines/{line['id']}/compare/{item['id']}",
    ]  # fmt: skip
    secrets = ("4321", "1777.77", "1888.88", "7.123", "SECRETREASON", "floor", "ceiling", "margin",
               "override",
               "lowest rate", '"purchase"', "purchase price", "cost_")  # fmt: skip
    for path in paths:
        response = staff.get(f"/api/{path}")
        assert response.status_code == 200, path
        for secret in secrets:
            assert secret not in response.text.casefold() + response.text, (path, secret)
    for n in db.query(Notification).all():
        assert not any(s in n.message for s in secrets)
    # The same history does show the override to the manager.
    assert "SECRETREASON" in json.dumps(boss.get(f"/api/bids/{bid.id}/activity").json())

    for client in (staff, login(admin)):
        hidden = ("cost-settings", "catalogue-costs", f"bids/{bid.id}/costs", f"bids/{bid.id}/auction?step=1")
        for path in hidden:
            assert client.get(f"/api/{path}").status_code == 403, path
    assert staff.put("/api/cost-settings", json=SETTINGS).status_code == 403
    assert staff.put(f"/api/catalogue/{item['id']}/cost", json={"purchase": "1"}).status_code == 403
    assert costs(staff, bid, line).status_code == 403


def test_uploaded_pdf_is_not_a_price_list(staff):
    files = [("files", ("a.pdf", make_pdf("x")))]
    assert staff.post("/api/past-prices/import", files=files).status_code == 400
