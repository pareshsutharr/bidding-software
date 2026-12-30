"""The two price sheets at Google: getting them, reading them, and what they say about an item. Nothing here
asks the real Google. The last tests matter most: an executive never sees any of it."""

import json
from datetime import date, timedelta
from decimal import Decimal

import httpx2
import pytest
from sqlalchemy import func, select

from app import google_sheets, price_sheets
from app.db import utcnow
from app.google_sheets import SheetError
from app.models import AuditEvent, BidLine, FloorPrice, MarketPrice, Notification, PriceSheet
from app.price_help import floor_help, market_help, size_in, things
from app.sources.manual import UnreadableFile
from tests.fake_sheets import (
    CEILING_ID,
    CHAIR,
    FLOOR_ID,
    HEADINGS,
    TOWEL,
    TOWELS,
    WHEN,
    XLSX,
    ceiling_book,
    floor_book,
    result,
)
from tests.test_catalogue import add_line

FLOOR = f"https://docs.google.com/spreadsheets/d/{FLOOR_ID}/edit?usp=sharing"
CEILING = f"https://docs.google.com/spreadsheets/d/{CEILING_ID}/edit#gid=0"
TODAY = date(2026, 12, 30)


@pytest.fixture
def google(monkeypatch):
    """What Google answers, by sheet id: a file, or an error."""
    answers = {FLOOR_ID: floor_book(), CEILING_ID: ceiling_book()}

    def download(sheet_id):
        answer = answers[sheet_id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(google_sheets, "download", download)
    return answers


@pytest.fixture
def boss(login, manager):
    return login(manager)


@pytest.fixture
def connected(boss, google):
    assert boss.put("/api/price-sheets/floor", json={"link": FLOOR}).status_code == 200
    assert boss.put("/api/price-sheets/ceiling", json={"link": CEILING}).status_code == 200
    return boss


# --- getting a sheet --------------------------------------------------------------------------------


def answering(monkeypatch, *answers):
    """Google's answers in order. Returns the addresses that were asked."""
    asked, left, real = [], list(answers), httpx2.Client

    def answer(request):
        asked.append(str(request.url))
        return left.pop(0)

    transport = httpx2.MockTransport(answer)
    monkeypatch.setattr(httpx2, "Client", lambda **kw: real(transport=transport, **kw))
    return asked


def moved(to):
    return httpx2.Response(307, headers={"location": to})


def test_a_sheet_is_asked_for_at_google_only(monkeypatch):
    file = "https://doc-0s-abc-sheets.googleusercontent.com/export/xyz?format=xlsx"
    asked = answering(
        monkeypatch, moved(file), httpx2.Response(200, content=b"PK..", headers={"content-type": XLSX})
    )
    assert google_sheets.download(FLOOR_ID) == b"PK.."
    assert asked == [f"https://docs.google.com/spreadsheets/d/{FLOOR_ID}/export?format=xlsx", file]


@pytest.mark.parametrize(
    "elsewhere",
    [
        "https://accounts.google.com/ServiceLogin?continue=x",  # a private sheet
        "http://doc-0s.googleusercontent.com/export/x",
        "https://googleusercontent.com.evil.example/x",
        "https://evil.example/doc.googleusercontent.com",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "http://localhost:5432/",
    ],
)
def test_no_other_address_is_ever_asked(monkeypatch, elsewhere):
    asked = answering(monkeypatch, moved(elsewhere))
    with pytest.raises(SheetError, match="private"):
        google_sheets.download(FLOOR_ID)
    assert len(asked) == 1


def test_it_does_not_go_in_circles(monkeypatch):
    asked = answering(monkeypatch, *[moved("/spreadsheets/d/again")] * 9)
    with pytest.raises(SheetError, match="did not give"):
        google_sheets.download(FLOOR_ID)
    assert len(asked) == google_sheets.MAX_HOPS


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (httpx2.Response(401), "Anyone with the link"),
        (httpx2.Response(403), "Anyone with the link"),
        (
            httpx2.Response(200, text="<html>Log in", headers={"content-type": "text/html"}),
            "Anyone with the link",
        ),
        (httpx2.Response(404), "does not know this sheet"),
        (httpx2.Response(500), "error 500"),
    ],
)
def test_the_error_says_what_to_do(monkeypatch, answer, says):
    answering(monkeypatch, answer)
    with pytest.raises(SheetError, match=says):
        google_sheets.download(FLOOR_ID)


