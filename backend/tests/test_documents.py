"""The document library, requirements, letter and packages."""

import io
import zipfile
from datetime import timedelta

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from app.db import utcnow
from app.doctypes import guess_type
from app.documents import today
from app.models import AuditEvent, Bid, CompanyDocument
from tests.conftest import make_pdf


def form(name: str, data: bytes):
    return [("files", (name, data))]


def add(client, name="ISO certificate.pdf", text="ISO 9001"):
    response = client.post("/api/documents", files=form(name, make_pdf(text)))
    assert response.status_code == 201, response.text
    return response.json()["added"][0]


def fill(client, doc, **changes):
    body = {k: doc[k] for k in ("title", "doc_type", "state", "expires_on", "no_expiry")} | changes
    return client.put(f"/api/documents/{doc['id']}", json=body)


def need(client, bid, name, doc_type, **extra):
    response = client.post(
        f"/api/bids/{bid.id}/requirements", json={"name": name, "doc_type": doc_type, **extra}
    )
    assert response.status_code == 201, response.text
    return next(r for r in response.json() if r["name"] == name)


def confirm(client, requirement, *docs):
    ids = [d["id"] for d in docs]
    response = client.put(f"/api/requirements/{requirement['id']}/documents", json={"document_ids": ids})
    assert response.status_code == 200, response.text
    return next(r for r in response.json() if r["id"] == requirement["id"])


@pytest.fixture
def client(login, executive):
    return login(executive)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Udhyam certificate.pdf", "mse"),
        ("Registration Certificate- Udhyam certificate", "mse"),
        ("fabteq oem", "oem_authorisation"),
        ("Pillow- PAST PERFORMENCE", "past_performance"),
        ("past perfomance mattress pillow", "past_performance"),
        ("OEM Annual Turnover", "oem_turnover"),
        ("Bidder Turnover", "turnover"),
        ("Experience Criteria", "experience"),
        ("CLASS-I LOCAL SUPPLIER DECLARATION", "local_content"),
        ("BID SECURING DECLARATION", "emd"),
        ("5-GSTR3B_4th quater 2026", "gst_return"),
        ("2 - 3 Year ITR (2021 TO 2024)", "itr"),
        ("SOFA merged_TEST REPORT", "test_report"),
        ("ALL ISO Cartificate", "iso"),
        ("Startup Recognition Certificate (DPIIT)", "startup"),
        ("GST registration", "gst"),
        ("GSTR 1 April", "gst_return"),
        ("Company photo", "other"),
    ],
)
def test_kind_is_guessed_from_the_name(name, kind):
    assert guess_type(name) == kind


# --- library ---------------------------------------------------------------------------------------


def test_add_many_and_report_the_bad_ones(client):
    locked = PdfWriter()
    locked.add_blank_page(100, 100)
    locked.encrypt("secret")
    secret = io.BytesIO()
    locked.write(secret)
    picture = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(picture, "PNG")
    files = [
        *form("Udyam_registration.pdf", make_pdf("one", "two")),
        *form("PAN card.png", picture.getvalue()),
        *form("virus.pdf", b"MZ not a pdf"),
        *form("locked.pdf", secret.getvalue()),
        *form("broken.pdf", b"%PDF-1.7 rubbish"),
        *form("empty.pdf", b""),
    ]
    body = client.post("/api/documents", files=files).json()
    assert [(d["title"], d["doc_type"], d["expiry"]) for d in body["added"]] == [
        ("Udyam registration", "mse", "unknown"),
        ("PAN card", "pan", "none"),
    ]
    assert body["added"][0]["versions"][0]["pages"] == 2
    assert {r["filename"] for r in body["rejected"]} == {"virus.pdf", "locked.pdf", "broken.pdf", "empty.pdf"}
    assert "password" in next(r["error"] for r in body["rejected"] if r["filename"] == "locked.pdf")
    assert len(client.get("/api/documents").json()) == 2


