"""The short way: one press to accept, what the app does by itself, and what a bid needs next."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app import flow, jobs
from app.db import utcnow
from app.details import APIFY, PDF
from app.models import (
    AuditEvent,
    Bid,
    BidLine,
    BidLineCost,
    BidSourceDetails,
    CatalogueItem,
    Job,
    Notification,
)
from app.scoring import rupees
from tests.test_catalogue import add_item, add_line, confirm
from tests.test_documents import add, fill, form, need
from tests.test_documents import confirm as attach
from tests.test_pricing import costs, propose

SOON = utcnow() + timedelta(days=9)
BOQ = [
    {
        "title": "Office chair",
        "quantity": "10",
        "unit": "Nos",
        "specs": [{"name": "Colour", "value": "Black"}],
    },
    {"title": "Steel almirah", "quantity": "1,200", "unit": "Nos", "specs": []},
]


@pytest.fixture
def staff(login, executive):
    return login(executive)


@pytest.fixture
def boss(login, manager):
    return login(manager)


@pytest.fixture
def read(db, company):
    """As if the bid's PDF was read."""

    def save(bid, source=PDF, **data):
        db.add(BidSourceDetails(bid_id=bid.id, company_id=company.id, source=source, data=data))
        db.commit()

    return save


@pytest.fixture
def due_now(db, run_jobs):
    """Runs what was put off for a few seconds."""

    def run():
        db.execute(update(Job).where(Job.status == "queued").values(run_at=utcnow()))
        db.commit()
        run_jobs()
        db.expire_all()

    return run


def next_of(client, bid):
    return client.get(f"/api/bids/{bid.id}/flow").json()["next"]


def step(client, bid, key):
    return next(s for s in client.get(f"/api/bids/{bid.id}/flow").json()["steps"] if s["key"] == key)


# --- accept -------------------------------------------------------------------------------------------


def test_a_manager_accepts_and_approves_in_one_press(db, boss, manager, make_user, make_bid, read):
    other = make_user("manager", email="second@example.com")
    bid = make_bid("NEW", closes_at=SOON, title="Chairs")
    read(bid, boq=BOQ)
    assert next_of(boss, bid)["action"] == "accept"
    body = boss.post(f"/api/bids/{bid.id}/accept", json={}).json()
    assert body["status"] == "PREPARING" and body["owner"]["id"] == manager.id
    # Every step is in the history, as if each had been pressed.
    made = db.scalars(select(AuditEvent.action).where(AuditEvent.bid_id == bid.id).order_by(AuditEvent.id))
    assert [a for a in made if a.startswith("bid.")][-3:] == [
        "bid.shortlist", "bid.request_decision", "bid.approve_go"
    ]  # fmt: skip
    # Nobody is asked for an approval that was already given.
    assert db.scalar(select(Notification.id).where(Notification.user_id == other.id)) is None
    lines = boss.get(f"/api/bids/{bid.id}/lines").json()
    assert [(ln["title"], Decimal(ln["quantity"])) for ln in lines["lines"]] == [
        ("Office chair", 10), ("Steel almirah", 1200)
    ]  # fmt: skip
    assert boss.post(f"/api/bids/{bid.id}/accept", json={}).status_code == 409


def test_an_executive_accepts_and_the_manager_is_asked(db, staff, boss, manager, make_bid):
    bid = make_bid("NEW", closes_at=SOON)
    assert staff.post(f"/api/bids/{bid.id}/accept", json={}).json()["status"] == "GO_PENDING"
    message = db.scalar(select(Notification.message).where(Notification.user_id == manager.id))
    assert "waiting for your approval" in message
    assert staff.post(f"/api/bids/{bid.id}/accept", json={}).status_code == 409  # not theirs to approve
    assert next_of(boss, bid)["title"] == "Approve this bid"
    assert boss.post(f"/api/bids/{bid.id}/accept", json={"note": "Good"}).json()["status"] == "PREPARING"


