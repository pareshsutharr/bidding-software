from datetime import timedelta
from decimal import Decimal

import pytest

from app import scoring
from app.bids import BidRecord, apply_record
from app.db import utcnow
from app.details import APIFY, PDF, compare, save_details
from app.models import Bid, BidScore, DataSource, Keyword
from app.scoring import Profile, Weights, has_word, match_keyword, rescore, score_bid

PROFILE = Profile(
    product_lines=["Sofa"], states=["Gujarat"], yearly_turnover="5000000", experience_years=3,
    has_oem_authorisation=True, is_mse=True, max_emd="50000", min_delivery_days=20,
)  # fmt: skip


def word(text, match="contains", exclude=()):
    return Keyword(id=1, text=text, match=match, exclude=list(exclude))


@pytest.mark.parametrize(
    ("text", "match", "exclude", "hit"),
    [
        ("Sofa (V3)", "contains", [], True),
        ("SOFA  SET", "contains", ["repair"], True),
        ("Repair of sofa", "contains", ["Repair"], False),
        ("Repairs of sofa", "contains", ["repair"], False),
        ("Repairing kit, sofa", "contains", ["repair"], True),  # not the whole word
        ("Sofabed", "contains", [], True),
        ("Sofabed", "exact", [], False),
        ("Three sofas", "exact", [], True),
        ("Embedded table", "exact", ["bed"], False),  # no "sofa" at all
    ],
)
def test_keyword_rules(text, match, exclude, hit):
    from app.scoring import _squash

    assert (match_keyword(_squash(text), word("sofa", match, exclude)) is not None) is hit


def test_words_are_literal_text_not_patterns():
    assert has_word("chair (v5)", "chair (V5)")
    assert not has_word("chair xv5", "chair .v5")


def lines(bid, facts, profile=PROFILE):
    score = score_bid(bid, facts, [word("sofa")], profile, Weights())
    return score, {line.key: line for line in score.lines}


def test_a_full_match_scores_100_and_every_rule_is_explained():
    facts = {
        "minimum_turnover": "2800000", "experience_years": "3", "required_documents": "OEM Authorization",
        "boq": [{"title": "Sofa", "delivery_days": "30"}],
    }  # fmt: skip
    score, _ = lines(Bid(title="Sofa", state="Gujarat", emd_amount=Decimal("29800")), facts)
    # GeM writes "Authorization"; both spellings are accepted.
    assert (score.total, score.level) == (100, "high")
    assert all(line.note for line in score.lines)
    assert score.matched == [{"id": 1, "text": "sofa", "why": 'contains "sofa"'}]


def test_missing_facts_say_unknown_and_are_never_a_failure():
    score, by = lines(Bid(title="Sofa"), {})
    unknown = {k for k, line in by.items() if line.result == "unknown"}
    assert unknown == {"location", "turnover", "experience", "eligibility", "delivery", "emd"}
    assert score.total == 40 and score.level == "low"
    _, by = lines(
        Bid(title="Sofa", state="Goa", emd_amount=Decimal("1")), {"minimum_turnover": "1"}, Profile()
    )
    assert {by[k].result for k in ("category", "location", "turnover", "emd")} == {"unknown"}


def test_failed_rules():
    facts = {
        "minimum_turnover": "5000000.01", "experience_years": "4", "required_documents": "OEM Authorization",
        "boq": [{"delivery_days": "10"}, {"delivery_days": "90"}],
    }  # fmt: skip
    profile = PROFILE.model_copy(update={"has_oem_authorisation": False, "is_mse": False})
    bid = Bid(title="Pump", state="Goa", emd_amount=Decimal("50000.01"))
    score, by = lines(bid, facts, profile)
    assert score.total == 0 and {line.result for line in by.values()} == {"no"}


def test_saved_scores_follow_every_change(db, company, login, manager, admin, run_jobs):
    record = BidRecord(bid_number="GEM/2026/B/1234567", title="Sofa set")
    bid, _ = apply_record(db, company_id=company.id, record=record, source="manual_list")
    db.commit()
    client = login(manager)

    def score():
        run_jobs()
        return client.get(f"/api/bids/{bid.id}/score").json()

    assert client.get(f"/api/bids/{bid.id}/score").json() is None
    made = client.post("/api/keywords", json={"text": " sofa ", "exclude": ["repair", " "]}).json()
    assert client.get("/api/keywords").json()["scoring_pending"] is True
    assert score()["total"] == 20 and made["text"] == "sofa" and made["exclude"] == ["repair"]
    listed = client.get("/api/keywords").json()
    assert listed["items"][0]["bids"] == 1 and listed["scoring_pending"] is False

    # New details, then the PDF, which is trusted more.
    save_details(db, bid, APIFY, {"minimum_turnover": Decimal("100")})
    save_details(db, bid, PDF, {"minimum_turnover": Decimal("900")})
    db.commit()
    body = client.get("/api/scoring").json()
    assert login(manager).put("/api/scoring", json=body).status_code == 403
    body["profile"]["yearly_turnover"] = "500"
    assert login(admin).put("/api/scoring", json=body).status_code == 200
    turnover = next(line for line in score()["lines"] if line["key"] == "turnover")
    assert turnover["result"] == "no" and "900" in turnover["note"]

    # A manual edit of the items.
    edit = {"title": "Sofa repair", "from_version": 1, "reason": "Read again"}
    assert client.patch(f"/api/bids/{bid.id}", json=edit).status_code == 200
    assert score()["total"] == 0
    assert client.delete(f"/api/keywords/{made['id']}").status_code == 204
    assert score()["matched"] == [] and rescore(db) == 0