def test_verify_needs_an_expiry_answer_and_changes_undo_it(client):
    doc = add(client)
    verify = {"verified": True, "version_no": 1}
    assert client.post(f"/api/documents/{doc['id']}/verify", json=verify).status_code == 400
    assert fill(client, doc, no_expiry=True, expires_on="2030-01-01").status_code == 422
    assert fill(client, doc, no_expiry=True).json()["expiry"] == "none"
    done = client.post(f"/api/documents/{doc['id']}/verify", json=verify).json()
    assert done["verified_by"] == "executive"
    assert fill(client, doc, no_expiry=True, title="ISO 9001").json()["verified_at"]  # only the name
    assert fill(client, doc, expires_on="2030-01-01").json()["verified_at"] is None


def test_new_version_keeps_the_old_file_and_asks_again(client):
    doc = add(client)
    fill(client, doc, expires_on="2030-01-01")
    new = client.post(f"/api/documents/{doc['id']}/versions", files=form("new.pdf", make_pdf("new")))
    assert new.status_code == 201
    assert (new.json()["version_no"], new.json()["expiry"]) == (2, "unknown")
    assert [v["filename"] for v in new.json()["versions"]] == ["new.pdf", "ISO certificate.pdf"]
    old = client.get(f"/api/documents/{doc['id']}/link?version=1").json()["url"]
    assert b"%PDF" in client.get(old).content[:10]
    stale = client.post(f"/api/documents/{doc['id']}/verify", json={"verified": True, "version_no": 1})
    assert stale.status_code == 400
    bad = client.post(f"/api/documents/{doc['id']}/versions", files=form("x.pdf", b"no"))
    assert bad.status_code == 400
    assert client.get("/api/documents").json()[0]["version_no"] == 2


def test_other_companies_and_viewers_cannot_touch_documents(client, login, make_user, admin, db):
    from app.models import Company

    doc = add(client)
    other = Company(name="Other")
    db.add(other)
    db.commit()
    stranger = login(make_user("manager", email="s@example.com", company_id=other.id))
    assert stranger.get("/api/documents").json() == []
    assert stranger.get(f"/api/documents/{doc['id']}/link").status_code == 404
    assert fill(stranger, doc).status_code == 404
    viewer = login(admin)  # an admin alone looks but does not prepare bids
    assert viewer.get("/api/documents").status_code == 200
    assert viewer.post("/api/documents", files=form("a.pdf", make_pdf("a"))).status_code == 403
    assert viewer.delete(f"/api/documents/{doc['id']}").status_code == 403
    assert login().get("/api/documents").status_code == 401


# --- requirements and matching ---------------------------------------------------------------------


def test_requirement_goes_from_missing_to_available(client, make_bid):
    bid = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=20))
    row = need(client, bid, "ISO 9001 certificate", "iso")
    assert row["status"] == "missing"
    doc = add(client)
    row = client.get(f"/api/bids/{bid.id}/requirements").json()[0]
    assert (row["status"], row["suggestion"]["id"]) == ("confirm", doc["id"])  # a person must agree
    row = confirm(client, row, doc)
    assert (row["status"], row["note"]) == ("available", "Expiry date not entered. Not verified")
    client.post(f"/api/documents/{doc['id']}/versions", files=form("v2.pdf", make_pdf("v2")))
    row = client.get(f"/api/bids/{bid.id}/requirements").json()[0]
    assert row["status"] == "confirm" and "new version" in row["note"]
    assert confirm(client, row, doc)["status"] == "available"
    client.delete(f"/api/documents/{doc['id']}")
    assert client.get(f"/api/bids/{bid.id}/requirements").json()[0]["status"] == "missing"


@pytest.mark.parametrize(
    ("days", "status"), [(-1, "expired"), (9, "expired"), (10, "available"), (400, "available")]
)
def test_document_must_be_valid_until_the_bid_closes(client, make_bid, days, status):
    bid = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=10))
    doc = fill(client, add(client), expires_on=(today() + timedelta(days=days)).isoformat()).json()
    assert confirm(client, need(client, bid, "ISO", "iso"), doc)["status"] == status


def test_broad_kinds_are_not_matched_on_kind_alone(client, make_bid):
    bid = make_bid("PREPARING")
    add(client, "No blacklisting undertaking.pdf")
    assert need(client, bid, "Warranty undertaking on letterhead", "undertaking")["status"] == "missing"
    assert need(client, bid, "Undertaking of no blacklisting", "undertaking")["status"] == "confirm"
    assert need(client, bid, "No blacklisting undertaking", "undertaking")["status"] == "confirm"