def test_an_admin_alone_cannot_accept_and_sees_no_button(login, admin, make_bid):
    client, bid = login(admin), make_bid("NEW", closes_at=SOON)
    assert client.post(f"/api/bids/{bid.id}/accept", json={}).status_code == 403
    assert next_of(client, bid) is None


def test_a_closed_bid_cannot_be_accepted(staff, make_bid):
    bid = make_bid("NEW", closes_at=utcnow() - timedelta(hours=1))
    assert staff.post(f"/api/bids/{bid.id}/accept", json={}).status_code == 409
    assert next_of(staff, bid) is None


def test_many_bids_are_accepted_at_once(boss, make_bid):
    good, late = make_bid("NEW", closes_at=SOON), make_bid("NEW", closes_at=utcnow() - timedelta(hours=1))
    done = boss.post("/api/bids/bulk", json={"bid_ids": [good.id, late.id], "action": "accept"}).json()
    assert done["done"] == 1 and late.bid_number in done["skipped"][0]


# --- what the app does by itself ------------------------------------------------------------------------


def test_items_are_filled_once_and_only_from_a_read_pdf(db, staff, make_bid, read):
    plain, waiting = make_bid("PREPARING", title="Towels", quantity=5), make_bid("PREPARING", title="Beds")
    new = make_bid("NEW", title="Not ours yet")
    read(plain)
    read(new, boq=BOQ)
    assert flow.fill_all_items(db) == 1  # the second one's PDF is still to come
    line = db.scalar(select(BidLine).where(BidLine.bid_id == plain.id))
    assert (line.title, line.quantity, line.source) == ("Towels", 5, "manual")
    assert db.scalar(select(BidLine.id).where(BidLine.bid_id.in_([waiting.id, new.id]))) is None
    # Emptied by a person: the app does not fill it again.
    assert staff.delete(f"/api/lines/{line.id}").status_code == 200
    assert flow.fill_all_items(db) == 0


FETCHED = [{"title": "Office chair", "quantity": "10", "unit": "Nos"}, {"title": "Almirah", "quantity": "3"}]


def shown(client, bid):
    return client.get(f"/api/bids/{bid.id}/lines").json()


def test_items_come_from_fetch_bids_when_there_is_no_pdf(db, staff, make_bid, read):
    link = "https://bidplus.gem.gov.in/showbidDocument/1"
    listed = make_bid("PREPARING", title="Office chair,Almirah", quantity=13)
    one = make_bid("PREPARING", title="Cotton Towel", quantity=40)
    several = make_bid("PREPARING", title="Cotton Towel,Duster", quantity=40)
    failed = make_bid("PREPARING", title="Chairs for the office", bid_type="boq")
    unread = make_bid("PREPARING", title="Bed sheet", quantity=2)
    read(listed, APIFY, items="Office chair,Almirah", boq=FETCHED, document_url=link)
    read(one, APIFY, items="Cotton Towel", boq=[], document_read=True)
    read(several, APIFY, items="Cotton Towel,Duster", boq=[], document_read=True)
    read(failed, APIFY, items="Chairs for the office", boq_error="No table")
    read(unread, APIFY, items="Bed sheet", document_read=False)
    assert flow.fill_all_items(db) == 2
    body = shown(staff, listed)
    assert [(ln["title"], Decimal(ln["quantity"]), ln["source"]) for ln in body["lines"]] == [
        ("Office chair", 10, "apify"), ("Almirah", 3, "apify")
    ]  # fmt: skip
    # The specifications are only in the PDF, so the page says where it is.
    assert (body["unread_pdf"], body["warnings"]) == (link, [])
    assert [ln["title"] for ln in shown(staff, one)["lines"]] == ["Cotton Towel"]
    # How many of each is not known, so nothing is made up. The app asks for the PDF.
    for bid in (several, failed, unread):
        assert shown(staff, bid)["lines"] == []
        assert next_of(staff, bid)["title"] == "Add the bid PDF"


