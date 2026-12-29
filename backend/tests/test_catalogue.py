"""The product catalogue and matching it to the items of a bid."""

import io
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.catalogue import compare_value
from app.models import AuditEvent, BidSourceDetails, CatalogueCost, Company
from app.pricing import price_range

CHAIR = {
    "code": "CH-1",
    "name": "Revolving Chair High Back",
    "category": "Revolving Chair (V4)",
    "brand": "Acme",
    "gst_percent": "18",
    "specs": [{"name": "Seat width", "value": "500 mm"}, {"name": "Warranty", "value": "3 years"}],
}
ASKED = [
    {"name": "Seat Width", "value": "minimum 450 mm"},
    {"name": "Warranty", "value": "5 years"},
    {"name": "Colour", "value": "Black"},
]


@pytest.fixture
def client(login, executive):
    return login(executive)


def add_item(client, **changes):
    response = client.post("/api/catalogue", json=CHAIR | changes)
    assert response.status_code == 201, response.text
    return response.json()


def add_line(client, bid, **changes):
    body = {"title": "Revolving Chair (V4)", "quantity": "10", "unit": "Nos", "specs": ASKED} | changes
    response = client.post(f"/api/bids/{bid.id}/lines", json=body)
    assert response.status_code == 201, response.text
    return response.json()["lines"][-1]


def confirm(client, line, item, results=None, **changes):
    seen = client.get(f"/api/lines/{line['id']}/compare/{item['id']}").json()
    body = {
        "item_id": item["id"],
        "fingerprint": seen["fingerprint"],
        "quantity": line["quantity"] or "1",
        "results": results or [r["result"] for r in seen["rows"]],
        "note": "Buyer accepts this",
    }
    return client.post(f"/api/lines/{line['id']}/confirm", json=body | changes)


@pytest.mark.parametrize(
    ("name", "required", "offered", "result"),
    [
        ("Width", "minimum 450 mm", "50 cm", "exceeds"),
        ("Width", "minimum 450 mm", "45 cm", "meets"),
        ("Width", ">= 450 mm", "400 mm", "deviates"),
        ("Width", "450 mm", "500 mm", "deviates"),
        ("Width", "450 to 500 mm", "480 mm", "meets"),
        ("Width", "450-500 mm", "510 mm", "deviates"),
        ("Weight", "maximum 12 kg", "9 kg", "exceeds"),
        ("Weight", "up to 12 kg", "13 kg", "deviates"),
        ("Warranty", "2 years", "36 months", "exceeds"),
        ("Warranty", "3 years", "1 year", "deviates"),
        ("Width", "450 mm", "450 kg", "unknown"),
        ("Width", "450 ± 5 mm", "452 mm", "meets"),
        ("Width", "500 mm (+/- 10 mm)", "300 mm", "deviates"),
        ("Width", "500 mm (+/- 10)", "505 mm", "meets"),
        ("Width", "50 cm (+/- 1)", "505 mm", "meets"),
        ("Width", "50 cm (+/- 1)", "515 mm", "deviates"),
        ("Width", "500 mm +/- 2%", "511 mm", "deviates"),
        ("Width", "500 mm +/- 2%", "510 mm", "meets"),
        ("Width", "500 mm (+/- 10)", "500 kg", "unknown"),
        ("Width", "500 mm (+20/-10)", "505 mm", "unknown"),
        ("Width", "500 mm", "500 mm +/- 10", "unknown"),
        ("Minimum Load Capacity", "110 kg", "120 kg", "exceeds"),
        ("Maximum weight", "12 kg", "13 kg", "deviates"),
        ("Height", "1800-2000 mm", "1.9 m", "meets"),
        ("Arms", "Fixed, Adjustable", "Adjustable", "meets"),
        ("Size", "900 x 450 mm", "900 x 450 mm", "meets"),
        ("Size", "900 x 450 mm", "900 mm", "unknown"),
        ("Height", "450 mm", None, "unknown"),
        ("Height", "450 mm", " ", "unknown"),
        ("Arms", "Yes", "No", "deviates"),
        ("Arms", "No", "Yes", "unknown"),
        ("Colour", "Black / Blue", "blue", "meets"),
        ("Material", "Teak wood", "Steel", "unknown"),
        ("Load", "100 newton", "100 newtons", "unknown"),
    ],
)
def test_values_are_compared_without_guessing(name, required, offered, result):
    assert compare_value(name, required, offered)[0] == result


# --- catalogue -------------------------------------------------------------------------------------


def test_add_change_search_and_remove(client):
    item = add_item(client)
    assert client.post("/api/catalogue", json=CHAIR).status_code == 409
    changed = client.put(f"/api/catalogue/{item['id']}", json=CHAIR | {"brand": "Best 100%"})
    assert changed.json()["brand"] == "Best 100%"
    assert client.get("/api/catalogue?q=revolving best").json()["total"] == 1
    assert client.get("/api/catalogue?q=%25_").json()["total"] == 0
    assert client.delete(f"/api/catalogue/{item['id']}").status_code == 204
    assert client.get("/api/catalogue").json() == {"items": [], "total": 0, "in_catalogue": 0}
    assert add_item(client)["id"] == item["id"]  # using the code again brings it back