def test_a_huge_sheet_is_not_loaded(monkeypatch):
    monkeypatch.setattr(google_sheets, "MAX_BYTES", 10)
    answering(monkeypatch, httpx2.Response(200, content=b"x" * 11, headers={"content-type": XLSX}))
    with pytest.raises(SheetError, match="too large"):
        google_sheets.download(FLOOR_ID)


def test_without_internet_it_says_so(monkeypatch):
    def broken(request):
        raise httpx2.ConnectError("no route", request=request)

    real = httpx2.Client
    monkeypatch.setattr(httpx2, "Client", lambda **kw: real(transport=httpx2.MockTransport(broken), **kw))
    with pytest.raises(SheetError, match="could not be reached"):
        google_sheets.download(FLOOR_ID)


@pytest.mark.parametrize(
    "link", [FLOOR, CEILING, f"  https://docs.google.com/spreadsheets/u/0/d/{FLOOR_ID}  "]
)
def test_links_that_work(link):
    assert google_sheets.id_of(link) in (FLOOR_ID, CEILING_ID)


@pytest.mark.parametrize(
    "link",
    [
        "x",
        "https://docs.google.com/document/d/" + FLOOR_ID,
        "http://docs.google.com/spreadsheets/d/" + FLOOR_ID,
        "https://docs.google.com.evil.example/spreadsheets/d/" + FLOOR_ID,
        "https://evil.example/https://docs.google.com/spreadsheets/d/" + FLOOR_ID,
        "https://docs.google.com/spreadsheets/d/../../x/" + FLOOR_ID,
        "https://docs.google.com@evil.example/spreadsheets/d/" + FLOOR_ID,
    ],
)
def test_links_that_do_not(link):
    with pytest.raises(SheetError, match="not the link of a Google Sheet"):
        google_sheets.id_of(link)


# --- reading ----------------------------------------------------------------------------------------


def test_the_floor_sheet():
    found = price_sheets.read_floor(floor_book())
    assert found.groups == {"Bath Towel": 3, "Hand Towel": 1, "Face Towel": 1}
    assert found.unread == 0
    bath = found.prices[1]
    assert bath["product"] == "Bath Towel" and bath["checked_on"] == date(2026, 9, 1)
    # The last group of columns, not the supplier's rate and not the notes above the table.
    assert bath["slabs"][0] == {"low": 0, "high": 300, "rate": "190.40"}
    assert [s["low"] for s in bath["slabs"]] == [0, 301, 501, 801]
    assert {"name": "Size", "value": "30*60"} in bath["specs"]
    assert bath["extra"] == {"percent": "2", "when": WHEN}
    assert not any(s["name"].startswith("GSM") for s in found.prices[3]["specs"])  # "-" is not a GSM


def test_a_price_that_is_no_number_is_left_out_and_counted():
    broken = ("Bath Towel", 400, "30*60", 344, "White", ["#REF!", 145, "ask", -5])
    found = price_sheets.read_floor(floor_book([broken, *TOWELS]))
    assert found.unread == 1
    assert found.prices[0]["slabs"] == [{"low": 301, "high": 500, "rate": "145.00"}]


@pytest.mark.parametrize(
    ("heading", "slab"),
    [
        ("0-300", (0, 300)), ("1,001 – 5,000", (1001, 5000)), ("1000+", (1000, None)),
        ("Above 1000", (1001, None)), ("500-100", None), ("Rate", None), (None, None),
    ],
)  # fmt: skip
def test_quantities_in_a_heading(heading, slab):
    assert price_sheets.slab_of(heading) == slab