def test_the_pdf_takes_the_place_of_the_fetched_items(db, staff, make_bid, read):
    bids = [make_bid("PREPARING", title="Office chair,Almirah") for _ in range(2)]
    for bid in bids:
        read(bid, APIFY, boq=FETCHED)
    assert flow.fill_all_items(db) == 2
    fresh, touched = bids
    line = shown(staff, touched)["lines"][1]
    changed = {"title": "Steel almirah, grey", "quantity": "4", "unit": "Nos", "specs": []}
    assert staff.put(f"/api/lines/{line['id']}", json=changed).status_code == 200
    for bid in bids:
        read(bid, boq=BOQ)
    assert flow.fill_all_items(db) == 1
    db.expire_all()
    body = shown(staff, fresh)
    assert [(ln["title"], ln["source"]) for ln in body["lines"]] == [
        ("Office chair", "pdf"), ("Steel almirah", "pdf")
    ]  # fmt: skip
    assert body["lines"][0]["specs"] == [{"name": "Colour", "value": "Black"}]
    assert (body["unread_pdf"], body["warnings"]) == (None, [])
    # What a person changed stays, and the page says that the PDF has more.
    body = shown(staff, touched)
    assert [ln["title"] for ln in body["lines"]] == ["Office chair", "Steel almirah, grey"]
    assert "specifications that are not shown here" in body["warnings"][0]
    assert flow.fill_all_items(db) == 0


def test_a_managers_costs_are_not_lost_when_the_pdf_is_read(db, boss, make_bid, read):
    bid = make_bid("PREPARING", title="Office chair,Almirah")
    read(bid, APIFY, boq=FETCHED)
    flow.fill_all_items(db)
    line = shown(boss, bid)["lines"][0]["id"]
    db.add(BidLineCost(line_id=line, company_id=bid.company_id, purchase=Decimal(900)))
    db.commit()
    read(bid, boq=BOQ)
    assert flow.fill_all_items(db) == 0
    assert shown(boss, bid)["lines"][0]["id"] == line


def test_the_last_paper_starts_the_package(db, staff, make_bid, due_now):
    bid = make_bid("PREPARING")
    iso, pan = need(staff, bid, "ISO", "iso"), need(staff, bid, "PAN", "pan")
    attach(staff, iso, add(staff))
    assert db.scalar(select(Job.id).where(Job.kind == "finish_papers")) is None
    staff.put(
        f"/api/requirements/{pan['id']}",
        json={"name": "PAN", "doc_type": "pan", "not_needed_reason": "Given"},
    )
    assert "being put together" in next_of(staff, bid)["title"]
    due_now()
    packages = staff.get(f"/api/bids/{bid.id}/packages").json()
    assert packages["ready"] is True and packages["items"][0]["version_no"] == 1
    assert step(staff, bid, "papers")["state"] == "done"


def test_the_package_waits_when_a_paper_was_opened_again(db, staff, make_bid, due_now):
    bid = make_bid("PREPARING")
    attach(staff, need(staff, bid, "ISO", "iso"), add(staff))
    need(staff, bid, "PAN", "pan")
    due_now()
    assert db.scalars(select(Job.status).where(Job.kind == "finish_papers")).all() == ["succeeded"]
    assert staff.get(f"/api/bids/{bid.id}/packages").json()["items"] == []


def test_a_bid_that_was_sent_back_asks_a_person_again(db, staff, boss, make_bid, due_now):
    bid = make_bid("PREPARING", closes_at=SOON, title="Chair")
    attach(staff, need(staff, bid, "ISO", "iso"), add(staff))
    line = add_line(staff, bid, specs=[])
    assert confirm(staff, line, add_item(staff)).json()["ready"] is True  # the last product completes it
    due_now()
    assert propose(staff, bid, line, send=True).status_code == 201
    back = {"action": "send_back", "from_status": "RATE_PENDING", "reason": "Look again"}
    assert boss.post(f"/api/bids/{bid.id}/transition", json=back).status_code == 200
    due_now()
    flow.fill_all_items(db)
    db.expire_all()
    seen = db.get(Bid, bid.id)
    assert seen.documents_ready_at is None and seen.catalogue_ready_at is None
    asked = next_of(staff, bid)
    assert (asked["title"], asked["action"]) == ("Are the papers still right?", "papers")
    staff.post(f"/api/bids/{bid.id}/packages")
    asked = next_of(staff, bid)
    assert (asked["title"], asked["action"]) == ("Is the list of items right?", "products")


