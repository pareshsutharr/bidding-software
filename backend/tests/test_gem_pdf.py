"""Reading a whole GeM bid PDF without AI, with invented PDFs in GeM's layout."""

import json
from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject
from sqlalchemy import update

from app import gem_pdf, reading, worker
from app.db import utcnow
from app.gem_pdf import english, scan, state_of
from app.models import AuditEvent, Bid, BidRequirement, BidSourceDetails, DocumentRead, StoredFile
from app.reading import ItemFound, Pages, Reading, TermFound, save_listed
from tests.conftest import make_pdf
from tests.gem_layout import CONSIGNEES, FOURTH, NUMBER, SECOND, THIRD, Piece, first_page, whole_bid
from tests.gem_layout import gem_pdf as draw


@pytest.fixture
def client(login, executive):
    return login(executive)


@pytest.fixture
def bring(client, run_jobs):
    """Uploads PDFs as "Get bids from GeM" does, and gives back what became of each."""

    def go(*pdfs, read="no"):
        files = [("files", (f"{n}.pdf", pdf)) for n, pdf in enumerate(pdfs)]
        sent = client.post("/api/uploads", files=files, data={"read": read})
        assert sent.status_code == 202, sent.text
        run_jobs()
        ids = sent.json()["accepted"]
        items = {i["id"]: i for i in client.get("/api/uploads").json()["items"]}
        return [items[i] for i in ids]

    return go


def details(client, bid_id):
    body = client.get(f"/api/bids/{bid_id}/source-details").json()
    return body, {f["key"]: f["values"][0] if f["values"] else None for f in body["facts"]}


# --- small rules -----------------------------------------------------------------------------------


def test_the_english_half_of_a_label():
    assert english("बिड बंद होने की तारीख/समय /Bid End Date/Time") == "Bid End Date/Time"
    assert english("वर्ष/%Years of Past Experience Required for same/similar service").startswith("Years of")
    assert english("Bis Required") == "Bis Required"
    assert english("केवल हिन्दी") == ""


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("45 Lakh (s)", "4500000"), ("1.5 Crore (s)", "15000000"), ("3,00,000", "300000"), ("6000", "6000"),
        ("0.5 Lakh (s)", "50000"), ("As per BOQ", None), ("45 Lakh or 50 Lakh", None), ("45 Million", None),
    ],
)  # fmt: skip
def test_amounts(text, value):
    assert gem_pdf._money(text) == value


@pytest.mark.parametrize(
    ("address", "state"),
    [
        ("462022,Test Hospital, Bhopal", "Madhya Pradesh"), ("Mandi Samiti, Uttar Pradesh", "Uttar Pradesh"),
        ("194101,Leh", "Ladakh"), ("190001,Srinagar", "Jammu and Kashmir"), ("403001,Panaji", "Goa"),
        ("362520,Diu", None),  # this range is shared by two states
        ("160055,Mohali", None), ("Test Store, Bhopal", None), ("phone 9876543210", None),
        ("110001 and 400001", None),
    ],
)  # fmt: skip
def test_state_from_an_address(address, state):
    assert state_of(address) == state


# --- a whole document ------------------------------------------------------------------------------