def test_the_ceiling_sheet():
    found = price_sheets.read_ceiling(ceiling_book())
    assert found.groups == {"Revolving chair V4": 8, "Towel": 6}  # not the chart, not the bid without a price
    assert found.unread == 0
    price = found.prices[0]
    assert (price["bid_number"], price["quantity"], price["rate"]) == ("GEM/2026/B/7000000", 10, 7000)
    assert price["branded"] is False and price["organisation"] == "Test Hospital"
    assert price["specs"] == [{"name": "Type", "value": "High-back"}]
    # People and other sellers are not taken over.
    everything = json.dumps(found.prices, default=str)
    assert (
        "PRIVATE" not in everything and "Private Street" not in everything and "COMPETITOR" not in everything
    )


def test_the_same_result_counts_once_and_the_fuller_copy_is_kept():
    short = result(
        "GEM/2026/B/1", TOWEL, 10, 50, **{"Concise Specification Summary": "Check ATC Link (large PDF)"}
    )
    full = result(
        "GEM/2026/B/1", TOWEL, 10, 50, **{"Concise Specification Summary": "Hand towel, 60 x 40 cm"}
    )
    lot = result("GEM/2026/B/1", TOWEL, 99, 50)
    found = price_sheets.read_ceiling(ceiling_book({"Towel": [short, full], "Old towel": [short, lot]}))
    assert [(p["quantity"], p["summary"]) for p in found.prices] == [
        (10, "Hand towel, 60 x 40 cm"),
        (99, None),
    ]


def test_a_result_that_does_not_add_up_is_left_out():
    rows = [
        result("GEM/2026/B/1", TOWEL, 10, 50, **{"L1 Total Price (INR)": 5000}),
        result("GEM/2026/B/2", TOWEL, None, 50),
        result("GEM/2026/B/3", TOWEL, 10, "#DIV/0!"),
        result("GEM/2026/B/4", TOWEL, 10, 50),
    ]
    found = price_sheets.read_ceiling(ceiling_book({"Towel": rows}))
    assert [p["bid_number"] for p in found.prices] == ["GEM/2026/B/4"] and found.unread == 3


def test_email_addresses_are_never_kept():
    rows = [
        result("GEM/2026/B/1", TOWEL, 10, 50, **{"Concise Specification Summary": "Ask buyer@gov.in first"})
    ]
    found = price_sheets.read_ceiling(ceiling_book({"Towel": rows}))
    assert "buyer@gov.in" not in json.dumps(found.prices, default=str)


@pytest.mark.parametrize(
    ("read", "data", "says"),
    [
        (price_sheets.read_floor, ceiling_book(), "right sheet"),
        (price_sheets.read_ceiling, floor_book(), "right sheet"),
        (price_sheets.read_floor, floor_book([]), "no prices"),
        (price_sheets.read_floor, floor_book(slabs=["a", "b", "c", "d"]), "write the quantities"),
        (price_sheets.read_ceiling, ceiling_book({"Towel": []}), "no finished bids"),
        (price_sheets.read_ceiling, ceiling_book({"Towel": []}, HEADINGS[:4]), "right sheet"),
        (price_sheets.read_floor, b"not a sheet", "could not be opened"),
    ],
)
def test_a_sheet_without_prices_is_refused(read, data, says):
    with pytest.raises(UnreadableFile, match=says):
        read(data)


# --- finding the prices of an item ------------------------------------------------------------------


def item(title, quantity=10, description=None, **specs):
    listed = [{"name": k, "value": v} for k, v in specs.items()]
    amount = Decimal(quantity) if quantity is not None else None
    return BidLine(title=title, quantity=amount, description=description, specs=listed)


@pytest.fixture(scope="module")
def floors():
    return [FloorPrice(id=n, **p) for n, p in enumerate(price_sheets.read_floor(floor_book()).prices, 1)]


