"""The second step at login: a code from an app on the phone."""

import re
import sys
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app import bootstrap, phone_code
from app.config import get_settings
from app.db import utcnow
from app.models import AuditEvent, LoginFailure, Notification, RecoveryCode, User
from tests.conftest import PASSWORD


@pytest.fixture
def clock(monkeypatch):
    """A clock that moves only when told, so that a new code is ready when a test needs one."""

    class Clock:
        now = 1_800_000_000.0

        def time(self):
            return self.now

        def next(self, steps=1):
            self.now += 30 * steps

    clock = Clock()
    monkeypatch.setattr(phone_code, "time", clock)
    return clock


@pytest.fixture
def code_of(clock):
    return lambda key, steps=0: phone_code.code_at(key, int(clock.now) // 30 + steps)


@pytest.fixture
def turn_on(login, clock, code_of):
    """Turns it on for someone: the client, the key and the recovery codes. The next code is ready."""

    def turn_on(user):
        client = login(user)
        key = client.post("/api/auth/phone-code/start", json={"password": PASSWORD}).json()["key"]
        done = client.post("/api/auth/phone-code/confirm", json={"code": code_of(key)})
        assert done.status_code == 200, done.text
        clock.next()
        return client, key, done.json()["recovery_codes"]

    return turn_on


def enter(client, user, code=None, password=PASSWORD):
    body = {"email": user.email, "password": password}
    return client.post("/api/auth/login", json=body | ({"code": code} if code else {}))


def test_codes_match_the_published_examples():
    """RFC 6238, appendix B: the last six digits of its SHA-1 examples."""
    key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # 12345678901234567890
    for moment, code in (
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ):
        assert phone_code.code_at(key, moment // 30) == code


def test_the_password_alone_no_longer_opens_a_session(login, executive, turn_on, code_of):
    _, key, _ = turn_on(executive)
    client = login()
    first = enter(client, executive)
    assert first.json() == {"code_needed": True} and "set-cookie" not in first.headers
    assert client.get("/api/auth/me").status_code == 401
    assert enter(client, executive, "000000").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert enter(client, executive, code_of(key)).json() == {"code_needed": False}
    assert client.get("/api/auth/me").json()["phone_code"] is True


def test_a_wrong_password_does_not_show_that_a_code_is_used(login, executive, turn_on, code_of):
    _, key, _ = turn_on(executive)
    wrong = enter(login(), executive, code_of(key), password="wrong")
    assert wrong.status_code == 401 and "code" not in wrong.json()["detail"]


def test_a_code_works_once_and_not_for_long(login, executive, turn_on, code_of, clock):
    _, key, _ = turn_on(executive)
    code = code_of(key)
    assert enter(login(), executive, code).status_code == 200
    assert enter(login(), executive, code).status_code == 401  # someone looked over the shoulder
    clock.next(3)
    late, early = code_of(key, -1), code_of(key, 1)
    assert enter(login(), executive, code_of(key, -2)).status_code == 401
    assert enter(login(), executive, late).status_code == 200  # the phone is half a minute slow
    assert enter(login(), executive, f"{early[:3]} {early[3:]}").status_code == 200  # as the app shows it
    assert enter(login(), executive, code_of(key)).status_code == 401  # older than the last one used


def test_the_first_code_is_used_up_by_turning_it_on(login, executive, code_of, clock):
    client = login(executive)
    key = client.post("/api/auth/phone-code/start", json={"password": PASSWORD}).json()["key"]
    assert enter(login(), executive).json() == {"code_needed": False}  # nothing changes before the first code
    assert client.post("/api/auth/phone-code/confirm", json={"code": "000000"}).status_code == 400
    assert client.post("/api/auth/phone-code/confirm", json={"code": code_of(key)}).status_code == 200
    assert enter(login(), executive, code_of(key)).status_code == 401
    assert client.post("/api/auth/phone-code/confirm", json={"code": code_of(key)}).status_code == 400


def test_turning_it_on_needs_the_password_and_ends_other_sessions(login, executive, turn_on):
    other = login(executive)
    assert other.post("/api/auth/phone-code/start", json={"password": "wrong"}).status_code == 400
    client, *_ = turn_on(executive)
    assert client.get("/api/auth/me").status_code == 200
    assert other.get("/api/auth/me").status_code == 401


def test_recovery_codes_work_once(login, executive, turn_on, db):
    client, _, codes = turn_on(executive)
    assert len(codes) == len(set(codes)) == 8
    assert all(re.fullmatch(r"([A-Z2-7]{4}-){3}[A-Z2-7]{4}", c) for c in codes)
    typed = codes[0].lower().replace("-", " ")
    assert enter(login(), executive, typed).status_code == 200
    assert enter(login(), executive, codes[0]).status_code == 401
    assert client.get("/api/auth/phone-code").json()["recovery_left"] == 7
    note = db.scalars(select(Notification).where(Notification.user_id == executive.id)).one()
    assert "recovery code was used" in note.message and "7 left" in note.message


def test_new_recovery_codes_replace_the_old_ones(login, executive, turn_on, code_of):
    client, key, old = turn_on(executive)
    url = "/api/auth/phone-code/recovery-codes"
    assert client.post(url, json={"password": PASSWORD}).status_code == 400
    new = client.post(url, json={"password": PASSWORD, "code": code_of(key)}).json()["recovery_codes"]
    assert enter(login(), executive, old[0]).status_code == 401
    assert enter(login(), executive, new[0]).status_code == 200


def test_another_persons_codes_do_not_work(login, executive, manager, turn_on, code_of):
    turn_on(executive)
    _, key, codes = turn_on(manager)
    for code in (code_of(key), codes[0]):
        assert enter(login(), executive, code).status_code == 401


def test_a_new_phone_replaces_the_old_one_only_when_confirmed(login, executive, turn_on, code_of, clock):
    client, old, _ = turn_on(executive)
    start = "/api/auth/phone-code/start"
    assert client.post(start, json={"password": PASSWORD}).status_code == 400  # needs the old phone too
    new = client.post(start, json={"password": PASSWORD, "code": code_of(old)}).json()["key"]
    clock.next()
    assert enter(login(), executive, code_of(old)).status_code == 200
    clock.next()
    assert client.post("/api/auth/phone-code/confirm", json={"code": code_of(new)}).status_code == 200
    clock.next()
    assert enter(login(), executive, code_of(old)).status_code == 401
    assert enter(login(), executive, code_of(new)).status_code == 200


def test_turning_it_off_and_changing_the_password_need_the_code(login, executive, turn_on, code_of, clock):
    client, key, _ = turn_on(executive)
    new = {"current_password": PASSWORD, "new_password": "another-long-password"}
    assert client.post("/api/auth/password", json=new).status_code == 400
    assert client.post("/api/auth/password", json=new | {"code": code_of(key)}).status_code == 200
    clock.next()
    off = {"password": new["new_password"]}
    assert client.post("/api/auth/phone-code/off", json=off).status_code == 400
    assert client.post("/api/auth/phone-code/off", json=off | {"code": code_of(key)}).status_code == 200
    assert enter(login(), executive, password=new["new_password"]).json() == {"code_needed": False}


def test_wrong_codes_lock_the_login_and_warn(login, executive, admin, turn_on, code_of, db):
    _, key, codes = turn_on(executive)
    for _ in range(5):
        assert enter(login(), executive, "000000").status_code == 401
    assert enter(login(), executive, code_of(key)).status_code == 401
    assert enter(login(), executive, codes[0]).status_code == 401
    told = db.scalars(select(Notification).where(Notification.message.like("%right password%"))).all()
    assert {n.user_id for n in told} == {executive.id, admin.id}
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "user.locked")).one()
    assert event.details["wrong_code"] is True