def test_everything_in_the_document_is_read():
    data = whole_bid()
    pages = Pages(data)
    found = scan(data, pages)
    facts = {f.key: f.value for f in found.reading.facts}
    assert facts == {
        "closes_at": "2030-01-04T15:00", "opening_at": "2030-01-05T11:30", "validity_days": "180",
        "published_at": "2029-12-23T00:00", "ministry": "Ministry Of Testing",
        "department": "Department Of Trials", "office": "Test Hospital Bhopal", "quantity": "30",
        "title": "Revolving Chair (V5), Office Table (V2)", "minimum_turnover": "4500000",
        "oem_turnover": "15000000", "experience_years": "3", "mse_relaxation": "Yes | Complete",
        "past_performance_percent": "80", "reverse_auction": "yes", "estimated_value": "9404023",
        "emd_amount": "300000", "emd_required": "yes", "epbg_required": "no", "emd_exemption": "yes",
        "mse_preference": "yes", "pre_bid_meeting": "29-12-2029 11:00:00\nRoom 3, Test Hospital",
        "bis_required": "yes", "bid_type": "product", "installation_required": "yes",
        "state": "Madhya Pradesh", "delivery_period": "45 to 90 days",
        "consignees": "A Tester, 462022,Test Hospital, Bhopal\nB Tester, 462001,Test Store, Bhopal\n"
        "C Tester, 452001,Test Store, Indore",
    }  # fmt: skip
    assert all(pages.find(f.quote, f.page) == f.page for f in found.reading.facts)

    chair, table = found.reading.items
    assert (chair.title, chair.quantity, chair.unit, chair.delivery_days, chair.page) == (
        "Revolving Chair (V5)", "25", "pieces", "90", 3,
    )  # fmt: skip
    assert [(s.name, s.value) for s in chair.specs] == [
        ("BIS required", "Yes"), ("Seat width (Tolerance 5 mm)", "450 mm"),
        ("Seat material", "Mesh, Leatherette Or higher"), ("Warranty", "5 years"),
    ]  # fmt: skip
    # Its name is at the end of one page and the rest on the next one.
    assert (table.title, table.quantity, table.delivery_days) == ("Office Table (V2)", "5", "45")
    assert table.consignee.split("\n") == [
        "B Tester, 462001,Test Store, Bhopal (3)", "C Tester, 452001,Test Store, Indore (2)",
    ]  # fmt: skip

    papers = [(r.name, r.doc_type) for r in found.reading.required_documents]
    assert papers == [
        ("Experience Criteria", "experience"), ("Bidder Turnover", "turnover"),
        ("Certificate (Requested in ATC, if any)", "membership"),
    ]  # fmt: skip
    assert [t.text.split(":")[0] for t in found.reading.added_terms] == ["Generic", "Scope of Supply"]
    assert found.atc_file
    assert {m["label"]: m["value"] for m in found.more} == {
        "RA Qualification Rule": "H1-Highest Priced Bid Elimination",
        "EMD Detail: Advisory Bank": "State Bank of Testing",
        "Beneficiary for EMD and ePBG": "Medical Superintendent, Test Hospital, Bhopal",
        "Bid splitting": "Not applied",
        "Local content needed": "50% for a Class 1 local supplier, 20% for Class 2",
        "Delivery can start after (days)": "30",
    }
    assert [(k["label"], k["url"].rsplit("/", 1)[1]) for k in found.links] == [
        ("GeM category specification, Revolving Chair (V5)", "one"),
        ("Specification Document, Office Table (V2)", "spec.pdf"),
        ("Buyer's added terms (ATC) file", "atc.pdf"),
    ]
    assert found.warnings == []


def test_what_does_not_add_up_or_is_missing_is_said():
    data = whole_bid(**{"Total Quantity": "31", "Item Category": None})
    warnings = scan(data, Pages(data)).warnings
    assert warnings == [
        "Not found in this PDF: items.",
        "The items add up to 30, but the bid's quantity is 31.",
    ]


def test_items_that_the_buyer_takes_from_one_make_only():
    """In a PAC bid, GeM prints the make and the model between an item's name and its specifications."""
    pac = [["Bis Required", "Yes"], ["Make", "testmake"], ["Model", "highback-9"]]
    third = [
        "Revolving Chair (V5) ( 25 pieces ) ( Under PAC )",
        "(श्रेणी/Minimum 50% Local Content required for qualifying as Class 1 Local Supplier)",
        *pac,
        *THIRD[4:-1],
        "Office Table (V2) ( 5 per seat ) ( Under PAC )",
    ]
    data = draw(first_page(), SECOND, third, [["Make", "testmake"], *FOURTH[1:]])
    found = scan(data, Pages(data))
    chair, table = found.reading.items
    assert (chair.title, chair.quantity, chair.unit) == ("Revolving Chair (V5)", "25", "pieces")
    assert [(s.name, s.value) for s in chair.specs][:5] == [
        ("Under PAC", "Yes"), ("BIS required", "Yes"), ("Make", "testmake"), ("Model", "highback-9"),
        ("Seat width (Tolerance 5 mm)", "450 mm"),
    ]  # fmt: skip
    assert (table.title, table.quantity, table.unit) == ("Office Table (V2)", "5", "per seat")
    assert [(s.name, s.value) for s in table.specs][:2] == [("Under PAC", "Yes"), ("Make", "testmake")]
    more = {m["label"]: m["value"] for m in found.more}
    assert more["Local content needed"] == "50% for a Class 1 local supplier"
    assert not {"Make", "Model"} & set(more) and found.warnings == []


