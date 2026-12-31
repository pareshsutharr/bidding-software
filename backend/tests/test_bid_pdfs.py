"""The list behind "Read all PDFs": open bids that still need the PDF only a person's browser can get."""

from datetime import timedelta

import pytest

from app import downloads
from app.config import get_settings
from app.db import utcnow
from app.details import APIFY, PDF, save_details
from app.models import BidScore, Company, DataSource
from tests.gem_layout import whole_bid
from tests.test_downloads import folder, on  # noqa: F401  (fixtures)


def address(n):
    return f"https://bidplus.gem.gov.in/showbidDocument/{n}"


@pytest.fixture
def fetched(make_bid, db):
    """A bid as "Fetch bids" leaves it: with a link to its PDF."""

    def make(n, url=None, score=None, source=APIFY, **fields):
        values = {"status": "NEW", "closes_at": utcnow() + timedelta(days=5), **fields}
        bid = make_bid(bid_number=f"GEM/2026/B/{n}", **values)
        save_details(db, bid, source, {"document_url": url or address(n)})
        if score is not None:
            db.add(
                BidScore(
                    bid_id=bid.id, company_id=bid.company_id, total=score, level="low", matched=[],
                    lines=[], version_no=1, computed_at=utcnow(),
                )
            )  # fmt: skip
        db.commit()
        return bid

    return make


def test_open_bids_without_their_pdf_are_listed_the_most_useful_first(fetched, login, executive):
    fetched(8000001, score=20)
    fetched(8000002, score=70)
    fetched(8000003, score=5, status="PREPARING")
    fetched(8000004, closes_at=utcnow() - timedelta(hours=1))  # closed
    fetched(8000005, status="FILTERED_OUT")
    fetched(8000006, status="SUBMITTED")
    fetched(8000007, is_mock=True)
    fetched(8000008, source=PDF)  # read already
    answer = login(executive).get("/api/gem/pdfs").json()
    assert [w["bid_number"][-7:] for w in answer["waiting"]] == ["8000003", "8000002", "8000001"]
    assert answer["waiting"][0]["url"] == address(8000003)
    assert (answer["read"], answer["folder"], answer["fetching"]) == (1, False, False)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/showbidDocument/1",
        "https://bidplus.gem.gov.in.evil.example/showbidDocument/1",
        "http://bidplus.gem.gov.in/showbidDocument/1",
        "https://bidplus.gem.gov.in/showbidDocument/1?next=https://evil.example",
        "https://bidplus.gem.gov.in/logout",
        "javascript:alert(1)//https://bidplus.gem.gov.in/showbidDocument/1",
    ],
)
def test_the_browser_is_sent_only_to_a_bid_document_on_gem(fetched, login, executive, url):
    fetched(8000001, url=url)
    assert login(executive).get("/api/gem/pdfs").json()["waiting"] == []


def test_a_pdf_that_came_in_is_ticked_off(fetched, folder, on, db, run_jobs):  # noqa: F811
    here, other = fetched(8000001), fetched(8000002)
    ask = {"bid": [here.id, other.id]}
    assert on.get("/api/gem/pdfs").json()["folder"] is True
    assert on.get("/api/gem/pdfs/arrived", params=ask).json() == {"taken": 0, "bids": [], "problem": None}
    folder("GeM-Bidding-8000001.pdf", whole_bid(here.bid_number))
    assert downloads.collect(db) == 1
    # Taken in, so the next download may begin, but not read yet.
    assert on.get("/api/gem/pdfs/arrived", params=ask).json() == {"taken": 1, "bids": [], "problem": None}
    run_jobs()
    assert on.get("/api/gem/pdfs/arrived", params=ask).json()["bids"] == [here.id]
    left = on.get("/api/gem/pdfs").json()
    assert [w["bid_id"] for w in left["waiting"]] == [other.id] and left["read"] == 1


def test_it_says_whether_more_bids_are_coming(login, executive, company, db):
    client = login(executive)
    source = DataSource(company_id=company.id, kind="apify_gem", name="x", config={})
    db.add(source)
    for state, coming in (("running", True), ("finished", False)):
        source.config = {
            "fetch": {
                "by": executive.id,
                "words": ["chair"],
                "of": 1,
                "state": state,
                "at": "2026-12-31T05:00:00Z",
            }
        }
        db.commit()
        assert client.get("/api/gem/pdfs").json()["fetching"] is coming


def test_a_folder_that_cannot_be_opened_is_said_so(folder, on, db, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(get_settings(), "downloads_path", tmp_path / "gone")
    downloads.collect(db)
    assert "cannot open the Downloads folder" in on.get("/api/gem/pdfs/arrived").json()["problem"]


def test_only_people_who_work_on_bids_and_only_their_company(fetched, login, executive, db, make_user):
    bid = fetched(8000001)
    assert login(executive).get("/api/gem/pdfs/arrived", params={"bid": list(range(51))}).status_code == 422
    company = Company(name="Another company")
    db.add(company)
    db.commit()
    stranger = login(make_user("executive", email="stranger@example.com", company_id=company.id))
    assert stranger.get("/api/gem/pdfs").json()["waiting"] == []
    save_details(db, bid, PDF, {"title": "Chair"})
    db.commit()
    assert stranger.get("/api/gem/pdfs/arrived", params={"bid": bid.id}).json()["bids"] == []