@pytest.fixture(scope="module")
def results():
    rows = price_sheets.read_ceiling(ceiling_book()).prices
    return [MarketPrice(id=n, **p | {"ended_on": TODAY - timedelta(days=n)}) for n, p in enumerate(rows, 1)]


@pytest.mark.parametrize(
    ("title", "thing"),
    [
        ("Hand Towel", "towel"), ("Towel Hand", "towel"), ("TOWEL / LARGE SIZE,", "towel"),
        ("Big size towel", "towel"), ("Towel Large White", "towel"), ("Towel, bath, 500 gsm", "towel"),
        ("Cotton Towelling And Towels Conforming To IS 7056 (V4)", "towel"), ("Curtains (V2)", "curtain"),
        ("Chair for General Purpose (Q2) ( PAC Only )", "chair"), ("Table Cloth", "cloth"),
        ("Towel Rod", "rod"), ("Office Table Lamp", "lamp"), ("Cover for chair", "cover"),
    ],
)  # fmt: skip
def test_what_an_item_is(title, thing):
    assert thing in things(title)
    assert len(things(title)) == 1


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ('30" x 60"', ("76.2", "152.4")), ("150 cm x 75 cm", ("75", "150")), ("70CM X 137CM", ("70", "137")),
        ("1500 x 750 x 740 mm", ("75", "150")), ("30*60", None), ("no size", None),
        ("5 x 6 meter", ("500", "600")),
    ],
)  # fmt: skip
def test_sizes(text, size):
    assert size_in(text) == (tuple(map(Decimal, size)) if size else None)


def test_one_row_that_fits_is_picked(floors):
    line = item("Bath Towel white", 120, Size="75 cm x 150 cm", Weight="500 grams")
    help_ = floor_help(line, floors)
    assert [(c.id, c.rate, c.slab) for c in help_.choices] == [(2, Decimal("190.40"), "0-300")]
    assert help_.picked == 2 and help_.unsure == []


def test_a_person_picks_when_several_fit(floors):
    help_ = floor_help(item("Towel Large White", 400), floors)
    assert [c.name for c in help_.choices] == ["Bath Towel", "Bath Towel", "Hand Towel", "Face Towel"]
    assert help_.picked is None
    assert help_.choices[0].rate == 145  # the price for 301 to 500 pieces


def test_only_the_kind_that_is_asked(floors):
    help_ = floor_help(item("Hand Towel", 25), floors)
    assert [c.name for c in help_.choices] == ["Hand Towel"] and help_.picked == help_.choices[0].id
    assert floor_help(item("Bath Towel colored", 25), floors).choices[0].facts.endswith("Color")


def test_what_does_not_fit_is_said_and_never_picked(floors):
    help_ = floor_help(item("Hand Towel", 25, Size="132 cm x 68 cm"), floors)
    assert help_.choices[0].differs == ["size"] and help_.picked is None
    paper = floor_help(item("Paper Towel", 25), floors)
    assert paper.unsure == ["paper"] and paper.picked is None


def test_no_price_for_a_quantity_that_is_not_in_the_sheet(floors):
    choice = floor_help(item("Hand Towel", 1200), floors).choices[0]
    assert choice.rate is None and choice.slab is None
    assert floor_help(item("Hand Towel", None), floors).choices[0].rate is None


@pytest.mark.parametrize(
    "title", ["Towel Rod", "Table Cloth", "Hand Wash", "Sponge Cloth", "Revolving Chair (V5)"]
)
def test_no_floor_price_is_made_up(floors, title):
    assert floor_help(item(title), floors) is None


def test_the_range_comes_from_results_of_the_same_category(results):
    help_ = market_help(item("Revolving Chair (V5)", 12), results, today=TODAY, branded=False)
    assert help_.samples == 8 and help_.same == ["same category", "unbranded", "similar quantity"]
    assert (help_.low, help_.middle, help_.high) == (7175, 7350, 7525)
    assert not help_.wide
    assert help_.rows[0].ended_on > help_.rows[-1].ended_on