def test_the_bid_of_a_service():
    """GeM prints a service's name in several lines, cuts it short, and gives a number without a unit."""
    category = "Hiring of Boats - Survey Boat; With\nAir-Conditioning; Repair kit, Safety Hand Lamp"
    changes = {"Item Category": category, "Total Quantity": None}
    changes["Contract Period"] = "1 Year(s)"
    heads = ["क्र.सं./S.N\no.", "अधिकारी /Consignee\nReporting/Officer", "पता/Address"]
    third = [
        "Scope of Work:123.pdf",
        "Hiring Of Boats - Survey Boat; With Air-Conditioning;",
        "Repair Kit, Safety Han..",
        "( 1 )",
        "विशिष्टियाँ /Technical Specifications",
        ["विवरण/ Specification", "मूल्य/ Values"],
        ["Engine Type", "Inboard"],
        CONSIGNEES,
        [*heads, "मात्रा / Number of Boats", "आवश्यकता /Additional\nRequirement"],
        ["1", "A Tester", "462022,Test Harbour", "1", "Number of Days : 40"],
        "Hiring Of Boats - Watch Boat; Repair Kit, Safe.. ( 2 )",
        "विशिष्टियाँ /Technical Specifications",
        ["Engine Type", "Outboard"],
    ]
    data = draw(first_page(**changes), SECOND, third)
    found = scan(data, Pages(data))
    survey, watch = found.reading.items
    assert survey.title == "Hiring Of Boats - Survey Boat; With Air-Conditioning; Repair Kit, Safety Han.."
    assert (survey.quantity, survey.unit, survey.consignee) == ("1", "", "A Tester, 462022,Test Harbour")
    assert [(s.name, s.value) for s in survey.specs] == [
        ("Engine Type", "Inboard"), ("Additional requirement", "Number of Days : 40")
    ]  # fmt: skip
    assert (watch.title, watch.quantity) == ("Hiring Of Boats - Watch Boat; Repair Kit, Safe..", "2")
    assert next(f.value for f in found.reading.facts if f.key == "bid_type") == "service"
    assert found.warnings == []


def test_a_row_that_runs_over_two_pages():
    """The label is on one of them. GeM prints the table's heading again across the second piece."""
    first = first_page(**{"Item Category": None})
    first.append(Piece(["", "Revolving Chair\n(V5) (Q2)"], below=True))
    rest = [Piece(["हिन्दी/Item Category", "\n, Office Table (V2) (Q2)"], above=True), *SECOND]
    data = draw(first, rest, THIRD, FOURTH)
    found = scan(data, Pages(data))
    title = next(f for f in found.reading.facts if f.key == "title")
    assert title.value == "Revolving Chair (V5), Office Table (V2)"
    assert title.page == 2 and Pages(data).find(title.quote, 2) == 2  # so a person can see it there
    assert [i.title for i in found.reading.items] == ["Revolving Chair (V5)", "Office Table (V2)"]
    assert found.warnings == []


def test_a_hindi_word_in_a_value_does_not_make_the_row_a_heading():
    searched = ["हिन्दी/Searched Strings used in GeMARPTS", "Lock / Padlock (ताला) / Brass"]
    data = draw(first_page(), [searched, ["हिन्दी/BOQ Title", "Items for the office"], *SECOND], THIRD, FOURTH)
    more = {m["label"]: m["value"] for m in scan(data, Pages(data)).more}
    assert more["Searched Strings used in GeMARPTS"] == "Lock / Padlock (ताला) / Brass"
    assert more["BOQ Title"] == "Items for the office"


def test_an_item_at_the_end_of_a_page_is_not_lost():
    """The last row before the page break can leave an empty border on the next page."""
    third = [*THIRD[:-1], THIRD[-1], Piece(["Bis Required", "No"], below=True)]
    data = draw(first_page(), SECOND, third, [Piece(["", ""], above=True), *FOURTH[1:]])
    found = scan(data, Pages(data))
    assert [(i.title, i.quantity) for i in found.reading.items] == [
        ("Revolving Chair (V5)", "25"),
        ("Office Table (V2)", "5"),
    ]
    assert found.reading.items[1].specs[0].name == "BIS required" and found.warnings == []