def test_guessing_codes_slowly_is_stopped_but_a_recovery_code_still_works(
    login, executive, turn_on, code_of, db
):
    _, key, codes = turn_on(executive)
    earlier = utcnow() - timedelta(hours=3)
    db.add_all(
        LoginFailure(address=f"198.51.100.{n}", user_id=executive.id, wrong_code=True, created_at=earlier)
        for n in range(20)
    )
    db.commit()
    right = enter(login(), executive, code_of(key))
    assert right.status_code == 401 and "Too many wrong codes" in right.json()["detail"]
    assert enter(login(), executive, codes[0]).status_code == 200


def test_the_company_can_ask_for_it(login, admin, manager, executive, turn_on, code_of):
    boss = login(admin)
    rule = {"phone_code_for": "deciders"}
    assert boss.put("/api/login-rules", json=rule).status_code == 400  # not before their own works
    boss, *_ = turn_on(admin)
    assert boss.put("/api/login-rules", json=rule).status_code == 200
    assert login(executive).get("/api/bids").status_code == 200

    client = login(manager)
    me = client.get("/api/auth/me").json()
    assert me["phone_code_missing"] is True
    for url in ("/api/bids", "/api/reports", "/api/notifications"):
        refused = client.get(url)
        assert refused.status_code == 403 and "phone code" in refused.json()["detail"]
    key = client.post("/api/auth/phone-code/start", json={"password": PASSWORD}).json()["key"]
    client.post("/api/auth/phone-code/confirm", json={"code": code_of(key)})
    assert client.get("/api/bids").status_code == 200
    off = client.post("/api/auth/phone-code/off", json={"password": PASSWORD, "code": "000000"})
    assert off.status_code == 400 and "asks for a phone code" in off.json()["detail"]