def test_points_must_add_up_to_100(login, admin):
    client = login(admin)
    body = client.get("/api/scoring").json()
    body["weights"]["emd"] = 6
    answer = client.put("/api/scoring", json=body)
    assert answer.status_code == 422 and "100" in answer.json()["detail"]


def test_match_counts_are_never_old_once_scoring_has_ended(
    db, company, login, manager, run_jobs, monkeypatch
):
    """Scoring may end while the list is being read. Old counts must not be shown as final."""
    record = BidRecord(bid_number="GEM/2026/B/1234567", title="Sofa set")
    apply_record(db, company_id=company.id, record=record, source="manual_list")
    db.commit()
    client = login(manager)
    client.post("/api/keywords", json={"text": "sofa"})
    real = scoring.is_pending

    def scoring_ends_now(session, company_id):
        run_jobs()
        return real(session, company_id)

    monkeypatch.setattr(scoring, "is_pending", scoring_ends_now)
    listed = client.get("/api/keywords").json()
    assert (listed["items"][0]["bids"], listed["scoring_pending"]) == (1, False)


def test_other_companies_keywords_are_out_of_reach(db, login, manager):
    from app.models import Company

    other = Company(name="Other")
    db.add(other)
    db.flush()
    keyword = Keyword(company_id=other.id, text="sofa", match="contains", exclude=[])
    db.add(keyword)
    db.commit()
    client = login(manager)
    assert client.get("/api/keywords").json()["items"] == []
    assert client.put(f"/api/keywords/{keyword.id}", json={"text": "chair"}).status_code == 404
    assert client.delete(f"/api/keywords/{keyword.id}").status_code == 404


def test_views_dashboard_and_sorting(db, company, login, manager, make_bid):
    soon = utcnow() + timedelta(days=2)
    new, low = make_bid("NEW", closes_at=soon), make_bid("NEW", closes_at=soon)
    auction, mine = make_bid("NEW", closes_at=soon), make_bid("PREPARING", closes_at=soon)
    auction.bid_number = "GEM/2026/R/796169"
    new.title, low.title = "Sofa", "Pump"
    db.add(Keyword(company_id=company.id, text="sofa", match="contains", exclude=[]))
    db.commit()
    rescore(db)
    client = login(manager)

    def ids(query):
        return [b["id"] for b in client.get(f"/api/bids?{query}").json()["items"]]

    assert ids("view=inbox&sort=score&descending=true") == [new.id, low.id]
    assert ids("view=inbox&sort=ours_first") == [new.id, low.id]
    assert ids("view=inbox&matched=true") == [new.id] and ids("view=inbox&matched=false") == [low.id]
    assert ids("view=mine") == [mine.id] and ids("view=rejected") == [auction.id]
    assert ids("level=high") == []
    client.post(
        f"/api/bids/{low.id}/transition", json={"action": "exclude", "from_status": "NEW", "reason": "No fit"}
    )
    rejected = client.get("/api/bids?view=rejected").json()["items"]
    assert {b["id"]: b["decision_reason"] for b in rejected} == {low.id: "No fit", auction.id: None}
    seen = client.get("/api/dashboard").json()
    assert (seen["total"], seen["waiting"], seen["mine"], seen["rejected"]) == (4, 1, 1, 2)
    assert seen["added_today"] == 4 and ["Preparing", 1] in seen["stages"]


def test_add_by_hand_and_activity(login, executive, admin):
    client = login(executive)
    body = {"bid_number": "gem/2026/b/7654321", "title": "Chairs"}
    assert client.post("/api/bids", json=body).status_code == 201
    assert client.post("/api/bids", json=body).status_code == 409
    client.post("/api/keywords", json={"text": "chair"})
    assert client.get("/api/activity").json()[0]["action"] == "keyword.added"
    login(admin).post(
        "/api/users",
        json={"name": "N", "email": "n@example.com", "password": "long-enough-1", "roles": ["executive"]},
    )
    assert all(not e["action"].startswith("user.") for e in client.get("/api/activity").json())


def test_retired_source_is_not_offered(db, company, login, admin):
    source = DataSource(company_id=company.id, kind="apify_gem", name="Old", config={}, enabled=False)
    db.add(source)
    db.commit()
    client = login(admin)
    assert client.get("/api/sources").json() == []
    assert client.post(f"/api/sources/{source.id}/sync").status_code == 404