def test_an_item_without_a_name_is_said():
    data = draw(first_page(), SECOND, [*THIRD[:-1], ["Another row", "of this buyer"]], FOURTH[1:])
    assert scan(data, Pages(data)).warnings == [
        "The items add up to 25, but the bid's quantity is 30.",
        "An item without a name was left out. See page 4 of the PDF.",
    ]


def test_a_buyer_who_asks_for_no_documents():
    """GeM then leaves the row out. That is another thing than a list that could not be read."""
    data = draw(first_page(), SECOND[1:], THIRD, FOURTH)
    assert scan(data, Pages(data)).warnings == [
        "This PDF has no list of documents that the seller must give."
    ]
    data = draw(first_page(), [["दस्तावेज़/Document required\nfrom seller", ""], *SECOND[1:]], THIRD, FOURTH)
    assert scan(data, Pages(data)).warnings == ["Not found in this PDF: documents the seller must give."]


@pytest.mark.parametrize("pac", ["", " ( Under PAC )"])
def test_a_sentence_about_local_content_is_never_the_name_of_an_item(pac):
    third = [
        f"Revolving Chair (V5) ( 25 pieces ){pac}",
        "(श्रेणी/Minimum 50% Local Content required for qualifying as Class 1 Local Supplier)",
        *THIRD[3:-1],
        f"Office Table (V2) ( 5 pieces ){pac}",
    ]
    fourth = ["(श्रेणी/Minimum 50% Local Content required for qualifying as Class 1 Local Supplier)", *FOURTH]
    data = draw(first_page(), SECOND, third, fourth)
    items = scan(data, Pages(data)).reading.items
    assert [(i.title, i.quantity) for i in items] == [
        ("Revolving Chair (V5)", "25"),
        ("Office Table (V2)", "5"),
    ]


@pytest.mark.parametrize(
    "data",
    [
        make_pdf(f"Bid Number: {NUMBER}\nBid End Date/Time 04-01-2030 15:00:00"),  # the words, but no table
        draw(first_page(**{"Bid End Date/Time": "to be told"})),
        draw(first_page()[:5]),  # only a few rows
    ],
)
def test_another_layout_gives_nothing(data):
    assert scan(data, Pages(data)) is None


def test_a_note_in_the_margin_does_not_hide_the_links_after_it():
    writer = PdfWriter(clone_from=BytesIO(whole_bid()))
    note = DictionaryObject({NameObject("/Subtype"): NameObject("/Text")})
    writer.pages[2]["/Annots"].insert(0, writer._add_object(note))
    changed = BytesIO()
    writer.write(changed)
    links = reading.find_links(whole_bid())
    assert len(links) == 3 and reading.find_links(changed.getvalue()) == links


def test_a_page_full_of_lines_is_not_searched_for_cells(monkeypatch):
    monkeypatch.setattr(gem_pdf, "MAX_PATHS", 20)
    data = whole_bid()
    assert scan(data, Pages(data)) is None


# --- in the app ------------------------------------------------------------------------------------