def test_an_admin_can_help_someone_who_lost_the_phone(login, admin, executive, turn_on, db):
    client, *_ = turn_on(executive)
    boss = login(admin)
    assert next(u for u in boss.get("/api/users").json() if u["id"] == executive.id)["phone_code"] is True
    done = boss.patch(f"/api/users/{executive.id}", json={"turn_off_phone_code": True})
    assert done.json()["phone_code"] is False
    assert client.get("/api/auth/me").status_code == 401
    assert enter(login(), executive).json() == {"code_needed": False}
    assert db.query(RecoveryCode).count() == 0
    note = db.scalars(select(Notification).where(Notification.user_id == executive.id)).one()
    assert "turned off your phone code" in note.message
    boss, *_ = turn_on(admin)
    assert boss.patch(f"/api/users/{admin.id}", json={"turn_off_phone_code": True}).status_code == 400


def test_only_an_admin_sees_and_sets_the_rule(login, manager):
    client = login(manager)
    assert client.get("/api/login-rules").status_code == 403
    assert client.put("/api/login-rules", json={"phone_code_for": "nobody"}).status_code == 403


def test_the_key_is_stored_encrypted_and_never_shown_again(login, admin, executive, turn_on, db, caplog):
    client, key, codes = turn_on(executive)
    db.expire_all()
    user = db.get(User, executive.id)
    assert key not in user.phone_secret and user.phone_secret_pending is None
    stored = db.scalars(select(RecoveryCode.code_hash)).all()
    assert all(re.fullmatch("[0-9a-f]{64}", h) for h in stored)
    boss = login(admin)
    seen = [client.get("/api/auth/me"), client.get("/api/auth/phone-code"), boss.get("/api/users")]
    seen.append(boss.get("/api/activity"))
    assert all(r.status_code == 200 for r in seen)
    events = str([e.details for e in db.scalars(select(AuditEvent))])
    everything = "".join(r.text for r in seen) + events + caplog.text
    for secret in (key, user.phone_secret, *codes, *stored):
        assert secret not in everything


def test_the_qr_code_holds_the_key_and_the_account(login, executive, monkeypatch):
    texts = []
    real = phone_code.qrencoder.QRCode.addData
    monkeypatch.setattr(
        phone_code.qrencoder.QRCode, "addData", lambda self, t: (texts.append(t), real(self, t))[1]
    )
    new = login(executive).post("/api/auth/phone-code/start", json={"password": PASSWORD}).json()
    link = urlparse(texts[0])
    assert (link.scheme, link.netloc, link.path) == (
        "otpauth",
        "totp",
        f"/GeM%20Bids:{'executive%40example.com'}",
    )
    assert parse_qs(link.query) == {"secret": [new["key"]], "issuer": ["GeM Bids"]}
    assert new["qr_size"] > 20 and re.fullmatch(r"(M\d+ \d+h1v1h-1z)+", new["qr_path"])


def test_a_changed_secret_key_locks_the_code_but_not_the_recovery_codes(
    login, executive, turn_on, code_of, monkeypatch
):
    _, key, codes = turn_on(executive)
    monkeypatch.setattr(get_settings(), "secret_key", "another-secret-key")
    assert enter(login(), executive, code_of(key)).status_code == 401
    assert enter(login(), executive, codes[0]).status_code == 200


def test_the_only_admin_can_get_back_in_from_the_server(login, admin, turn_on, factory, monkeypatch):
    client, *_ = turn_on(admin)
    monkeypatch.setattr(bootstrap, "SessionLocal", factory)
    monkeypatch.setattr(sys, "argv", ["bootstrap", "--turn-off-phone-code", "nobody@example.com"])
    with pytest.raises(SystemExit, match="Nothing was changed"):
        bootstrap.main()
    monkeypatch.setattr(sys, "argv", ["bootstrap", "--turn-off-phone-code", admin.email])
    bootstrap.main()
    assert client.get("/api/auth/me").status_code == 401
    assert enter(login(), admin).json() == {"code_needed": False}