def test_the_value_in_use_comes_first_when_sources_differ(db, make_bid):
    from app.models import BidSourceDetails

    bid = make_bid("NEW", emd_amount=Decimal("150"))
    rows = [
        BidSourceDetails(source=APIFY, data={"emd_amount": "100"}),
        BidSourceDetails(source=PDF, data={"emd_amount": "150"}),
    ]
    emd = next(f for f in compare(bid, rows) if f["label"] == "EMD")
    assert [v["source"] for v in emd["values"]] == ["pdf", "apify"] and emd["differs"]
    mock = Bid(bid_number="GEM/MOCK/B/1", is_mock=True, emd_amount=Decimal("5"))
    emd = next(f for f in compare(mock, []) if f["label"] == "EMD")
    assert emd["values"] == [{"source": "mock", "value": "5"}]
    assert db.query(BidScore).count() == 0


@pytest.mark.parametrize(
    ("title", "boq", "result", "points", "note"),
    [
        ("Sofa (V3),Sofa set", [], "yes", 20, "sofa"),
        ("Sofa,Hot Case,Tea Set,Mug", [], "partly", 5, "1 of the 4 items: sofa"),
        ("Sofa, chair, pump", ["Sofa", "Chair", "Pump"], "partly", 13, "2 of the 3 items: sofa, chair"),
        ("Sofa," + ",".join(["Pipe"] * 60), [], "partly", 0, "1 of the 61 items: sofa"),
        ("Tray,Mug", [], "no", 0, "Not one of our product lines"),
        # GeM cut the title short, but the line items are complete. And the other way round.
        ("Sofa,Cha", ["Sofa", "Chair", "Pump", "Mug"], "partly", 10, "2 of the 4 items: sofa, chair"),
        ("Sofa,Pump", ["Sofa"], "partly", 10, "1 of the 2 items: sofa"),
        # A comma inside a name does not start a new item.
        ("Sheeting, Tickings and Bedsheets (V2) as per IS 175,Sofa", [], "yes", 20, "bedsheet, sofa"),
        ("Cotton Turkish, Honeycomb and Huckaback Sofas (V2)", [], "yes", 20, "sofa"),
        ("Sofa of 1,200 mm,Chair", [], "yes", 20, "sofa, chair"),
        # Washing or repairing our products is a service, not a sale of them.
        ("Custom Bid for Services - Washing of Bedsheet,Custom Bid for Services - Sofa", [], "no", 0, None),
        ("Facility Management Services - LumpSum Based - Repair of Chairs", [], "no", 0, None),
        ("Laundry Service - washing, ironing, and return of 2 bedsheets", [], "no", 0, None),
    ],
)
def test_product_points_follow_the_share_of_items_that_are_ours(title, boq, result, points, note):
    profile = PROFILE.model_copy(update={"product_lines": ["sofa", "chair", "bedsheet"]})
    _, by = lines(Bid(title=title), {"boq": [{"title": t} for t in boq]}, profile)
    line = by["category"]
    assert (line.result, line.points) == (result, points)
    assert note is None or line.note == note


def test_our_own_products_come_first_even_with_fewer_points(db, company, login, manager, make_bid):
    """The bid's missing terms keep the plain sofa bid low, but it still stands above a long mixed list."""
    db.add(Keyword(company_id=company.id, text="sofa", match="contains", exclude=[]))
    scoring.save_scoring(db, company.id, PROFILE, Weights())
    names = ("Sofa,Mug,Tray,Spoon", "Sofa", "Pump", "Sofa set,Sofa (V3)", "Sofa,Mug")
    mixed, late, other, soon, unscored = (
        make_bid("NEW", closes_at=utcnow() + timedelta(days=9 - n)) for n in range(5)
    )
    for bid, title in zip((mixed, late, other, soon, unscored), names, strict=True):
        bid.title = title
    save_details(db, mixed, APIFY, {"minimum_turnover": Decimal("1"), "experience_years": 1})
    db.commit()
    rescore(db)
    db.delete(db.get(BidScore, unscored.id))
    db.commit()
    client = login(manager)

    rows = client.get("/api/bids?view=inbox&sort=ours_first").json()["items"]
    assert [r["id"] for r in rows] == [soon.id, late.id, mixed.id, other.id, unscored.id]
    assert [r["only_our_products"] for r in rows] == [True, True, False, False, False]
    assert rows[2]["score_total"] > rows[0]["score_total"] == rows[1]["score_total"]
    pages = [client.get(f"/api/bids?view=inbox&sort=ours_first&page_size=2&page={n}") for n in (1, 2, 3)]
    assert [r["id"] for p in pages for r in p.json()["items"]] == [r["id"] for r in rows]
    # Dashboard: below 50 points a tender is still not shown there.
    assert [r["id"] for r in client.get("/api/dashboard").json()["top"]] == [mixed.id]
