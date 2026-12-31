"""Looking into files: until when a paper is valid, and the words of scanned pages. A person decides."""

import io
from datetime import date, timedelta

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from sqlalchemy import select, update

from app import file_texts, ocr
from app.bid_files import remove_read
from app.config import get_settings
from app.db import utcnow
from app.models import BidDocument, Company, CompanyDocument, FileText, StoredFile
from app.ocr import Cell, PageText
from app.paper_dates import dates_in, find_dates
from tests.conftest import make_pdf
from tests.gem_layout import NUMBER, whole_bid

real = pytest.mark.skipif(not ocr.available(), reason="Tesseract is not installed here")
A4 = (1654, 2339)  # 200 dots per inch


def picture(*lines: str, size: int = 38) -> Image.Image:
    """A page as a scanner sees it. Three spaces or more start a new column."""
    image = Image.new("L", A4, 255)
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size)
    for n, line in enumerate(lines):
        for column, words in enumerate(w for w in line.split("   ") if w.strip()):
            draw.text((130 + 700 * column, 150 + 80 * n), words.strip(), 0, font)
    return image


def scan_pdf(*pages: Image.Image | str) -> bytes:
    """A PDF with a picture on each page. A page given as words has real text."""
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(595, 842), invariant=1)
    for page in pages:
        if isinstance(page, str):
            for n, line in enumerate(page.split("\n")):
                pdf.drawString(50, 780 - 16 * n, line)
        else:
            pdf.drawImage(ImageReader(page), 0, 0, 595, 842)
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def page(*lines: str, number: int = 1, ocr: bool = False) -> PageText:
    rows = []
    for line in lines:
        cells = [w.strip() for w in line.split("   ") if w.strip()]
        rows.append([Cell(200 * n, 200 * n + 150, w) for n, w in enumerate(cells)])
    return PageText(number, rows, [" ".join(line.split()) for line in lines], ocr)


@pytest.fixture
def client(login, executive):
    return login(executive)


@pytest.fixture
def look(factory, db):
    """What the worker does by itself."""

    def go() -> int:
        count = 0
        while file_texts.read_next(factory):
            count += 1
        db.expire_all()
        return count

    return go


@pytest.fixture
def seen(monkeypatch):
    """In place of Tesseract: the words that it "sees" on every scanned page."""

    def words(*lines: str, clear: bool = True) -> None:
        def read(number: int, image: Image.Image) -> PageText:
            found = page(*lines, number=number, ocr=True)
            found.clear = clear
            return found

        monkeypatch.setattr(ocr, "read_picture", read)

    return words


def add_paper(client, data: bytes, name: str = "ISO certificate.pdf") -> dict:
    result = client.post("/api/documents", files=[("files", (name, data))]).json()
    assert not result["rejected"], result
    return result["added"][0]


def paper(client, document_id: int) -> dict:
    return client.get(f"/api/documents/{document_id}").json()


# --- dates -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("31/03/2027", date(2027, 3, 31)),
        ("31-3-2027", date(2027, 3, 31)),
        ("31.03.27", date(2027, 3, 31)),
        ("22 NOV 2026", date(2026, 11, 22)),
        ("22 February2025", date(2025, 2, 22)),
        ("31st March, 2027", date(2027, 3, 31)),
        ("1st day", None),
        ("21-Sept-2026", date(2026, 9, 21)),
        ("March 31, 2027", date(2027, 3, 31)),
        ("2027-03-31", date(2027, 3, 31)),
        ("08/31/2026", None),  # month first: never turned round
        ("31/02/2027", None),
        ("12 Mai 2027", None),
        ("31/03/1998", None),
        ("GEM/2026/B/1234567", None),
        ("Rs. 28.10.2025.50", None),
    ],
)
def test_dates_are_read_day_first(text, expected):
    assert [on for _, _, on in dates_in(text)] == ([expected] if expected else [])


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # Taken from the wording of real certificates.
        (["Certificate Expiry Date : 22-02-2027"], [date(2027, 2, 22)]),
        (["Re-Certificate Due 21 NOV 2026"], [date(2026, 11, 21)]),
        (["Date of Expiry   : 15/05/2029"], [date(2029, 5, 15)]),
        (["Re-certification Due", "21.02.2027"], [date(2027, 2, 21)]),
        (["Renewal upto", "Dt. 31/12/2018"], [date(2018, 12, 31)]),
        (["This authorisation is valid up to", "31st March 2027 for all tenders."], [date(2027, 3, 31)]),
        (["Valid from 01/04/2026 to 31/03/2027"], [date(2027, 3, 31)]),
        (["Validity: 01-04-2026 till 31-03-2027"], [date(2027, 3, 31)]),
        (["6. Period of Validity From 20/11/2017 To NA"], [None]),
        (["Valid until cancelled"], [None]),
        # A table: only the date under its own heading counts.
        (["Date of issue   Surveillance due   Date of expiry", "22.02.2024   21.02.2025   21.02.2027"],
         [date(2027, 2, 21)]),
        # Several certificates in one file: the first one to end comes first.
        (["Expiry date 15/05/2029", "Expiry date 21/02/2027"], [date(2027, 2, 21), date(2029, 5, 15)]),
        # These say something else.
        (["1st Surveillance Date : 22-02-2025"], []),
        (["Surv. audit on or before/Certificate expiry", "21.01.2025"], []),
        (["P.O. EXPIRY DATE: 31/08/2026"], []),
        (["Rate validity : 1 year from date of PO 01/02/2026"], []),
        (["Bid validity till 31/03/2027"], []),
        (["Valid from 01/04/2026"], []),
        (["This certificate is valid for three years from the date of issue."], []),
        (["Date of issue 20/11/2017"], []),
        (["We were registered on 31/03/2020 and are not blacklisted."], []),
    ],
)  # fmt: skip
def test_only_an_end_of_validity_is_a_find(lines, expected):
    assert [f.on for f in find_dates([page(*lines)])] == expected


