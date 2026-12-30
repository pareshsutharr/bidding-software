"""Checks over every address of the API, so that a new one cannot forget them, and the login limits."""

import re
import sys
import time
import tomllib
import zipfile
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import Request
from PIL import Image
from reportlab.lib.utils import ImageReader
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import bootstrap, documents, pdfs, scoring, security, worker
from app.bids import lock_bid
from app.config import Settings, get_settings
from app.db import connection_options, engine, utcnow
from app.errors import AppError
from app.llm import AiError
from app.main import app
from app.models import (
    AuditEvent,
    Bid,
    BidDocument,
    Clarification,
    Company,
    DataSource,
    Keyword,
    LoginFailure,
    RateVersion,
    StoredFile,
    SubmissionPackage,
    UploadItem,
    User,
    UserSession,
)
from app.reading import Pages
from app.routes import auth
from app.routes.auth import address_of
from app.security import hash_password, network_of
from tests.conftest import PASSWORD, make_pdf

PUBLIC = {
    ("post", "/api/auth/login"),
    ("post", "/api/auth/logout"),
    ("get", "/api/health"),
}
ROUTES = [
    (method, path, spec)
    for path, methods in app.openapi()["paths"].items()
    for method, spec in methods.items()
    if (method, path) not in PUBLIC
]
NAMES = [f"{method} {path}" for method, path, _ in ROUTES]
SOON = (utcnow() + timedelta(days=3)).isoformat()
TODAY = utcnow().date().isoformat()
LINE = {"title": "Chair", "quantity": "5"}
SUBMISSION = {"submitted_at": utcnow().isoformat(), "reference": "REF-1", "total": "10"}
BODIES = {
    "FactIn": {"value": "x"},
    "RequirementIn": {"name": "ISO", "doc_type": "iso"},
    "LinksIn": {"document_ids": []},
    "SeenIn": {"items": [{"requirement_id": 1, "document_id": 1, "version_no": 1}]},
    "AcceptIn": {},
    "AsAskedIn": {"lines": [{"line_id": 1, "quantity": "5"}]},
    "DailyIn": {"on": False},
    "LetterIn": {"title": "Letter", "body": "Text of the letter"},
    "ItemIn": {"code": "C1", "name": "Chair"},
    "PurchaseIn": {"purchase": "1"},
    "LineIn": LINE,
    "StartIn": {"from": "tender"},
    "ConfirmIn": {"item_id": 1, "fingerprint": "x" * 64, "quantity": "5", "results": []},
    "ProposeIn": {"rates": [{"line_id": 1, "rate": "1"}]},
    "ApproveIn": {},
    "RejectIn": {"reason": "Too low"},
    "CostsIn": {"lines": [{"line_id": 1}]},
    "SubmissionIn": SUBMISSION,
    "CorrectionIn": SUBMISSION | {"reason": "Wrong time"},
    "TechnicalIn": {"qualified": True, "decided_on": TODAY},
    "BiddersIn": {"ours": {"total": "10", "rank": 1}, "others": []},
    "FinalIn": {"won": True, "decided_on": TODAY},
    "ClarificationIn": {"question": "Why?", "due_at": SOON},
    "AnswerIn": {"answered": True},
    "EditIn": {"from_version": 1, "reason": "Fix it", "title": "Stolen"},
    "TransitionIn": {"action": "shortlist", "from_status": "NEW", "reason": "x"},
    "AssignIn": {"owner_id": None},
    "PriorityIn": {"priority": "high"},
    "BidNumberIn": {"bid_number": "GEM/2026/B/7654321"},
    "KeywordIn": {"text": "sofa"},
    "DocumentIn": {"title": "ISO", "doc_type": "iso", "no_expiry": True},
    "VerifyIn": {"verified": True, "version_no": 1},
    "UserPatch": {"name": "Stolen"},
    "LoginRules": {"phone_code_for": "nobody"},
    "ProofIn": {"password": "x"},
    "CodeIn": {"code": "123456"},
    "DownloadsIn": {"enabled": False},
    "ApifyIn": {"enabled": False, "daily_limit_usd": "1", "monthly_limit_usd": "1"},
    "SourcePatch": {"enabled": True, "interval_minutes": None},
}

TAKES_FILES = ("/documents", "/upload", "/acknowledgement", "/versions")


def content(spec):
    return spec.get("requestBody", {}).get("content", {})