def test_a_list_that_does_not_add_up_is_not_completed_by_itself(staff, make_bid):
    bid = make_bid("PREPARING", quantity=50)
    line = add_line(staff, bid, specs=[])
    assert confirm(staff, line, add_item(staff)).json()["ready"] is False
    need(staff, bid, "ISO", "iso")
    assert staff.post(f"/api/bids/{bid.id}/catalogue/complete").json()["ready"] is True


def test_the_job_leaves_a_bid_alone_that_is_over(db, staff, executive, make_bid):
    bid = make_bid("REJECTED")
    attach(staff, need(staff, bid, "ISO", "iso"), add(staff))
    assert db.scalar(select(Job.id).where(Job.kind == "finish_papers")) is None
    jobs.enqueue(db, "finish_papers", {"bid_id": bid.id, "user_id": executive.id})
    db.commit()
    flow.finish_papers_job(db, {"bid_id": bid.id, "user_id": executive.id}, 1, False)
    assert staff.get(f"/api/bids/{bid.id}/packages").json()["items"] == []


# --- one press for many papers ----------------------------------------------------------------------------


def test_all_seen_papers_are_confirmed_with_one_press(db, staff, make_bid, due_now):
    bid = make_bid("PREPARING", title="Chairs")
    fill(staff, add(staff), no_expiry=True)
    pan = staff.post("/api/documents", files=form("PAN card.pdf", b"%PDF-1.4"))
    assert pan.status_code in (201, 400)
    need(staff, bid, "ISO", "iso")
    need(staff, bid, "OEM authorisation", "oem_authorisation")
    oem = add(staff, "Sofa OEM authorisation.pdf", "OEM")
    fill(staff, oem, doc_type="oem_authorisation")
    rows = {r["doc_type"]: r for r in staff.get(f"/api/bids/{bid.id}/requirements").json()}
    assert rows["iso"]["sure"] is True
    assert rows["oem_authorisation"]["sure"] is False  # it names another product
    seen = [
        {"requirement_id": r["id"], "document_id": r["suggestion"]["id"], "version_no": 1}
        for r in rows.values()
    ]
    url = f"/api/bids/{bid.id}/requirements/confirm"
    stale = staff.post(url, json={"items": [seen[0], seen[1] | {"version_no": 2}]})
    assert stale.status_code == 409
    states = {r["status"] for r in staff.get(f"/api/bids/{bid.id}/requirements").json()}
    assert states == {"confirm"}  # all or nothing
    done = staff.post(url, json={"items": seen})
    assert {r["status"] for r in done.json()} == {"available"}
    due_now()
    assert staff.get(f"/api/bids/{bid.id}/packages").json()["ready"] is True


def test_an_expired_paper_is_never_ticked_for_a_person(staff, make_bid):
    bid = make_bid("PREPARING")
    fill(staff, add(staff), expires_on=(utcnow() - timedelta(days=3)).date().isoformat())
    assert need(staff, bid, "ISO", "iso")["sure"] is False


# --- "we supply it as asked" ------------------------------------------------------------------------------