def test_a_shared_word_like_certificate_is_not_a_match(client, make_bid):
    bid = make_bid("PREPARING")
    add(client, "Turnover certificate 2025-26.pdf")
    assert need(client, bid, "ISO certificate", "iso")["status"] == "missing"


def test_the_paper_for_the_bids_own_product_is_suggested(client, make_bid):
    old = (today() - timedelta(days=1)).isoformat()
    towel = fill(client, add(client, "Past Performance - Towel.pdf"), expires_on=old).json()
    add(client, "past perfomance mattress pillow.pdf")
    sofa = add(client, "OEM Authorization Certificate - Sofa.pdf")
    linen = add(client, "OEM letter - Blind, Towel, Curtain.pdf")
    add(client, "OEM Authorization Certificate.pdf")
    bid = make_bid("PREPARING", title="Handloom Cotton Turkish Towels (V2),Hand Towel")
    # Even the expired one: the right product must be renewed, another product is no use.
    assert need(client, bid, "Past Performance", "past_performance")["suggestion"]["id"] == towel["id"]
    row = need(client, bid, "OEM Authorization Certificate", "oem_authorisation")
    assert (row["suggestion"]["id"], row["note"]) == (linen["id"], "Same kind: OEM authorisation")
    bid = make_bid("PREPARING", title="Sofa (V3)")
    row = need(client, bid, "OEM Authorization Certificate", "oem_authorisation")
    assert row["suggestion"]["id"] == sofa["id"]
    bid = make_bid("PREPARING", title="Handloom Blanket (V2)")
    row = need(client, bid, "OEM Authorization Certificate", "oem_authorisation")
    assert row["note"] == "Same kind: OEM authorisation. Check that it covers this product"


def test_office_proof_must_be_for_the_buyers_state(client, make_bid):
    bid = make_bid("PREPARING", state="Gujarat")
    doc = add(client, "Branch office proof.pdf")
    row = need(client, bid, "Proof of local office", "office_proof")
    assert row["status"] == "missing"
    fill(client, doc, state="gujarat")
    assert client.get(f"/api/bids/{bid.id}/requirements").json()[0]["status"] == "confirm"


def test_not_needed_needs_a_reason_and_is_logged(client, make_bid, db):
    bid = make_bid("PREPARING")
    row = need(client, bid, "OEM letter", "oem_authorisation")
    body = {"name": row["name"], "doc_type": row["doc_type"], "not_needed_reason": "  "}
    assert client.put(f"/api/requirements/{row['id']}", json=body).json()[0]["status"] == "missing"
    body["not_needed_reason"] = "We are the maker"
    assert client.put(f"/api/requirements/{row['id']}", json=body).json()[0]["status"] == "not_needed"
    assert db.query(AuditEvent).filter_by(action="requirement.changed", bid_id=bid.id).count() == 1


def test_paper_for_one_tender_is_not_offered_to_others(client, make_bid):
    first, second = make_bid("PREPARING"), make_bid("PREPARING")
    row = need(client, first, "Signed ATC letter", "atc_letter")
    done = client.post(f"/api/requirements/{row['id']}/upload", files=form("signed.pdf", make_pdf("s")))
    assert done.json()[0]["status"] == "available" and done.json()[0]["documents"][0]["this_bid_only"]
    paper = done.json()[0]["documents"][0]
    assert client.get(f"/api/documents/{paper['id']}").json()["expiry"] == "none"
    assert client.get("/api/documents").json() == []
    other = need(client, second, "Signed ATC letter", "atc_letter")
    assert other["status"] == "missing"
    stolen = client.put(
        f"/api/requirements/{other['id']}/documents",
        json={"document_ids": [done.json()[0]["documents"][0]["id"]]},
    )
    assert stolen.status_code == 400
    share = client.post(
        f"/api/requirements/{row['id']}/upload?share=true", files=form("b.pdf", make_pdf("b"))
    )
    assert len(share.json()[0]["documents"]) == 2
    assert len(client.get("/api/documents").json()) == 1