def test_a_pdf_brought_in_becomes_a_full_tender_without_ai(client, bring, db):
    [item] = bring(whole_bid())
    assert (item["status"], item["reading"]) == ("done", None)
    scanned = item["result"]["scan"]
    assert (scanned["pages"], scanned["items"], scanned["papers"], scanned["terms"]) == (4, 2, 3, 2)
    assert scanned["details"] == 34 and scanned["warnings"] == []
    assert db.query(DocumentRead).count() == 0  # nothing was paid for
    assert client.get("/api/intake").json()["readings_left"] == 50

    bid = client.get(f"/api/bids/{item['bid_id']}").json()
    assert (bid["bid_number"], bid["title"]) == (NUMBER, "Revolving Chair (V5), Office Table (V2)")
    assert (bid["emd_amount"], bid["estimated_value"], bid["state"]) == (
        "300000.00", "9404023.00", "Madhya Pradesh",
    )  # fmt: skip
    assert bid["closes_at"].startswith("2030-01-04T15:00") and bid["organisation"] is None
    body, facts = details(client, item["bid_id"])
    assert body["document_read_at"] and len(body["more"]) == 6 and len(body["boq"]) == 2
    assert (facts["emd_amount"]["page"], facts["emd_amount"]["checked"]) == (2, True)
    assert facts["organisation"] is None and facts["sample_required"] is None  # unknown stays unknown
    needed = client.get(f"/api/bids/{item['bid_id']}/requirements").json()
    assert [r["name"] for r in needed][:2] == ["Experience Criteria", "Bidder Turnover"]
    assert all(r["quote_found"] for r in needed)
    state = client.get(f"/api/bids/{item['bid_id']}/reads").json()
    assert [s["pages"] for s in state["scans"].values()] == [4] and state["items"] == []


def test_the_pdf_takes_over_the_list_that_fetch_bids_brought(client, bring, db, make_bid):
    bid = make_bid(bid_number=NUMBER)
    assert save_listed(db, bid, "Experience Criteria,Bidder Turnover,Something else") == 3
    db.commit()
    bring(whole_bid())
    needed = client.get(f"/api/bids/{bid.id}/requirements").json()
    assert [(r["name"], r["source"], r["quote_found"]) for r in needed][:3] == [
        ("Experience Criteria", "pdf", True),
        ("Bidder Turnover", "pdf", True),
        ("Something else", "apify", None),
    ]
    assert len(needed) == 4 and needed[0]["page"] and needed[0]["file_id"]  # only the third paper is new


def test_email_addresses_are_never_saved(bring, db):
    [item] = bring(whole_bid())
    rows = db.query(BidSourceDetails).filter_by(bid_id=item["bid_id"]).all()
    assert "buyer.example" not in json.dumps([r.data for r in rows])
    assert "[email address left out]" in rows[0].data["terms"][0]["text"]


def test_the_same_pdf_is_read_once_and_values_are_never_overwritten(client, bring, db):
    [first] = bring(whole_bid())
    db.get(Bid, first["bid_id"]).emd_amount = 5
    db.commit()
    [again, newer] = bring(whole_bid(), whole_bid(**{"Bid End Date/Time": "09-01-2030 15:00:00"}))
    assert again["result"]["scan"] == first["result"]["scan"]
    assert db.query(AuditEvent).filter_by(action="bid.document_scanned").count() == 2
    db.expire_all()
    bid = db.get(Bid, first["bid_id"])
    assert bid.emd_amount == 5 and bid.closes_at.day == 4  # a different value is shown next to ours
    body, _ = details(client, bid.id)
    ends = next(f for f in body["facts"] if f["key"] == "closes_at")
    assert ends["differs"] and any(v["value"].startswith("2030-01-09") for v in ends["values"])
    assert newer["bid_id"] == bid.id and db.query(BidRequirement).filter_by(bid_id=bid.id).count() == 3


def test_stored_pdfs_are_read_again_when_the_reader_is_better(client, bring, db, factory, monkeypatch):
    real = gem_pdf.scan

    def older(data, pages):
        found = real(data, pages)
        found.reading.items[0].title = "(Minimum 50% Local Content"
        found.links[0]["label"] = "GeM category specification, (Minimum 50% Local Content"
        found.warnings = ["Not found in this PDF: list of items."]
        return found

    monkeypatch.setattr(gem_pdf, "scan", older)
    monkeypatch.setattr(gem_pdf, "READER", 1)
    [item] = bring(whole_bid())
    bid_id = item["bid_id"]
    db.get(Bid, bid_id).emd_amount = 5
    db.commit()
    monkeypatch.undo()

    def again():
        monkeypatch.setattr(worker, "_outdated", None)  # the worker has just started
        return [worker.read_again(factory), worker.read_again(factory)]

    assert again() == [True, False]
    db.expire_all()
    body, _ = details(client, bid_id)
    assert [line["title"] for line in body["boq"]] == ["Revolving Chair (V5)", "Office Table (V2)"]
    assert not any("Local Content" in (k["label"] or "") for k in body["links"])
    assert db.get(Bid, bid_id).emd_amount == 5
    assert db.query(BidRequirement).filter_by(bid_id=bid_id).count() == 3 and len(body["terms"]) == 2
    [shown] = client.get("/api/uploads").json()["items"]
    assert shown["result"]["scan"]["warnings"] == [] and shown["result"]["scan"]["reader"] == gem_pdf.READER
    assert again() == [False, False]

    def outdated():
        db.expire_all()
        return gem_pdf.outdated(db)

    monkeypatch.setattr(gem_pdf, "READER", gem_pdf.READER + 1)
    assert [bid for bid, _ in outdated()] == [bid_id]
    db.execute(update(StoredFile).values(removed_at=utcnow()))
    assert outdated() == [], "only a PDF that is still stored"
    db.execute(update(StoredFile).values(removed_at=None))
    db.execute(update(Bid).values(closes_at=utcnow()))
    assert outdated() == [], "nobody needs a closed bid"