def test_items_supplied_as_asked_become_our_products(db, staff, make_bid):
    bid = make_bid("PREPARING")
    first = add_line(staff, bid)
    second = add_line(staff, bid, title="Bench", specs=[])
    url = f"/api/bids/{bid.id}/lines/as-asked"
    body = staff.post(
        url, json={"lines": [{"line_id": first["id"], "quantity": "10", "gst_percent": "18"}]}
    ).json()
    line = body["lines"][0]
    assert line["state"] == "confirmed" and line["gst_percent"] == "18.00"
    assert {c["result"] for c in line["comparison"]} == {"meets"} and line["item"]["code"] == "P-0001"
    assert body["ready"] is False
    body = staff.post(url, json={"lines": [{"line_id": second["id"], "quantity": "4"}]}).json()
    assert body["ready"] is True

    # The next bid for the same thing finds it, and uses the same product.
    again = make_bid("PREPARING")
    line = add_line(staff, again)
    found = staff.get(f"/api/lines/{line['id']}/suggestions").json()
    assert found[0]["item"]["code"] == "P-0001"
    staff.post(
        f"/api/bids/{again.id}/lines/as-asked", json={"lines": [{"line_id": line["id"], "quantity": "1"}]}
    )
    assert len(db.scalars(select(CatalogueItem.id)).all()) == 2


def test_a_named_brand_needs_a_real_product(staff, make_bid):
    bid = make_bid("PREPARING")
    line = add_line(staff, bid, specs=[{"name": "Brand", "value": "Godrej"}])
    refused = staff.post(
        f"/api/bids/{bid.id}/lines/as-asked", json={"lines": [{"line_id": line["id"], "quantity": "1"}]}
    )
    assert refused.status_code == 409 and "Godrej" in refused.json()["detail"]


# --- the price --------------------------------------------------------------------------------------------


@pytest.fixture
def ready(staff, make_bid):
    bid = make_bid("PREPARING", documents_ready_at=utcnow(), closes_at=SOON, title="Chair")
    line = add_line(staff, bid)
    assert confirm(staff, line, add_item(staff)).json()["ready"] is True
    return bid, line


def test_a_price_is_saved_and_sent_with_one_press(db, staff, boss, manager, ready):
    bid, line = ready
    assert next_of(staff, bid)["title"] != "Enter our price"  # no papers are listed yet
    propose(staff, bid, line, send=True)
    db.expire_all()
    assert db.get(Bid, bid.id).status == "RATE_PENDING"
    told = db.scalars(select(Notification.message).where(Notification.user_id == manager.id)).all()
    assert len(told) == 1 and "the price is waiting" in told[0]


def test_a_manager_approves_without_sending_it_to_himself(db, staff, boss, ready):
    bid, line = ready
    costs(boss, bid, line)
    version = propose(boss, bid, line).json()["versions"][0]
    done = boss.post(f"/api/bids/{bid.id}/rates/{version['id']}/approve", json={})
    assert done.status_code == 200, done.text
    db.expire_all()
    assert db.get(Bid, bid.id).status == "READY_TO_SUBMIT"


def test_a_price_does_not_skip_the_papers(db, staff, boss, ready):
    bid, line = ready
    db.get(Bid, bid.id).documents_ready_at = None
    db.commit()
    costs(boss, bid, line)
    version = propose(boss, bid, line, send=True).json()["versions"][0]
    refused = boss.post(f"/api/bids/{bid.id}/rates/{version['id']}/approve", json={})
    assert refused.status_code == 409 and "documents" in refused.json()["detail"]
    db.expire_all()
    assert db.get(Bid, bid.id).status == "PREPARING"


# --- what is next -----------------------------------------------------------------------------------------