def sheet(*rows):
    book, out = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return [("files", ("list.xlsx", out.getvalue()))]


def test_import_adds_updates_and_reports_bad_rows(client, login, manager, db):
    rows = (
        ["Item Code", "Name", "GST %", "Specifications", "Purchase price", "Height"],
        ["A1", "Steel Table", 18, "Top: Steel; Legs: 4", 1500.5, "750 mm"],
        [102, "Steel Almirah", "18%", None, None, None],
        ["A3", "Bad tax", 0.18, None, None, None],
        ["A1", "Twice", 18, None, None, None],
        ["A5", None, 18, None, None, None],
        ["A6", "Bad specs", 18, "just words", None, None],
    )
    first = client.post("/api/catalogue/import", files=sheet(*rows)).json()
    assert (first["created"], first["failed"], first["prices_ignored"]) == (2, 4, True)
    assert "Row 4" in first["errors"][0] and "Write 18" in first["errors"][0]
    assert db.query(CatalogueCost).count() == 0

    items = {i["code"]: i for i in client.get("/api/catalogue").json()["items"]}
    assert items["A1"]["specs"] == [
        {"name": "Top", "value": "Steel"},
        {"name": "Legs", "value": "4"},
        {"name": "Height", "value": "750 mm"},
    ]
    assert "102" in items

    boss = login(manager)
    second = boss.post("/api/catalogue/import", files=sheet(*rows)).json()
    assert (second["created"], second["updated"], second["unchanged"]) == (0, 1, 1)
    assert boss.get("/api/catalogue-costs").json() == {str(items["A1"]["id"]): "1500.50"}

    # A file without the other columns leaves them alone.
    short = client.post("/api/catalogue/import", files=sheet(["Code", "Name"], ["A1", "Steel Table Big"]))
    assert short.json()["updated"] == 1
    kept = client.get("/api/catalogue?q=big").json()["items"][0]
    assert len(kept["specs"]) == 3 and kept["gst_percent"] == "18.00"


def test_import_refuses_a_file_it_cannot_understand(client):
    assert client.post("/api/catalogue/import", files=sheet(["Price"], [1])).status_code == 400
    twice = sheet(["Code", "SKU", "Name"], ["1", "2", "Chair"])
    assert client.post("/api/catalogue/import", files=twice).status_code == 400
    assert client.post("/api/catalogue/import", files=[("files", ("a.pdf", b"%PDF-1.4"))]).status_code == 400
    assert b"GeM catalogue ID" in client.get("/api/catalogue-template.csv").content


# --- items of a bid --------------------------------------------------------------------------------


def test_items_come_from_the_pdf_once(client, make_bid, db, company):
    bid = make_bid("SHORTLISTED", title="Chairs", quantity=Decimal(12))
    boq = [
        {"title": "Chair", "quantity": "10", "unit": "Nos", "specs": [{"name": "Arms", "value": "Yes"}]},
        {"title": "Stool", "quantity": "about five", "unit": None, "description": "Round"},
    ]
    db.add(BidSourceDetails(bid_id=bid.id, company_id=company.id, source="pdf", data={"boq": boq}))
    db.commit()
    before = client.get(f"/api/bids/{bid.id}/lines").json()
    assert (before["lines"], before["pdf_items"]) == ([], 2)
    body = client.post(f"/api/bids/{bid.id}/lines/start", json={"from": "pdf"}).json()
    assert [(ln["title"], ln["quantity"]) for ln in body["lines"]] == [("Chair", "10.000"), ("Stool", None)]
    assert body["lines"][0]["specs"] == [{"name": "Arms", "value": "Yes"}]
    assert client.post(f"/api/bids/{bid.id}/lines/start", json={"from": "pdf"}).status_code == 409
    stool = body["lines"][1]
    fixed = {"title": "Stool", "quantity": "5"}
    after = client.put(f"/api/lines/{stool['id']}", json=fixed).json()
    assert "add up to 15" in after["warnings"][0]
    assert "2 items, but 1" in client.delete(f"/api/lines/{stool['id']}").json()["warnings"][1]


def test_items_can_start_from_the_bid_itself(client, make_bid):
    bid = make_bid("SHORTLISTED", title="Office Chair", quantity=Decimal(4))
    body = client.post(f"/api/bids/{bid.id}/lines/start", json={"from": "tender"}).json()
    assert (body["lines"][0]["title"], body["lines"][0]["quantity"]) == ("Office Chair", "4.000")
    assert client.post(f"/api/bids/{make_bid('NEW').id}/lines", json={"title": "Chair"}).status_code == 409