def test_a_pdf_without_the_layout_is_kept_and_says_so(client, bring, db):
    [item] = bring(make_pdf(f"Bid Number: {NUMBER}\nScanned copy"))
    assert item["status"] == "done" and item["result"]["file_attached"]
    assert "usual bid layout" in item["result"]["scan"]["problem"]
    assert db.query(BidSourceDetails).count() == 0
    assert client.get(f"/api/bids/{item['bid_id']}/source-details").json()["document_read_at"] is None


def test_a_mistake_in_the_reader_never_loses_the_file(bring, monkeypatch):
    monkeypatch.setattr(gem_pdf, "scan", lambda *a: 1 / 0)
    [item] = bring(whole_bid())
    assert item["status"] == "done" and item["result"]["file_attached"]
    assert item["result"]["scan"] == {"problem": "This PDF could not be read. The file is kept."}


def test_adding_a_pdf_on_the_tender_reads_it_at_once(client, make_bid):
    bid = make_bid("SHORTLISTED")
    path = f"/api/bids/{bid.id}/documents"
    wrong = client.post(path, files=[("files", ("other.pdf", whole_bid()))]).json()
    assert wrong["scan"] == {"problem": f"This PDF is for {NUMBER}, so nothing was read from it."}
    right = client.post(path, files=[("files", ("bid.pdf", whole_bid(bid.bid_number)))]).json()
    assert right["scan"]["items"] == 2
    assert client.get(f"/api/bids/{bid.id}").json()["quantity"] == "30.000"


def test_ai_adds_to_what_the_layout_says_and_never_replaces_it(client, bring, db, monkeypatch, executive):
    [item] = bring(whole_bid())
    bid = db.get(Bid, item["bid_id"])
    file_id = int(next(iter(client.get(f"/api/bids/{bid.id}/reads").json()["scans"])))
    pages = Pages(whole_bid())
    fact = {"page": 2, "quote": "EMD Amount: 3,00,000"}
    empty = dict(description="", unit="", consignee="", delivery_days="", page=1)
    found = Reading.model_validate(
        {
            "facts": [
                {"key": "emd_amount", "value": "1", **fact},
                {"key": "sample_required", "value": "no", "page": 4, "quote": "OPTION CLAUSE"},
            ],
            "items": [ItemFound(title="A new item", quantity="9", specs=[], **empty)],
            "required_documents": [],
            "added_terms": [TermFound(text="Penalty of 1% a week.", page=1)],
        }
    )
    common = dict(actor=executive, by="claude", found=found, pages=pages, links=[])
    reading.apply_reading(db, bid, file_id=file_id, **common)
    body, facts = details(client, bid.id)
    assert facts["emd_amount"]["value"] == "300000" and facts["sample_required"]["value"] is False
    assert [line["title"] for line in body["boq"]] == ["Revolving Chair (V5)", "Office Table (V2)"]
    assert len(body["terms"]) == 2  # the same file: the exact words stay
    other = db.query(BidSourceDetails).filter_by(bid_id=bid.id).one()
    assert other.data["scans"]
    reading.apply_reading(db, bid, file_id=file_id + 1000, **common)  # the buyer's separate terms file
    body, _ = details(client, bid.id)
    assert [t["text"] for t in body["terms"]][2:] == ["Penalty of 1% a week."]