def test_an_item_with_its_own_name_finds_its_kind(results):
    help_ = market_help(item("Hand Towel", 25), results, today=TODAY, branded=False)
    assert help_.samples == 6 and help_.same[0] == "same kind of item"
    sized = market_help(item("Hand Towel", 200, Size="60 x 40 cm"), results, today=TODAY, branded=False)
    assert sized.same == ["same kind of item", "same size", "unbranded", "similar quantity"]
    # Too few of the same size: all are kept, and the size is not claimed.
    other = market_help(item("Hand Towel", 200, Size="90 x 90 cm"), results, today=TODAY, branded=False)
    assert "same size" not in other.same and other.samples == 6


def test_too_few_or_old_results_give_no_range(results):
    few = market_help(item("Revolving Chair (V5)"), results[:4], today=TODAY, branded=False)
    assert few.samples == 4 and few.middle is None
    late = TODAY + timedelta(days=365 * 4)
    assert market_help(item("Revolving Chair (V5)"), results, today=late, branded=False) is None


@pytest.mark.parametrize(
    "title", ["Towel Rod", "Table Cloth", "Dressing Table", "Hand Wash", "Chair Cushion"]
)
def test_no_market_price_is_made_up(results, title):
    assert market_help(item(title), results, today=TODAY, branded=False) is None


# --- the app ------------------------------------------------------------------------------------------


def state(client, kind="floor"):
    return next(s for s in client.get("/api/price-sheets").json() if s["kind"] == kind)


def test_connecting_reads_the_prices(connected, db):
    floor, ceiling = connected.get("/api/price-sheets").json()
    assert (floor["prices"], ceiling["prices"]) == (5, 14)
    assert floor["link"] == f"https://docs.google.com/spreadsheets/d/{FLOOR_ID}/edit"
    assert floor["groups"][0] == {"name": "Bath Towel", "prices": 3}
    assert floor["read_at"] and floor["error"] is None
    assert db.scalar(select(func.count()).select_from(MarketPrice)) == 14


def test_nothing_is_connected_at_first(boss):
    assert state(boss) == {
        "kind": "floor", "link": None, "prices": 0, "groups": [], "unread": 0, "read_at": None,
        "checked_at": None, "error": None,
    }  # fmt: skip


@pytest.mark.parametrize("link", ["https://evil.example/x", CEILING])
def test_a_link_that_does_not_work_changes_nothing(connected, link):
    before = state(connected)
    answer = connected.put("/api/price-sheets/floor", json={"link": link})
    assert answer.status_code == 400 and answer.json()["detail"]
    assert state(connected) == before


def test_prices_follow_the_sheet(connected, google, db):
    google[FLOOR_ID] = floor_book([("Hand Towel", 100, "16*24", "-", "White", [41, 40, 39, 38])])
    assert connected.post("/api/price-sheets/floor/read").status_code == 200
    assert state(connected)["prices"] == 1
    assert db.scalar(select(FloorPrice.slabs))[0]["rate"] == "41.00"
    connected.post("/api/price-sheets/floor/read")  # nothing new
    actions = db.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
    assert actions.count("price_sheet.changed") == 1


@pytest.mark.parametrize(
    "broken", [SheetError("Google says this sheet is private."), b"broken", floor_book([])]
)
def test_a_failed_read_keeps_the_last_prices_and_says_so(connected, google, broken, db):
    before = state(connected)
    google[FLOOR_ID] = broken
    after = connected.post("/api/price-sheets/floor/read").json()[0]
    assert after["error"] and after["prices"] == before["prices"] and after["read_at"] == before["read_at"]
    assert db.scalar(select(func.count()).select_from(FloorPrice)) == 5
    google[FLOOR_ID] = floor_book()
    assert connected.post("/api/price-sheets/floor/read").json()[0]["error"] is None