def test_the_next_step_leads_through_the_whole_bid(db, staff, boss, make_bid, read, due_now):
    bid = make_bid("NEW", closes_at=SOON, title="Office chair", quantity=1210)
    staff.post(f"/api/bids/{bid.id}/accept", json={})
    assert next_of(staff, bid)["tab"] == "documents"  # the PDF
    read(bid, boq=BOQ)
    flow.fill_all_items(db)
    assert next_of(staff, bid)["title"] == "Say which papers the buyer wants"
    iso = need(staff, bid, "ISO", "iso")
    assert next_of(staff, bid)["title"] == "Add 1 missing paper"
    paper = add(staff)
    assert next_of(staff, bid)["title"] == "Check 1 paper we found for you"
    attach(staff, iso, paper)
    due_now()
    assert next_of(staff, bid)["title"] == "Choose our product for 2 items"
    lines = staff.get(f"/api/bids/{bid.id}/lines").json()["lines"]
    given = [{"line_id": ln["id"], "quantity": ln["quantity"]} for ln in lines]
    staff.post(f"/api/bids/{bid.id}/lines/as-asked", json={"lines": given})
    waiting = next_of(staff, bid)
    assert waiting["waiting"] == "manager" and waiting["button"] is None

    boss.post(f"/api/bids/{bid.id}/accept", json={})
    assert next_of(staff, bid)["title"] == "Enter our price"
    rates = [{"line_id": ln["id"], "rate": "100"} for ln in lines]
    staff.post(f"/api/bids/{bid.id}/rates", json={"rates": rates})
    assert next_of(staff, bid)["action"] == "request_rate"
    assert next_of(boss, bid)["title"] == "Approve the price"
    move = {"action": "request_rate", "from_status": "PREPARING"}
    assert staff.post(f"/api/bids/{bid.id}/transition", json=move).status_code == 200
    assert next_of(staff, bid)["waiting"] == "manager" and step(staff, bid, "price")["state"] == "wait"
    db.get(Bid, bid.id).status, db.get(Bid, bid.id).rate_approved_at = "READY_TO_SUBMIT", utcnow()
    db.commit()
    assert next_of(staff, bid)["tab"] == "submit"
    assert [s["state"] for s in staff.get(f"/api/bids/{bid.id}/flow").json()["steps"]] == [
        "done", "done", "done", "now", "later"
    ]  # fmt: skip
    db.get(Bid, bid.id).status = "SUBMITTED"
    db.commit()
    assert next_of(staff, bid)["waiting"] == "buyer"


def test_work_lists_what_we_do_and_home_what_is_open(db, staff, boss, make_bid, make_user, login):
    late = make_bid("PREPARING", closes_at=SOON)
    first = make_bid("SHORTLISTED", closes_at=SOON - timedelta(days=2))
    make_bid("NEW", closes_at=SOON)
    make_bid("LOST")
    work = staff.get("/api/work").json()
    assert [i["bid"]["id"] for i in work["items"]] == [first.id, late.id] and work["total"] == 2
    assert all(i["next"]["title"] for i in work["items"])
    home = staff.get("/api/home").json()
    assert (home["in_work"], home["with_buyer"], home["won"]) == (2, 0, 0)
    assert "Add your keywords" in [t["title"] for t in home["tasks"]]
    fill(staff, add(staff), expires_on=(utcnow() - timedelta(days=3)).date().isoformat())
    tasks = {t["title"]: t["link"] for t in staff.get("/api/home").json()["tasks"]}
    assert tasks["1 company paper has expired"] == "/documents?show=expired"
    admin = login(make_user("admin"))
    assert [t["title"] for t in admin.get("/api/home").json()["tasks"]] == ["Add your letterhead"]


def test_a_bid_that_closed_with_an_approved_price_is_asked_about_for_a_while(db, staff, make_bid):
    closed = make_bid("MISSED", closes_at=utcnow() - timedelta(days=2))
    old = make_bid("MISSED", closes_at=utcnow() - timedelta(days=40))
    make_bid("MISSED", closes_at=utcnow() - timedelta(days=2))  # no price, so it was not submitted
    closed.rate_approved_at = old.rate_approved_at = utcnow() - timedelta(days=3)
    db.commit()
    (item,) = staff.get("/api/work").json()["items"]
    assert item["bid"]["id"] == closed.id and item["next"]["title"] == "Did you submit this bid in time?"


def test_rupees_are_grouped_the_indian_way():
    amounts = ("999", "1000", "1700000", "123456789.50", "75000.00")
    assert [rupees(Decimal(a)) for a in amounts] == [
        "₹999", "₹1,000", "₹17,00,000", "₹12,34,56,789.50", "₹75,000"
    ]  # fmt: skip