def test_missing_page_lists_only_tenders_we_work_on(client, make_bid):
    busy, new = make_bid("SHORTLISTED"), make_bid("NEW")
    make_bid("PREPARING")
    for bid in (busy, new):
        need(client, bid, "ISO", "iso")
    need(client, busy, "Optional brochure", "other", mandatory=False)
    page = client.get("/api/requirements?status=unsettled").json()
    assert [b["bid_id"] for b in page["items"]] == [busy.id]
    assert [r["name"] for r in page["items"][0]["items"]] == ["ISO"]
    assert page["without_list"] == 1
    summary = client.get("/api/requirements/missing-summary").json()
    assert summary == {
        "total": 1,
        "required": 1,
        "available": 0,
        "missing": 1,
        "awaiting": 0,
        "packages": 0,
        "kinds": [{"doc_type": "iso", "type_label": "ISO certificate", "tenders": 1}],
    }
    assert client.get("/api/requirements").json()["items"][0]["total"] == 2


# --- letter ----------------------------------------------------------------------------------------


def test_letter_is_printed_unsigned_and_asks_for_the_signed_copy(client, login, admin, make_bid):
    bid = make_bid("PREPARING", organisation="Test <b>Buyer</b> & Co", title="Sofa")
    draft = client.get(f"/api/bids/{bid.id}/letter").json()
    assert not draft["saved"] and bid.bid_number in draft["body"]
    assert client.get(f"/api/bids/{bid.id}/letter.pdf").status_code == 404
    text = {"title": draft["title"], "body": draft["body"] + "\nदो साल की वारंटी ₹500"}
    assert client.put(f"/api/bids/{bid.id}/letter", json=text).json()["saved"]
    client.put(f"/api/bids/{bid.id}/letter", json=text)
    rows = client.get(f"/api/bids/{bid.id}/requirements").json()
    assert [(r["doc_type"], r["status"]) for r in rows] == [("atc_letter", "missing")]
    assert client.get(f"/api/bids/{bid.id}/letter.pdf").status_code == 409  # no letterhead yet
    assert client.put("/api/letterhead", json={"name": "Us"}).status_code == 403
    boss = login(admin)
    assert boss.post("/api/letterhead/logo", files=form("l.pdf", make_pdf("x"))).status_code == 400
    head = {"name": "Our Company", "address": "1 Road, Surat", "contact": "98000", "gstin": "24AAAAA0000A1Z5"}
    assert boss.put("/api/letterhead", json=head).status_code == 200
    logo = io.BytesIO()
    Image.new("RGBA", (300, 100), (200, 0, 0, 120)).save(logo, "PNG")
    assert boss.post("/api/letterhead/logo", files=form("l.png", logo.getvalue())).json()["has_logo"]
    pdf = PdfReader(io.BytesIO(client.get(f"/api/bids/{bid.id}/letter.pdf").content))
    words = pdf.pages[0].extract_text()
    assert "Our Company" in words and "<b>Buyer</b>" in words and "sign and stamp" in words


# --- package ---------------------------------------------------------------------------------------