def test_the_worker_reads_every_hour(connected, google, db):
    google[FLOOR_ID] = floor_book(TOWELS[:1])
    price_sheets.refresh_due(db)
    assert state(connected)["prices"] == 5  # read a moment ago
    db.scalar(select(PriceSheet).where(PriceSheet.kind == "floor")).checked_at = utcnow() - timedelta(hours=2)
    db.commit()
    price_sheets.refresh_due(db)
    assert state(connected)["prices"] == 1


def test_help_for_a_bid(connected, make_bid):
    bid = make_bid("PREPARING")
    lines = [
        add_line(connected, bid, title=t, quantity=q)
        for t, q in (("Hand Towel", "25"), ("Revolving Chair (V5)", "12"), ("Room Freshener", "5"))
    ]
    help_ = connected.get(f"/api/bids/{bid.id}/price-help").json()
    assert help_["floor"] and help_["ceiling"] and help_["guarantee"] is None
    towel, chair, spray = help_["lines"]
    assert [x["line_id"] for x in help_["lines"]] == [ln["id"] for ln in lines]
    assert towel["floor"]["choices"][0]["rate"] == "39.10" and towel["floor"]["picked"]
    assert chair["floor"] is None and chair["ceiling"]["middle"] == "7350.00"
    assert spray["floor"] is None and spray["ceiling"] is None


def test_one_company_never_sees_the_prices_of_another(connected, login, make_user, make_bid, db):
    from app.models import Company

    other = Company(name="Other Co")
    db.add(other)
    db.commit()
    stranger = login(make_user("manager", email="other@example.com", company_id=other.id))
    assert state(stranger)["link"] is None
    bid = make_bid("PREPARING")
    assert stranger.get(f"/api/bids/{bid.id}/price-help").status_code == 404
    connected.put("/api/price-sheets/floor", json={"link": FLOOR})
    stranger.put("/api/price-sheets/floor", json={"link": FLOOR})
    assert db.scalar(select(func.count()).select_from(FloorPrice)) == 10


# --- who may see it -----------------------------------------------------------------------------------


def test_only_people_who_may_see_costs(connected, login, executive, admin, make_bid):
    bid = make_bid("PREPARING")
    for client in (login(executive), login(admin), login()):
        code = 401 if "session" not in str(client.cookies).lower() and not client.cookies else 403
        assert client.get("/api/price-sheets").status_code == code
        assert client.put("/api/price-sheets/floor", json={"link": FLOOR}).status_code == code
        assert client.post("/api/price-sheets/floor/read").status_code == code
        assert client.get(f"/api/bids/{bid.id}/price-help").status_code == code


def test_nothing_about_the_sheets_reaches_an_executive(connected, google, login, executive, make_bid, db):
    google[FLOOR_ID] = floor_book(TOWELS[:1])
    connected.post("/api/price-sheets/floor/read")
    bid = make_bid("PREPARING")
    add_line(connected, bid, title="Hand Towel", quantity="25")
    staff = login(executive)
    seen = "".join(
        staff.get(f"/api/{path}").text
        for path in (
            "activity",
            "past-prices",
            f"bids/{bid.id}",
            f"bids/{bid.id}/rates",
            "home",
            "notifications",
        )
    )
    for secret in (FLOOR_ID, CEILING_ID, "price_sheet", "39.10", "7350"):
        assert secret not in seen
    events = db.scalars(select(AuditEvent).where(AuditEvent.action.like("price_sheet.%"))).all()
    assert len(events) == 3 and all(e.is_commercial for e in events)
    assert FLOOR_ID not in json.dumps([e.details for e in events])  # whoever has the link can read the prices
    assert db.scalar(select(func.count()).select_from(Notification)) == 0


def test_the_help_names_no_competitor(connected, make_bid):
    bid = make_bid("PREPARING")
    add_line(connected, bid, title="Revolving Chair (V5)", quantity="12")
    text = connected.get(f"/api/bids/{bid.id}/price-help").text
    assert CHAIR in text and "COMPETITOR" not in text and "PRIVATE" not in text