@pytest.mark.parametrize(("method", "path", "spec"), ROUTES, ids=NAMES)
def test_every_address_needs_a_login(login, method, path, spec):
    url = re.sub(r"\{\w+\}", "1", path)
    body = {"json": {}} if "application/json" in content(spec) else {}
    assert login().request(method, url, **body).status_code == 401


@pytest.fixture
def theirs(db, company, login, make_user, make_bid):
    """One real thing of every kind that an address can name."""
    owner = make_user("executive", "manager", "admin", email="owner@example.com")
    client = login(owner)
    bid = make_bid("PREPARING", closes_at=utcnow() + timedelta(days=3), owner_id=owner.id)

    def post(url, **body):
        response = client.post(url, **body)
        assert response.status_code < 300, (url, response.text)
        return response.json() if response.content else None

    requirement = post(f"/api/bids/{bid.id}/requirements", json=BODIES["RequirementIn"])[0]
    line = post(f"/api/bids/{bid.id}/lines", json=LINE)["lines"][0]
    item = post("/api/catalogue", json=BODIES["ItemIn"])
    pdf = ("iso.pdf", make_pdf("ISO"), "application/pdf")
    document = post("/api/documents", files={"files": pdf})["added"][0]
    post(
        "/api/past-prices", json={"item_name": "Chair", "quantity": "5", "decided_on": TODAY, "l1_rate": "9"}
    )
    post("/api/keywords", json=BODIES["KeywordIn"])
    file = db.scalars(select(StoredFile)).first()
    mine = {"company_id": company.id}
    by = {"created_by": owner.id}
    section = {"name": "All", "file_id": file.id, "filename": "a.pdf", "pages": 1, "size_bytes": 1}
    rows = {
        "package_id": SubmissionPackage(
            **mine, **by, bid_id=bid.id, version_no=1, pages=1, document_count=1,
            sections=[section | {"documents": []}], fingerprint="x",
        ),
        "row_id": Clarification(**mine, **by, bid_id=bid.id, question="Why?", due_at=utcnow()),
        "item_upload": UploadItem(
            **mine, **by, file_id=file.id, filename="a.pdf", kind="bid_pdf", status="failed"
        ),
        "version_id": RateVersion(
            **mine, **by, bid_id=bid.id, version_no=1, lines=[], total=9, fingerprint="x"
        ),
        "source_id": DataSource(**mine, kind="mock", name="Mock", config={}),
    }  # fmt: skip
    db.add_all([*rows.values(), BidDocument(**mine, bid_id=bid.id, file_id=file.id)])
    db.commit()
    return client, {
        "bid_id": bid.id,
        "requirement_id": requirement["id"],
        "line_id": line["id"],
        "item_id": item["id"],
        "document_id": document["id"],
        "past_id": client.get("/api/past-prices").json()["items"][0]["id"],
        "keyword_id": db.scalar(select(Keyword.id)),
        "file_id": file.id,
        "user_id": owner.id,
        "key": "brand_required",
        **{name: row.id for name, row in rows.items()},
    }


def test_no_address_reaches_another_company(theirs, db, make_user, login):
    owner, ids = theirs
    other = Company(name="Other")
    db.add(other)
    db.commit()
    stranger = login(make_user("executive", "manager", "admin", email="x@example.com", company_id=other.id))
    count, wrong, unreal = 0, [], []
    for method, path, spec in ROUTES:
        names = re.findall(r"\{(\w+)\}", path)
        # "kind" is one of the two price sheets of one's own company, not the number of something of theirs.
        if not names or names == ["kind"]:
            continue
        values = ids | ({"item_id": ids["item_upload"]} if path.startswith("/api/uploads") else {})
        url = re.sub(r"\{(\w+)\}", lambda m, v=values: str(v[m[1]]), path)
        extra = {}
        if schema := content(spec).get("application/json"):
            extra["json"] = BODIES[schema["schema"]["$ref"].split("/")[-1]]
        elif path.endswith(TAKES_FILES) and method == "post":
            extra["files"] = {"files": ("a.pdf", make_pdf("x"), "application/pdf")}
        if path.endswith("/auction"):
            extra["params"] = {"step": "1"}
        if path.endswith("/content"):
            expires = int(utcnow().timestamp()) + 60
            extra["params"] = {"expires": expires, "signature": security.sign_file(ids["file_id"], expires)}
        count += 1
        # The owner can reach it, so "not found" for the stranger is not just a wrong number.
        if method == "get" and owner.get(url, **extra).status_code in (404, 422):
            unreal.append(path)
        response = stranger.request(method, url, **extra)
        empty = response.status_code == 200 and response.json() in ([], None)
        if response.status_code != 404 and not empty:
            wrong.append((method, url, response.status_code, response.text[:200]))
    assert count > 60 and not wrong, "\n".join(map(str, wrong))
    # These need more than this fixture makes; the tests of each area cover them.
    assert set(unreal) <= {
        "/api/bids/{bid_id}/letter.pdf",
        "/api/bids/{bid_id}/submission/acknowledgement/link",
    }, unreal


