"""The warning when a backup failed, or when none came."""

import sys
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import backups
from app.config import get_settings
from app.db import utcnow
from app.models import BackupReport, Notification

HOUR = timedelta(hours=1)


@pytest.fixture
def report(db):
    def report(hours_ago=0, ok=True, **fields):
        fields = {"filename": "db-1.dump", "size_bytes": 5_000_000, "new_files": 2} | fields if ok else fields
        row = BackupReport(ok=ok, created_at=utcnow() - hours_ago * HOUR, **fields)
        db.add(row)
        db.commit()
        return row

    return report


def told(db):
    return [(n.user_id, n.message) for n in db.scalars(select(Notification).order_by(Notification.id))]


def test_a_failed_backup_is_told_to_admins_once(db, admin, manager, executive, report, login):
    report(24)
    report(0, ok=False, message="The database could not be saved.")
    assert backups.check(db) == 1 and backups.check(db) == 0
    [(who, text)] = told(db)
    assert who == admin.id
    assert "The database could not be saved." in text and "The last good backup is from" in text
    report(0, ok=False, message="The disk is full.")
    assert backups.check(db) == 1  # the next night it failed again
    page = login(admin).get("/api/backups").json()
    assert page["state"] == "failed" and "disk is full" in page["warning"] and page["last_good"]["ok"]
    report(0)
    assert backups.check(db) == 0
    page = login(admin).get("/api/backups").json()
    assert (page["state"], page["warning"], len(page["reports"])) == ("ok", None, 4)


def test_no_news_for_two_days_is_a_warning_too(db, admin, report):
    report(47)
    assert backups.state(db) == "ok" and backups.check(db) == 0
    now = utcnow() + 2 * HOUR
    assert backups.state(db, now) == "late"
    assert backups.check(db, now) == 1 and backups.check(db, now + HOUR) == 0
    assert "No backup was made for more than 48 hours" in told(db)[0][1]
    assert backups.check(db, now + timedelta(days=6)) == 1  # a reminder each week
    assert backups.check(db, now + timedelta(days=7)) == 0


def test_failing_and_then_silence(db, admin, report):
    report(60, ok=False, message="The database could not be saved.")
    assert backups.check(db) == 1
    assert told(db)[0][1].endswith("There is no good backup.")


def test_own_computer_without_backups_gets_no_alert_but_a_server_does(db, admin, company, monkeypatch, login):
    company.created_at = utcnow() - timedelta(days=30)
    db.commit()
    assert backups.state(db) == "never" and backups.check(db) == 0
    assert login(admin).get("/api/backups").json()["last_good"] is None
    monkeypatch.setattr(get_settings(), "environment", "production")
    assert backups.state(db) == "late" and backups.check(db) == 1


def test_the_late_warning_can_be_turned_off(db, admin, report, monkeypatch):
    report(500)
    monkeypatch.setattr(get_settings(), "backup_warn_hours", 0)
    assert backups.state(db) == "ok" and backups.check(db) == 0


def test_only_admins_see_it(login, manager, executive, admin):
    for user in (manager, executive):
        assert login(user).get("/api/backups").status_code == 403
    kinds = [k["kind"] for k in login(admin).get("/api/alerts/preferences").json()["kinds"]]
    assert kinds == ["system"]
    assert "system" not in [k["kind"] for k in login(manager).get("/api/alerts/preferences").json()["kinds"]]


def test_what_the_script_reports(db, factory, report, monkeypatch):
    monkeypatch.setattr(backups, "SessionLocal", factory)
    ancient_good, ancient_bad = report(24 * 200), report(24 * 199, ok=False, message="x")

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["backups", *args])
        backups.main()

    run("failed", "The files could not be copied." * 50)
    left = db.scalars(select(BackupReport).order_by(BackupReport.id)).all()
    assert [r.id for r in left][0] == ancient_good.id and ancient_bad.id not in [r.id for r in left]
    assert len(left[-1].message) == 500 and left[-1].ok is False
    run("ok", "--file", "db-2.dump", "--size", "1234", "--new-files", "3")
    good = backups.latest(db)
    assert (good.ok, good.filename, good.size_bytes, good.new_files) == (True, "db-2.dump", 1234, 3)