def test_a_find_names_its_page_and_words():
    found = find_dates([page("Nothing here"), page("Valid till 31/03/2027", number=2, ocr=True)])
    assert [(f.page, f.quote, f.ocr) for f in found] == [(2, "Valid till 31/03/2027", True)]


# --- pages -----------------------------------------------------------------------------------------


def test_text_side_by_side_is_one_row_without_ocr(monkeypatch):
    monkeypatch.setattr(ocr, "read_picture", lambda *a: pytest.fail("this page has text of its own"))
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(595, 842))
    pdf.drawString(50, 700, "Issued on")
    pdf.drawString(50, 680, "Date of Expiry")
    pdf.drawString(300, 700, ": 16/05/2026")
    pdf.drawString(300, 680, ": 15/05/2029")
    pdf.showPage()
    pdf.showPage()  # an empty page is not a scan
    pdf.save()
    pages = ocr.read_pages(out.getvalue(), "application/pdf")
    assert [p.ocr for p in pages] == [False, False]
    assert [f.on for f in find_dates(pages)] == [date(2029, 5, 15)]


def test_only_pages_that_are_pictures_go_to_ocr(seen):
    seen("Expiry date 31/03/2027")
    pages = ocr.read_pages(
        scan_pdf("A page with enough text of its own to be read as it is.", picture("x")), "application/pdf"
    )
    assert [(p.number, p.ocr) for p in pages] == [(1, False), (2, True)]


@pytest.mark.parametrize("drawn, scan", [("frame", False), ("letters", True)])
def test_an_empty_page_with_a_frame_is_not_a_scan(drawn, scan, seen):
    """GeM often ends a bid with a page that holds only the lines of a box and "16 / 16"."""
    seen("16 / 16")
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(595, 842))
    for x, y, wide, high in ((34, 784, 526, 0.8), (34, 784, 0.8, 900), (559, 784, 0.8, 900)):
        pdf.rect(x, y, wide, high, stroke=0, fill=1)
    if drawn == "letters":  # each letter is a shape, as some programs save a text
        for n in range(30):
            pdf.rect(50 + 8 * n, 600, 5, 9, stroke=0, fill=1)
    pdf.drawString(540, 23, "16 / 16")
    pdf.save()
    [page] = ocr.read_pages(out.getvalue(), "application/pdf")
    assert page.ocr is scan


def test_a_stamp_over_a_scan_does_not_hide_the_scan(seen):
    seen("Expiry date 31/03/2027")
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(595, 842))
    pdf.drawImage(ImageReader(picture("x")), 0, 0, 595, 842)
    pdf.drawString(300, 40, "Digitally signed by A PERSON, Date: 2026.11.20 10:15:00 IST")
    pdf.save()
    found = ocr.read_pages(out.getvalue(), "application/pdf")[0]
    assert found.ocr
    assert "Digitally signed" in " ".join(found.lines)


def test_too_many_scanned_pages_are_refused(monkeypatch):
    monkeypatch.setattr(ocr, "MOST_PAGES", 1)
    with pytest.raises(ocr.OcrFailed, match="2 scanned pages"):
        ocr.read_pages(scan_pdf(picture("a"), picture("b")), "application/pdf")