@pytest.fixture
def attempt(db):
    def log_in(email, password="wrong", address="203.0.113.1"):  # noqa: S107
        try:
            security.log_in(db, email, password, address=address)
        except AppError as exc:
            return exc.status_code
        return 200

    return log_in


def test_many_names_from_one_network_are_stopped(db, attempt, executive, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_failed_logins_per_address", 4)
    assert [attempt(e) for e in ("a@x.in", "b@x.in", "c@x.in", executive.email)] == [401] * 4
    assert attempt(executive.email, PASSWORD) == 429  # even the right password has to wait
    assert attempt(executive.email, PASSWORD, "203.0.113.2") == 200
    db.query(LoginFailure).update({"created_at": utcnow() - timedelta(minutes=16)})
    assert attempt(executive.email, PASSWORD) == 200
    db.query(LoginFailure).update({"created_at": utcnow() - timedelta(days=2)})
    worker.tidy(db)
    assert db.query(LoginFailure).count() == 0


def test_an_outsider_cannot_lock_the_owner_out(db, attempt, executive, login, admin):
    assert [attempt(executive.email) for _ in range(5)] == [401] * 5
    assert attempt(executive.email, PASSWORD) == 401  # locked for that network
    assert attempt(executive.email, PASSWORD, "198.51.100.7") == 200  # the owner is elsewhere
    event = db.query(AuditEvent).filter_by(action="user.locked").one()
    assert event.details["email"] == executive.email and "wrong" not in str(event.details)
    login(admin).patch(f"/api/users/{executive.id}", json={"password": PASSWORD})
    assert attempt(executive.email, PASSWORD) == 200  # a new password ends the lock


def test_guessing_one_account_from_many_networks_is_stopped(attempt, executive, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_failed_logins_per_account", 6)
    assert {attempt(executive.email, address=f"203.0.113.{n}") for n in range(6)} == {401}
    assert attempt(executive.email, PASSWORD, "198.51.100.7") == 401


def test_large_bodies_are_refused_before_the_login_unless_it_takes_files(login):
    size = {"Content-Length": str(40 * 1024 * 1024), "Content-Type": "multipart/form-data; boundary=x"}
    for method, path, spec in [*ROUTES, ("post", "/api/auth/login", {})]:
        if method != "get" and (content(spec) or path.endswith("login")):
            url = re.sub(r"\{\w+\}", "1", path)
            assert login().request(method, url, headers=size, content=b"x").status_code == 413, path


def far_row(number, heads):
    """A few KB that claim to have a row very far down."""
    book = openpyxl.Workbook()
    book.active.append(heads)
    plain, out = BytesIO(), BytesIO()
    book.save(plain)
    with zipfile.ZipFile(plain) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            data = old.read(name)
            if name.endswith("sheet1.xml"):
                far = f'<row r="{number}"><c r="A{number}"><v>1</v></c></row></sheetData>'.encode()
                data = data.replace(b"</sheetData>", far)
            new.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize(
    ("path", "heads"),
    [("catalogue/import", ["Code", "Name"]), ("past-prices/import", ["Item", "Quantity", "Date"])],
)
def test_a_sheet_with_a_far_away_row_is_refused_quickly(login, executive, path, heads):
    client, start = login(executive), time.process_time()
    blank_lines = ",".join(heads).encode() + b"\n" * 5_000_000
    for file in (
        ("a.xlsx", far_row(9_999_999_999, heads)),
        ("b.xlsx", far_row(1_048_576, heads)),
        ("c.csv", blank_lines),
    ):
        response = client.post(f"/api/{path}", files={"files": file})
        assert response.status_code == 400 and "too many rows" in response.json()["detail"], response.text
    assert time.process_time() - start < 10


def test_an_uploaded_list_with_a_far_away_row_does_not_stop_the_worker(login, executive, run_jobs):
    client = login(executive)
    client.post("/api/uploads", files={"files": ("list.xlsx", far_row(9_999_999_999, ["Bid number"]))})
    start = time.process_time()
    run_jobs()
    assert time.process_time() - start < 10
    assert "too many rows" in client.get("/api/uploads").json()["items"][0]["error"]


@pytest.mark.parametrize(
    "heading",
    ["Purchase Price (Rs)", "Cost (INR)", "Landed cost", "Purchase rate", "Dealer price", "Margin %", "Rate",
     "Floor rate", "MRP", "Amount ₹"],
)  # fmt: skip
def test_a_price_is_never_kept_as_a_specification(login, manager, heading):
    client = login(manager)
    file = ("list.csv", f"Code,Name,{heading}\nC1,Chair,1200\n".encode())
    response = client.post("/api/catalogue/import", files={"files": file})
    assert response.status_code == 400 and "looks like a price" in response.json()["detail"]
    item = {"code": "C1", "name": "Chair", "specs": [{"name": heading, "value": "1200"}]}
    assert client.post("/api/catalogue", json=item).status_code == 422
    assert client.get("/api/catalogue").json()["items"] == []


def test_ordinary_specifications_are_still_read(login, manager):
    heads = "Frame rate,Floor type,Refresh rate (Hz),Power,Net weight,Max load,Unit size,Coster wheels"
    file = ("list.csv", f"Code,Name,{heads}\nC1,Chair,1,2,3,4,5,6,7,8\n".encode())
    response = login(manager).post("/api/catalogue/import", files={"files": file})
    assert response.json()["created"] == 1, response.text


def picture(size, kind="JPEG", turned=False):
    out, image = BytesIO(), Image.new("RGB", size, "red")
    exif = Image.Exif()
    if turned:
        exif[0x0112] = 6
    image.save(out, kind, exif=exif)
    return out.getvalue()


def test_large_pictures(monkeypatch):
    sizes = []
    monkeypatch.setattr(pdfs, "ImageReader", lambda p: sizes.append(p.size) or ImageReader(p))
    phone = picture((8160, 6120), turned=True)  # 50 megapixels, held upright
    assert pdfs.inspect(phone) == (pdfs.JPEG, 1)
    assert pdfs._image_page(phone).startswith(b"%PDF")
    assert sizes[0][0] < sizes[0][1] <= 3500  # turned the right way, and small
    with pytest.raises(AppError, match="too large"):
        pdfs.inspect(picture((10000, 5900), "PNG"))


def test_a_section_that_would_fill_the_memory_is_refused(monkeypatch):
    big = SimpleNamespace(current=SimpleNamespace(file=SimpleNamespace(size_bytes=80 * 1024 * 1024)))
    links = [SimpleNamespace(document_id=n, document=big) for n in (1, 2)]
    rows = [(SimpleNamespace(doc_type="iso"), SimpleNamespace(status="available", links=links))]
    with pytest.raises(AppError, match="150 MB"):
        documents.build_package(None, None, rows, None, 1)


def test_a_lock_shows_what_changed_while_waiting(factory, make_bid):
    bid = make_bid("PREPARING")
    with factory() as slow, factory() as quick:
        slow.get(Bid, bid.id)
        quick.get(Bid, bid.id).documents_ready_at = utcnow()
        quick.commit()
        assert lock_bid(slow, bid.company_id, bid.id).documents_ready_at is not None


def test_odd_digits_do_not_stop_scoring():
    for odd in ("30²", "٣٠", "9" * 5000):
        assert scoring._delivery({"boq": [{"delivery_days": odd}]}, scoring.Profile())[0] == "unknown"


def test_a_file_link_also_needs_a_login_of_the_same_company(theirs, login, db, make_user):
    client, ids = theirs
    url = client.get(f"/api/documents/{ids['document_id']}/link").json()["url"]
    assert client.get(url).status_code == 200 and login().get(url).status_code == 401
    other = Company(name="Other")
    db.add(other)
    db.commit()
    assert login(make_user("manager", email="x@example.com", company_id=other.id)).get(url).status_code == 404


def test_history_numbers_do_not_show_a_hidden_event(theirs, login, executive):
    client, ids = theirs
    assert "id" not in client.get(f"/api/bids/{ids['bid_id']}/activity").json()[0]


def test_database_errors_do_not_print_values():
    with pytest.raises(DBAPIError) as error, engine.connect() as connection:
        connection.execute(text("SELECT 1 / :zero, CAST(:secret AS text)"), {"zero": 0, "secret": "SECRET"})
    assert "SECRET" not in str(error.value)


def test_a_long_pdf_is_refused_before_it_is_read(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_ai_pages", 2)
    with pytest.raises(AiError, match="3 pages"):
        Pages(make_pdf("a", "b", "c"))


def test_addresses_are_grouped_by_network():
    assert network_of("203.0.113.9") == network_of("::ffff:203.0.113.9") == "203.0.113.9"
    assert (
        network_of("2001:db8:1:2::1") == network_of("2001:db8:1:2:ffff::9") != network_of("2001:db8:1:3::1")
    )
    assert network_of(None) == network_of("testclient") == "unknown"


def demo_user(db, company, password):
    email = bootstrap.DEMO_USERS[0][1]
    user = User(company_id=company.id, name="Demo", email=email, roles=["executive"])
    user.password_hash = hash_password(password)
    db.add(user)
    db.commit()
    return user


def test_a_server_does_not_start_with_open_demo_logins(db, company, factory, monkeypatch, make_user):
    monkeypatch.setattr(bootstrap, "SessionLocal", factory)
    monkeypatch.setattr(get_settings(), "environment", "production")
    user = demo_user(db, company, bootstrap.DEMO_PASSWORD)
    with pytest.raises(SystemExit, match="executive@example.com"):
        bootstrap.main()

    monkeypatch.setattr(sys, "argv", ["bootstrap", "--turn-off-demo-logins"])
    with pytest.raises(SystemExit, match="no other admin"):
        bootstrap.main()
    make_user("admin", email="me@firm.in")
    db.add(UserSession(token_hash="t", user_id=user.id, expires_at=utcnow() + timedelta(hours=1)))  # noqa: S106
    db.commit()
    bootstrap.main()
    db.refresh(user)
    assert user.is_active is False and db.query(UserSession).count() == 0
    monkeypatch.setattr(sys, "argv", ["bootstrap"])
    bootstrap.main()


def test_a_demo_login_with_its_own_password_is_fine(db, company):
    demo_user(db, company, "a-long-own-password")
    assert bootstrap.open_demo_logins(db) == []


def test_the_public_demo_password_never_works_on_a_server(db, company, login, monkeypatch):
    client = login()
    user = demo_user(db, company, bootstrap.DEMO_PASSWORD)
    body = {"email": user.email, "password": bootstrap.DEMO_PASSWORD}
    assert client.post("/api/auth/login", json=body).status_code == 200
    monkeypatch.setattr(get_settings(), "environment", "production")
    refused = client.post("/api/auth/login", json=body)
    assert refused.status_code == 403 and "Demo logins" in refused.json()["detail"]


def test_vercel_never_runs_with_test_settings():
    def start(**settings):
        return Settings(_env_file=None, vercel="1", **settings)

    good = {
        "secret_key": "k" * 32, "database_url": "postgresql+psycopg://u:p@db/x", "app_url": "https://a.in",
        "storage_backend": "s3", "s3_bucket": "files", "llm_provider": "anthropic",
    }  # fmt: skip
    assert start(**good).is_production
    for missing, message in (("secret_key", "SECRET_KEY"), ("app_url", "APP_URL"), ("storage_backend", "s3")):
        with pytest.raises(ValueError, match=message):
            start(**{k: v for k, v in good.items() if k != missing})
    with pytest.raises(ValueError) as error:
        start(anthropic_api_key="sk-private-value")
    assert "private" not in str(error.value) and "SECRET_KEY" in str(error.value)


def test_vercel_and_docker_install_the_same_packages():
    root = Path(__file__).parents[1]
    listed = tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]
    assert listed == (root / "requirements.txt").read_text().split()


def test_vercel_connects_to_supabase_safely():
    url = "postgresql+psycopg://u:p@aws-0-ap-south-1.pooler.supabase.com:{}/postgres"
    here = connection_options(Settings.model_construct(vercel="", database_url=url.format(5432)))
    assert here == {}  # Docker sets the certificate itself
    there = connection_options(Settings.model_construct(vercel="1", database_url=url.format(6543)))
    assert there["prepare_threshold"] is None and there["sslmode"] == "verify-full"
    assert "BEGIN CERTIFICATE" in Path(there["sslrootcert"]).read_text()


def test_the_visitors_address_comes_from_vercel_only_on_vercel(monkeypatch):
    request = Request({
        "type": "http", "client": ("10.0.0.1", 1), "headers": [(b"x-forwarded-for", b"203.0.113.9, 10.0.0.1")]
    })  # fmt: skip
    assert address_of(request) == "10.0.0.1"  # elsewhere anyone could write that header
    monkeypatch.setattr(auth, "get_settings", lambda: Settings.model_construct(vercel="1"))
    assert address_of(request) == "203.0.113.9"
