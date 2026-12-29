from datetime import timedelta

import pytest
from sqlalchemy import select

from app import audit
from app.config import Settings
from app.db import utcnow
from app.main import app
from app.models import AuditEvent, Company
from tests.conftest import PASSWORD

SOON = utcnow() + timedelta(days=3)


def test_every_route_needs_a_login(login):
    """Walks the real route table, so a new unprotected endpoint fails this test."""
    public = {"/api/health", "/api/auth/login", "/api/auth/logout"}
    client = login()
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path in public:
            continue
        for method in methods:
            url = path
            for name in ("bid_id", "file_id", "item_id", "user_id", "source_id"):
                url = url.replace("{" + name + "}", "1")
            assert client.request(method, url, json={}).status_code == 401, f"{method} {path}"
            checked += 1
    assert checked > 20


@pytest.mark.parametrize("role", ["executive", "manager"])
def test_settings_are_admin_only(login, make_user, role):
    client = login(make_user(role))
    for method, url in [("GET", "/api/users"), ("POST", "/api/users"), ("GET", "/api/sources")]:
        assert client.request(method, url, json={}).status_code == 403


def test_admin_cannot_work_on_or_decide_bids(login, admin, make_bid):
    client = login(admin)
    bid = make_bid("GO_PENDING", closes_at=SOON)
    assert client.get(f"/api/bids/{bid.id}").json()["actions"] == []
    move = {"action": "approve_go", "from_status": "GO_PENDING"}
    assert client.post(f"/api/bids/{bid.id}/transition", json=move).status_code == 403
    assert client.put(f"/api/bids/{bid.id}/priority", json={"priority": "high"}).status_code == 403
    assert client.post("/api/uploads", files=[("files", ("a.csv", b"x"))]).status_code == 403


def test_roles_combine(login, make_user, make_bid):
    client = login(make_user("admin", "manager"))
    bid = make_bid("GO_PENDING", closes_at=SOON)
    move = {"action": "approve_go", "from_status": "GO_PENDING"}
    assert client.post(f"/api/bids/{bid.id}/transition", json=move).json()["status"] == "PREPARING"
    assert client.get("/api/users").status_code == 200


def test_executive_never_sees_commercial_events(db, login, executive, manager, make_bid):
    bid = make_bid()
    for commercial in (False, True):
        audit.record(
            db,
            company_id=bid.company_id,
            actor_id=manager.id,
            action="rate.floor_set" if commercial else "bid.note",
            bid_id=bid.id,
            details={"floor": "98765.00"} if commercial else {},
            is_commercial=commercial,
        )
    db.commit()
    url = f"/api/bids/{bid.id}/activity"
    assert "98765" not in login(executive).get(url).text
    assert "98765" in login(manager).get(url).text


def test_other_companies_bids_are_invisible(db, login, executive, make_bid):
    other = Company(name="Other")
    db.add(other)
    db.commit()
    bid = make_bid(company_id=other.id, state="Goa")
    client = login(executive)
    assert client.get("/api/bids", params={"closing": "all"}).json()["total"] == 0
    assert client.get("/api/bids/facets").json()["state"] == []
    for url in (f"/api/bids/{bid.id}", f"/api/bids/{bid.id}/documents/1/link"):
        assert client.get(url).status_code == 404
    assert client.get(f"/api/bids/{bid.id}/activity").json() == []
    bulk = {"bid_ids": [bid.id], "action": "shortlist"}
    assert client.post("/api/bids/bulk", json=bulk).json() == {"done": 0, "skipped": []}


def test_login_locks_after_repeated_failures(login, executive):
    client = login()
    for _ in range(5):
        wrong = client.post("/api/auth/login", json={"email": executive.email, "password": "wrong"})
        assert wrong.status_code == 401
    right = client.post("/api/auth/login", json={"email": executive.email, "password": PASSWORD})
    assert right.status_code == 401


def test_logout_and_deactivation_end_sessions(login, executive, admin):
    client, other = login(executive), login(executive)
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    assert other.get("/api/auth/me").status_code == 200
    assert login(admin).patch(f"/api/users/{executive.id}", json={"is_active": False}).status_code == 200
    assert other.get("/api/auth/me").status_code == 401


def test_password_change_ends_other_sessions(login, executive):
    client, other = login(executive), login(executive)
    body = {"current_password": PASSWORD, "new_password": "another-long-password"}
    assert client.post("/api/auth/password", json={**body, "current_password": "no"}).status_code == 400
    assert client.post("/api/auth/password", json=body).status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert other.get("/api/auth/me").status_code == 401