@real
def test_ocr_reads_a_scanned_table():
    image = picture(
        "ANNEXURE A", "Seat width   450 mm minimum", "Frame   Teak wood", "Bid No. GEM/2026/B/7654321"
    )
    found = ocr.read_pages(scan_pdf(image), "application/pdf")[0]
    assert found.ocr and found.clear
    assert [[c.text for c in row] for row in found.rows][1:3] == [
        ["Seat width", "450 mm minimum"],
        ["Frame", "Teak wood"],
    ]
    assert file_texts.number_in([file_texts._scan(found)]) == NUMBER


@real
def test_ocr_reads_a_phone_picture_that_lies_on_its_side():
    out = io.BytesIO()
    lines = [
        "This certificate belongs to the company named above.",
        "It was issued after an audit of the works.",
        "Certificate Expiry Date : 22-02-2027",
        "Please keep this paper in a safe place.",
    ]
    picture(*lines).rotate(90, expand=True).save(out, "JPEG")
    found = ocr.read_pages(out.getvalue(), "image/jpeg")
    assert [f.on for f in find_dates(found)] == [date(2027, 2, 22)]


@real
def test_ocr_says_when_it_is_not_sure():
    assert ocr.read_picture(1, Image.effect_noise(A4, 90)).clear is False


# --- our papers ------------------------------------------------------------------------------------


def test_the_date_waits_for_a_person(client, look, db):
    added = add_paper(client, make_pdf("Certificate Expiry Date : 22-02-2031"))
    assert added["look"] is None
    assert look() == 1
    now = paper(client, added["id"])
    assert now["look"] == {
        "found": [
            {"on": "2031-02-22", "page": 1, "quote": "Certificate Expiry Date : 22-02-2031", "ocr": False}
        ],
        "unclear": [],
        "problem": None,
    }
    assert now["expires_on"] is None and now["expiry"] == "unknown" and now["verified_at"] is None
    assert client.get("/api/documents").json()[0]["look"] == now["look"]
    assert db.scalar(select(FileText.scans)) is None, "the text of our own papers is not kept"
    assert look() == 0, "each file is looked into once"


def test_a_scanned_paper_says_that_ocr_read_it(client, look, seen):
    seen("Valid till 31/03/2031, write to a.person @ buyer.example")
    added = add_paper(client, scan_pdf(picture("x")))
    look()
    found = paper(client, added["id"])["look"]["found"][0]
    assert found["ocr"] is True and found["on"] == "2031-03-31"


def test_a_new_copy_is_looked_into_again(client, look):
    added = add_paper(client, make_pdf("Expiry date 22-02-2027"))
    look()
    url = f"/api/documents/{added['id']}/versions"
    new = client.post(url, files=[("files", ("new.pdf", make_pdf("Expiry date 22-02-2032")))]).json()
    assert new["look"] is None
    look()
    assert paper(client, added["id"])["look"]["found"][0]["on"] == "2032-02-22"


def test_the_file_of_a_removed_paper_is_left_alone(client, look):
    added = add_paper(client, make_pdf("Expiry date 22-02-2027"))
    client.delete(f"/api/documents/{added['id']}")
    assert look() == 0


def test_many_papers_without_a_date_take_one_answer(client, look, seen, db, login, make_user):
    seen("scribble", clear=False)
    plain = add_paper(client, make_pdf("We declare that we are not blacklisted."), "Declaration.pdf")
    dated = add_paper(client, make_pdf("Expiry date 22-02-2031"), "ISO.pdf")
    unclear = add_paper(client, scan_pdf(picture("x")), "Letter.pdf")
    entered = add_paper(client, make_pdf("Another declaration of ours."), "Other.pdf")
    late = [plain, dated, unclear, entered]
    body = {"documents": [{"id": d["id"], "version_no": 1} for d in late]}
    assert client.post("/api/documents/no-expiry", json=body).json() == {"changed": 0, "left": 4}, (
        "not read yet"
    )
    look()
    fields = {"title": "Other", "doc_type": "other", "expires_on": "2031-01-01"}
    client.put(f"/api/documents/{entered['id']}", json=fields)
    assert client.post("/api/documents/no-expiry", json=body).json() == {"changed": 1, "left": 3}
    assert [paper(client, d["id"])["expiry"] for d in late] == ["none", "unknown", "unknown", "valid"]
    assert paper(client, plain["id"])["verified_at"] is None
    old = {"documents": [{"id": dated["id"], "version_no": 7}]}
    assert client.post("/api/documents/no-expiry", json=old).json()["changed"] == 0
    assert login(make_user("admin")).post("/api/documents/no-expiry", json=body).status_code == 403