def test_package_joins_confirmed_documents_by_section(client, make_bid, db):
    bid = make_bid("PREPARING")
    url = f"/api/bids/{bid.id}/packages"
    assert client.post(url).status_code == 409
    turnover = add(client, "Turnover certificate.pdf", "TURNOVER")
    sheet = client.post(
        "/api/documents", files=form("Balance sheet.pdf", make_pdf("SHEET 1", "SHEET 2"))
    ).json()["added"][0]
    picture = io.BytesIO()
    Image.new("RGB", (900, 300), "white").save(picture, "JPEG")
    udyam = client.post("/api/documents", files=form("Udyam.jpg", picture.getvalue())).json()["added"][0]
    first = need(client, bid, "Bidder turnover", "turnover")
    second = need(client, bid, "Audited balance sheet", "balance_sheet")
    third = need(client, bid, "MSE", "mse")
    need(client, bid, "Brochure", "other", mandatory=False)
    confirm(client, first, turnover)
    blocked = client.post(url)
    assert blocked.status_code == 409 and "Audited balance sheet" in blocked.json()["detail"]
    confirm(client, second, sheet, turnover)  # the same paper twice in a section is added once
    confirm(client, third, udyam)
    made = client.post(url)
    assert made.status_code == 201, made.text
    package = made.json()["items"][0]
    assert (package["version_no"], package["pages"], package["document_count"]) == (1, 4, 3)
    assert package["current"]
    assert [(s["name"], s["pages"]) for s in package["sections"]] == [
        ("Bidder turnover", 3), ("MSE or Startup relaxation", 1)
    ]  # fmt: skip
    db.expire_all()
    assert db.get(Bid, bid.id).documents_ready_at
    assert client.post(url).status_code == 409  # nothing changed
    counts = client.get("/api/requirements/missing-summary").json()
    keys = ("required", "available", "missing", "awaiting", "packages")
    assert [counts[k] for k in keys] == [3, 3, 0, 0, 1]

    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/packages/{package['id']}/zip").content))
    assert archive.namelist() == ["01 Bidder turnover.pdf", "02 MSE or Startup relaxation.pdf"]
    joined = PdfReader(io.BytesIO(archive.read("01 Bidder turnover.pdf")))
    assert len(joined.pages) == 3 and "SHEET" in "".join(p.extract_text() for p in joined.pages)
    link = client.get(f"/api/packages/{package['id']}/files/{package['sections'][0]['file_id']}/link")
    assert client.get(link.json()["url"]).content[:4] == b"%PDF"
    assert client.get(f"/api/packages/{package['id']}/files/999999/link").status_code == 404

    client.post(f"/api/documents/{turnover['id']}/versions", files=form("t2.pdf", make_pdf("T2")))
    db.expire_all()
    assert db.get(Bid, bid.id).documents_ready_at is None
    assert not client.get(url).json()["items"][0]["current"]
    assert not client.get("/api/packages").json()[0]["current"]
    for row in client.get(f"/api/bids/{bid.id}/requirements").json()[:2]:
        client.put(
            f"/api/requirements/{row['id']}/documents",
            json={"document_ids": [d["id"] for d in row["documents"]]},
        )
    again = client.post(url).json()["items"]
    assert [(p["version_no"], p["current"]) for p in again] == [(2, True), (1, False)]


def test_expired_document_blocks_the_package(client, make_bid):
    bid = make_bid("PREPARING")
    doc = fill(client, add(client), expires_on=(today() - timedelta(days=1)).isoformat()).json()
    confirm(client, need(client, bid, "ISO", "iso", mandatory=False), doc)
    assert client.post(f"/api/bids/{bid.id}/packages").status_code == 409


def test_files_are_never_deleted_when_a_document_is_removed(client, db):
    doc = add(client)
    assert client.delete(f"/api/documents/{doc['id']}").status_code == 204
    assert client.get(f"/api/documents/{doc['id']}/link").status_code == 200
    assert db.get(CompanyDocument, doc["id"]).archived_at


# --- report ----------------------------------------------------------------------------------------


def test_report_counts_each_tender_once(client, login, manager, make_bid):
    won = make_bid("FINANCIAL_EVALUATION")
    out = make_bid("NEW", title="=HYPERLINK(1)")

    def move(who, bid, action, status, reason=None):
        body = {"action": action, "from_status": status, "reason": reason}
        assert who.post(f"/api/bids/{bid.id}/transition", json=body).status_code == 200

    body = {"won": True, "decided_on": today().isoformat(), "order_value": "150000.50"}
    assert client.post(f"/api/bids/{won.id}/result/final", json=body).status_code == 200
    for _ in range(2):
        move(client, out, "exclude", "NEW", "Too  far")
        move(client, out, "restore", "FILTERED_OUT")
    report = client.get("/api/reports?period=30").json()
    assert (report["added"], report["won"], report["turned_down"]) == (2, 1, 1)
    assert (report["won_value"], report["reasons"]) == ("150000.50", [{"reason": "Too far", "tenders": 1}])
    text = client.get("/api/reports/tenders.csv?view=all&period=all").content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text and today().strftime("%d-%m-%Y") in text
