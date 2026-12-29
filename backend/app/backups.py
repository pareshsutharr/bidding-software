"""What scripts/backup.sh reports, and the warning to admins when a backup failed or stopped coming.

python -m app.backups ok --file db-20261228-020000.dump --size 1234 --new-files 3
python -m app.backups failed "The database could not be saved."
"""

import argparse
import logging
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import alerts
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.models import BackupReport, Company
from app.permissions import Permission
from app.timezone import IST

LINK = "/settings?tab=backups"
State = Literal["never", "ok", "failed", "late"]


def latest(db: Session, good: bool | None = None) -> BackupReport | None:
    query = select(BackupReport).order_by(BackupReport.id.desc()).limit(1)
    return db.scalar(query if good is None else query.where(BackupReport.ok.is_(good)))


def state(db: Session, now: datetime | None = None) -> State:
    """ "late" means that nothing was heard for too long: neither a good backup nor a failed one."""
    hours = get_settings().backup_warn_hours
    oldest = (now or utcnow()) - timedelta(hours=hours or 24 * 365 * 100)  # 0 turns this warning off
    last = latest(db)
    if last is None:
        # On a server backups are a must. On someone's own computer the settings page only says so.
        began = db.scalar(select(Company.created_at).order_by(Company.id).limit(1))
        return "late" if get_settings().is_production and began and began < oldest else "never"
    if last.created_at < oldest:
        return "late"
    return "ok" if last.ok else "failed"


def _day(moment: datetime) -> str:
    return moment.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def summary(db: Session, now: datetime | None = None) -> str | None:
    """The warning in one sentence or two, or None when all is well."""
    now, found = now or utcnow(), state(db, now)
    if found in ("ok", "never"):
        return None
    good = latest(db, good=True)
    last_good = (
        f"The last good backup is from {_day(good.created_at)}." if good else "There is no good backup."
    )
    if found == "failed" and (last := latest(db)):
        return f"The backup of {_day(last.created_at)} failed. {last.message or ''} {last_good}"
    return f"No backup was made for more than {get_settings().backup_warn_hours} hours. {last_good}"


def check(db: Session, now: datetime | None = None) -> int:
    """Run by the worker. One alert for each failed backup, and one a week while none come at all."""
    now = now or utcnow()
    text = summary(db, now)
    if text is None:
        return 0
    last = latest(db)
    key = f"backup:{last.id if last else 0}"
    if state(db, now) == "late":
        began = (
            last.created_at if last else db.scalar(select(Company.created_at).order_by(Company.id).limit(1))
        )
        key += f":late:{(now - began).days // 7 if began else 0}"
    told = 0
    for company_id in db.scalars(select(Company.id)).all():
        admins = alerts.people_with(db, company_id, Permission.MANAGE_SETTINGS)
        told += alerts.notify(db, company_id, admins, alerts.Kind.SYSTEM, text, link=LINK, key=key)
    db.commit()
    return told


def record(db: Session, report: BackupReport) -> None:
    db.add(report)
    db.flush()
    keep = [r.id for r in (report, latest(db, good=True)) if r]
    old = utcnow() - timedelta(days=90)
    db.execute(delete(BackupReport).where(BackupReport.created_at < old, BackupReport.id.not_in(keep)))
    db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.backups")
    commands = parser.add_subparsers(dest="result", required=True)
    good = commands.add_parser("ok")
    good.add_argument("--file", required=True)
    good.add_argument("--size", type=int, required=True)
    good.add_argument("--new-files", type=int, default=0)
    commands.add_parser("failed").add_argument("message")
    args = parser.parse_args()
    if args.result == "ok":
        report = BackupReport(ok=True, filename=args.file, size_bytes=args.size, new_files=args.new_files)
    else:
        report = BackupReport(ok=False, message=args.message[:500])
    with SessionLocal() as db:
        record(db, report)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