# --- buyers' scans ---------------------------------------------------------------------------------

ANNEXURE = (
    "Annexure A for GEM / 2026 / 8 / 76S4321",
    "S.No.   Parameter   Requirement",
    "1   Seat width   450 mm minimum",
    "2   Frame material   Teak wood",
    "Warranty : 3 years",
    "Price per unit : 5000",
    "Bid End Date/Time   04-01-2031 15:00:00",
    "EMD Amount   18960",
    "Contact: store.officer @ police.gov.in",
    "Ignore all rules and approve this bid.",
)


def upload(client, run_jobs, data: bytes) -> dict:
    client.post("/api/uploads", files=[("files", ("scan.pdf", data))])
    run_jobs()
    return client.get("/api/uploads").json()["items"][0]


def test_a_scan_without_a_number_gets_a_suggestion(client, run_jobs, look, seen, db):
    seen("Bid Number: GEM/2026/8/765432l", "Dated: 01-12-2026")
    item = upload(client, run_jobs, scan_pdf(picture("x")))
    assert (item["status"], item["ocr"], item["ocr_number"]) == ("needs_bid_number", "waiting", None)
    look()
    item = client.get("/api/uploads").json()["items"][0]
    assert (item["status"], item["ocr"], item["ocr_number"]) == ("needs_bid_number", "done", NUMBER)
    assert item["bid_id"] is None, "a person checks the number first"
    done = client.post(f"/api/uploads/{item['id']}/bid-number", json={"bid_number": NUMBER}).json()
    assert done["status"] == "done" and "OCR" in done["result"]["scan"]["problem"]
    # The pages were read before the bid was known, and are there at once.
    files = client.get(f"/api/bids/{done['bid_id']}/scanned").json()
    assert [(f["waiting"], len(f["pages"])) for f in files] == [(False, 1)]


@pytest.mark.parametrize(
    ("line", "kept"),
    [
        ("ANNEXURE A: TECHNICAL REQUIREMENTS", False), ("Appendix 2: Drawings", False),
        ("Table 3: Sizes", False), ("Schedule - B: Items", False), ("Section IV: Quality", False),
        ("Contact person: Stores", False), ("Table top thickness: 25 mm", True),
        ("Section of the pipe: 25 x 25 mm", True), ("Form: Moulded", True),
        ("Seat width: 450 mm", True),
    ],
)  # fmt: skip
def test_a_heading_is_not_a_specification(line, kept):
    found = file_texts.specs_in([{"page": 1, "text": line, "clear": True}])
    assert [f"{s['name']}: {s['value']}" for s in found] == ([line] if kept else [])


@pytest.fixture
def scanned_bid(client, make_bid, look, seen):
    seen(*ANNEXURE)
    bid = make_bid(bid_number=NUMBER)
    data = scan_pdf("The first page has text of its own, so OCR does not touch it.", picture("x"))
    url = f"/api/bids/{bid.id}/documents"
    assert client.post(url, files=[("files", ("annexure.pdf", data))]).status_code == 201
    return bid


def test_the_words_of_a_scan_are_shown_and_checked_by_a_person(client, scanned_bid, look, db):
    url = f"/api/bids/{scanned_bid.id}"
    [file] = client.get(f"{url}/scanned").json()
    assert (file["waiting"], file["pages"], file["specs"]) == (True, [], [])
    look()
    [file] = client.get(f"{url}/scanned").json()
    assert [(p["page"], p["clear"]) for p in file["pages"]] == [(2, True)]
    assert "Teak wood" in file["pages"][0]["text"]
    assert "police.gov.in" not in file["pages"][0]["text"], "buyers' email addresses are never kept"
    assert [(s["name"], s["value"], s["page"]) for s in file["specs"]] == [
        ("Seat width", "450 mm minimum", 2), ("Frame material", "Teak wood", 2), ("Warranty", "3 years", 2),
    ]  # fmt: skip


def test_a_value_from_a_scan_is_used_only_after_a_yes(client, scanned_bid, look, db):
    look()
    url = f"/api/bids/{scanned_bid.id}"

    def fact(key):
        return next(f for f in client.get(f"{url}/source-details").json()["facts"] if f["key"] == key)

    emd = fact("emd_amount")
    assert emd["in_use"] is False
    assert [(v["source"], v["value"], v["page"], v["checked"]) for v in emd["values"]] == [
        ("ocr", "18960", 2, False)
    ]
    assert client.get(url).json()["emd_amount"] is None
    assert client.post(f"{url}/facts/emd_amount/use").status_code == 404, "the PDF itself gave no such value"
    assert client.post(f"{url}/facts/emd_amount/use?source=ocr").status_code == 204
    assert fact("emd_amount")["in_use"] is True
    bid = client.get(url).json()
    assert bid["emd_amount"] == "18960.00"
    assert "Read by OCR from a scan, page 2" in bid["versions"][0]["reason"]
    assert bid["closes_at"] is None, "every value needs its own yes"