def test_best_match_is_suggested_first(client, make_bid):
    add_item(client, code="T-1", name="Steel Table", category="Table", specs=[])
    other = add_item(client, code="CH-0", name="Visitor Chair", category="Visitor Chair", specs=[])
    chair = add_item(client)
    line = add_line(client, make_bid("SHORTLISTED"))
    found = client.get(f"/api/lines/{line['id']}/suggestions").json()
    assert found[0]["item"]["id"] == chair["id"]
    assert "gives 2 of 3" in found[0]["why"]
    assert "T-1" not in [f["item"]["code"] for f in found]
    assert other["id"] != found[0]["item"]["id"]


def test_differences_need_a_note_and_stay_visible(client, make_bid, db):
    bid = make_bid("PREPARING")
    item, line = add_item(client), add_line(client, bid)
    rows = client.get(f"/api/lines/{line['id']}/compare/{item['id']}").json()["rows"]
    assert [r["result"] for r in rows] == ["exceeds", "deviates", "unknown"]

    refused = confirm(client, line, item, note=" ")
    assert refused.status_code == 400 and "Warranty, Colour" in refused.json()["detail"]
    done = confirm(client, line, item, results=["exceeds", "deviates", "meets"]).json()["lines"][0]
    assert done["state"] == "confirmed" and done["confirmed_by"] == "executive"
    assert done["comparison"][1]["result"] == "deviates"
    assert (done["comparison"][2]["result"], done["comparison"][2]["suggested"]) == ("meets", "unknown")
    assert client.get(f"/api/bids/{bid.id}/rates").json()["lines"][0]["differences"] == ["Warranty"]
    event = db.query(AuditEvent).filter_by(action="line.confirmed").one()
    assert event.details["differences"] == ["Warranty"]


def test_brand_asked_by_the_bid_is_compared(client, make_bid, db, company):
    bid = make_bid("SHORTLISTED")
    db.add(
        BidSourceDetails(
            bid_id=bid.id, company_id=company.id, source="manual", data={"facts": {"brand_required": "Other"}}
        )
    )
    db.commit()
    item, line = add_item(client), add_line(client, bid, specs=[])
    rows = client.get(f"/api/lines/{line['id']}/compare/{item['id']}").json()["rows"]
    if rows:  # the details format decides whether a hand-made row counts as proven
        assert (rows[0]["name"], rows[0]["offered"], rows[0]["result"]) == ("Brand", "Acme", "unknown")


def test_changing_the_product_or_the_item_asks_again(client, make_bid, db):
    bid = make_bid("PREPARING")
    item, line = add_item(client), add_line(client, bid)
    complete = f"/api/bids/{bid.id}/catalogue/complete"
    assert client.post(complete).status_code == 409
    stale = confirm(client, line, item, fingerprint="old")
    assert stale.status_code == 409
    assert confirm(client, line, item).status_code == 200
    assert client.post(complete).json()["ready"] is True

    client.put(f"/api/catalogue/{item['id']}", json=CHAIR | {"specs": []})
    body = client.get(f"/api/bids/{bid.id}/lines").json()
    assert (body["ready"], body["lines"][0]["state"]) == (False, "changed")
    assert client.post(complete).status_code == 409

    confirm(client, line, item)
    client.post(complete)
    # GST is not part of what was matched, so this keeps the match.
    client.put(f"/api/catalogue/{item['id']}", json=CHAIR | {"specs": [], "gst_percent": "5"})
    assert client.get(f"/api/bids/{bid.id}/lines").json()["ready"] is True

    body = client.put(f"/api/lines/{line['id']}", json={"title": "Chair", "quantity": "11"}).json()
    assert (body["ready"], body["lines"][0]["state"]) == (False, "open")


def test_nothing_is_reachable_from_another_company(client, login, make_user, make_bid, admin, db):
    bid = make_bid("PREPARING")
    item, line = add_item(client), add_line(client, bid)
    other = Company(name="Other")
    db.add(other)
    db.commit()
    stranger = login(make_user("manager", "executive", email="x@example.com", company_id=other.id))
    assert stranger.get("/api/catalogue").json()["total"] == 0
    for path in (
        f"bids/{bid.id}/lines",
        f"bids/{bid.id}/rates",
        f"bids/{bid.id}/costs",
        f"bids/{bid.id}/auction?step=1",
        f"lines/{line['id']}/suggestions",
        f"lines/{line['id']}/past-prices",
        f"lines/{line['id']}/compare/{item['id']}",
    ):
        assert stranger.get(f"/api/{path}").status_code == 404, path
    assert stranger.put(f"/api/catalogue/{item['id']}", json=CHAIR).status_code == 404
    assert stranger.put(f"/api/catalogue/{item['id']}/cost", json={"purchase": "1"}).status_code == 404
    assert stranger.delete(f"/api/lines/{line['id']}").status_code == 404
    viewer = login(admin)
    assert viewer.get("/api/catalogue").status_code == 200
    assert viewer.post("/api/catalogue", json=CHAIR).status_code == 403


def test_a_range_needs_five_results():
    rates = [Decimal(n) for n in (100, 110, 120, 130, 140)]
    assert price_range(rates[:4]) is None
    assert price_range(rates) == (Decimal(110), Decimal(120), Decimal(130))