def test_last_admin_cannot_be_removed(login, admin):
    client = login(admin)
    for change in ({"is_active": False}, {"roles": ["manager"]}):
        assert client.patch(f"/api/users/{admin.id}", json=change).status_code == 400


def test_user_creation_is_audited_without_the_password(db, login, admin):
    body = {"name": "New", "email": "New@Example.com", "roles": ["executive"], "password": "short"}
    client = login(admin)
    refused = client.post("/api/users", json={**body, "password": "tooshort-pw"})
    assert refused.status_code == 422 and "tooshort-pw" not in refused.text
    created = client.post("/api/users", json={**body, "password": "long-enough-password"})
    assert created.json()["email"] == "new@example.com" and "password" not in created.text
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "user.created")).one()
    assert "long-enough" not in str(event.details)


def test_cross_site_requests_are_blocked(login, executive):
    client = login(executive)
    client.headers.pop("X-Requested-With")
    assert client.post("/api/auth/logout").status_code == 403


def test_filters(login, executive, make_bid):
    chairs = make_bid(
        title="Office Chair", state="Gujarat", bid_type="product", estimated_value=100, closes_at=SOON
    )
    hindi = make_bid(title="स्कूल बैग", state="Delhi", closes_at=SOON, owner_id=executive.id)
    unknown = make_bid(title="Unknown deadline")
    closed = make_bid(title="Old chair", closes_at=utcnow() - timedelta(days=1))
    client = login(executive)

    def found(**params):
        return {b["id"] for b in client.get("/api/bids", params=params).json()["items"]}

    assert found() == {chairs.id, hindi.id, unknown.id}
    assert found(closing="closed") == {closed.id}
    assert found(closing="unknown") == {unknown.id}
    assert found(closing="7d") == {chairs.id, hindi.id}
    assert found(q="chai") == {chairs.id}
    assert found(q="स्कूल") == {hindi.id}
    assert found(q=chairs.bid_number) == {chairs.id}
    assert found(q="' | \\ :* & !") == set()
    assert found(state=["Gujarat", "Delhi"]) == {chairs.id, hindi.id}
    assert found(bid_type="unknown") == {hindi.id, unknown.id}
    assert found(owner="me") == {hindi.id}
    assert found(min_value=50, max_value=150) == {chairs.id}


def test_bulk_reports_what_it_skipped(login, executive, make_bid):
    good, wrong = make_bid(closes_at=SOON), make_bid("WON")
    body = {"bid_ids": [good.id, wrong.id], "action": "shortlist"}
    result = login(executive).post("/api/bids/bulk", json=body).json()
    assert result["done"] == 1 and wrong.bid_number in result["skipped"][0]


def test_edit_makes_a_version_and_rejects_stale_edits(login, executive, make_bid):
    bid = make_bid(quantity=5, title="Chair")
    client = login(executive)
    body = {"from_version": 1, "reason": "corrigendum 1", "quantity": "8", "title": None}
    result = client.patch(f"/api/bids/{bid.id}", json=body).json()
    assert (result["quantity"], result["title"], result["version_no"]) == ("8.000", None, 2)
    assert result["versions"][0]["changes"]["Quantity"] == {"old": "5", "new": "8"}
    assert client.patch(f"/api/bids/{bid.id}", json=body).status_code == 409


def test_today_shows_approvals_only_to_managers(login, executive, manager, make_bid):
    make_bid("GO_PENDING", closes_at=SOON)
    mine = make_bid("SHORTLISTED", closes_at=SOON, owner_id=executive.id)
    seen = login(executive).get("/api/today").json()
    assert seen["approvals"] is None and [b["id"] for b in seen["mine"]["items"]] == [mine.id]
    assert login(manager).get("/api/today").json()["approvals"]["total"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"secret_key": "short"},
        {"seed_demo_data": True},
        {"llm_provider": "mock"},
        {"app_url": "http://bids.test"},
        {"database_url": "postgresql+psycopg://gem:gem@db/gem_bids"},
        {"smtp_password": "p", "smtp_security": "none"},
    ],
)
def test_unsafe_production_settings_are_refused(bad):
    good = {
        "environment": "production",
        "secret_key": "x" * 40,
        "app_url": "https://bids.test",
        "database_url": "postgresql+psycopg://gem:long-random@db/gem_bids",
        "llm_provider": "anthropic",
    }
    assert Settings(**good).is_production
    with pytest.raises(ValueError):
        Settings(**good | bad)