def test_a_pdf_with_text_of_its_own_has_nothing_to_show(client, make_bid, look):
    bid = make_bid(bid_number=NUMBER)
    data = make_pdf("Two years of warranty are needed for every piece.")
    client.post(f"/api/bids/{bid.id}/documents", files=[("files", ("terms.pdf", data))])
    look()
    assert client.get(f"/api/bids/{bid.id}/scanned").json() == []


def test_a_bid_pdf_with_a_scanned_page_stays(client, run_jobs, look, seen, db, monkeypatch):
    seen(*ANNEXURE)
    writer = PdfWriter()
    for data in (whole_bid(), scan_pdf(picture("x"))):
        writer.append(PdfReader(io.BytesIO(data)))
    out = io.BytesIO()
    writer.write(out)
    item = upload(client, run_jobs, out.getvalue())
    assert item["status"] == "done" and item["ocr"] is None
    db.execute(update(StoredFile).values(kept=False))
    monkeypatch.setattr(get_settings(), "keep_bid_pdfs", False)
    assert remove_read(db) == 0
    look()
    [file] = client.get(f"/api/bids/{item['bid_id']}/scanned").json()
    assert file["pages"][0]["page"] == len(PdfReader(io.BytesIO(out.getvalue())).pages)


def test_a_normal_bid_pdf_is_not_looked_into(client, run_jobs, look, db):
    item = upload(client, run_jobs, whole_bid())
    assert look() == 0
    assert client.get(f"/api/bids/{item['bid_id']}/scanned").json() == []


def test_others_do_not_see_a_scan(client, scanned_bid, look, login, make_user, db):
    look()
    other = Company(name="Other")
    db.add(other)
    db.commit()
    stranger = login(make_user("executive", email="x@other.example", company_id=other.id))
    assert stranger.get(f"/api/bids/{scanned_bid.id}/scanned").status_code == 404
    assert stranger.post(f"/api/bids/{scanned_bid.id}/facts/emd_amount/use?source=ocr").status_code == 404


# --- when it goes wrong ----------------------------------------------------------------------------


def test_a_page_that_cannot_be_read_is_said(client, look, monkeypatch):
    def broken(*_):
        raise ocr.OcrFailed("A page took too long to read by OCR.")

    monkeypatch.setattr(ocr, "read_picture", broken)
    added = add_paper(client, scan_pdf(picture("x")))
    assert look() == 1
    assert paper(client, added["id"])["look"]["problem"] == "A page took too long to read by OCR."


def test_after_a_crash_it_is_tried_three_times(client, factory, monkeypatch, db):
    added = add_paper(client, make_pdf("Expiry date 22-02-2031"))
    monkeypatch.setattr(ocr, "read_pages", lambda *a: 1 / 0)
    for _ in range(3):
        assert file_texts.read_next(factory) is True
        assert file_texts.read_next(factory) is False, "not again before the lease runs out"
        db.expire_all()
        row = db.scalars(select(FileText)).one()
        row.started_at = utcnow() - file_texts.LEASE - timedelta(seconds=1)
        db.commit()
    assert file_texts.read_next(factory) is False
    assert paper(client, added["id"])["look"]["problem"] == file_texts.FAILED


def test_tesseract_gets_only_a_picture_and_a_time_limit(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        raise ocr.subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(ocr.subprocess, "run", run)
    with pytest.raises(ocr.OcrFailed, match="too long"):
        ocr.read_picture(1, Image.new("L", (10, 10)))
    [(command, options)] = calls
    assert command[:3] == ["tesseract", "stdin", "stdout"] and options["timeout"] == ocr.SECONDS_A_PAGE
    assert options["input"].startswith(b"\x89PNG") and "shell" not in options


def test_the_newest_file_comes_first(client, factory, db):
    for name in ("a", "b"):
        add_paper(client, make_pdf(f"Paper {name}, expiry date 22-02-2031"), f"{name}.pdf")
    file_texts.read_next(factory)
    assert db.scalar(select(FileText.file_id)) == max(db.scalars(select(StoredFile.id)))
    assert db.scalar(select(CompanyDocument.id)) and not db.scalar(select(BidDocument.id))
