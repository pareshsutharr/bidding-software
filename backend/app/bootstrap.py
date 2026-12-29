"""First-run setup: creates the first admin, or demo data when SEED_DEMO_DATA=true.

Does nothing if any user already exists, so it is safe to run at every start.
"""

import logging
import sys
from datetime import timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import audit, phone_code, scoring
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.ingestion import sync_source
from app.models import Bid, Company, DataSource, Keyword, User
from app.security import end_all_sessions, hash_password, verify_password
from app.workflow import transition

log = logging.getLogger("bootstrap")
DEMO_PASSWORD = "demo-password-123"  # noqa: S105
DEMO_USERS = [
    ("Demo Executive", "executive@example.com", ["executive"]),
    ("Demo Executive Two", "executive2@example.com", ["executive"]),
    ("Demo Manager", "manager@example.com", ["manager"]),
    ("Demo Admin", "admin@example.com", ["admin"]),
]


def _demo_keywords(company_id: int) -> list[Keyword]:
    words = [("chair", "Furniture"), ("CCTV", "Security"), ("LED", "Electrical")]
    return [
        Keyword(company_id=company_id, text=t, category=c, match="contains", exclude=[]) for t, c in words
    ]


def seed_demo(db: Session, bid_count: int = 10_000) -> None:
    company = Company(name="Demo Company (mock data)")
    db.add(company)
    db.flush()
    password = hash_password(DEMO_PASSWORD)
    users = [
        User(company_id=company.id, name=n, email=e, roles=r, password_hash=password)
        for n, e, r in DEMO_USERS
    ]
    source = DataSource(
        company_id=company.id,
        kind="mock",
        name="Mock bids (invented data)",
        config={"count": bid_count, "seed": 7, "anchor": utcnow().isoformat()},
    )
    db.add_all([*users, source, *_demo_keywords(company.id)])
    db.commit()
    sync_source(db, {"source_id": source.id}, attempt=1, last=True)

    # Put some bids into the workflow through the normal rules, so every screen has something to show.
    executive, second, manager, _ = users
    now = utcnow()
    bids = db.scalars(
        select(Bid)
        .where(
            Bid.company_id == company.id,
            Bid.status == "NEW",
            Bid.closes_at > now + timedelta(days=1),
        )
        .order_by(Bid.id)
        .limit(24)
        .with_for_update()
    ).all()
    for index, bid in enumerate(bids):
        owner = executive if index % 3 else second
        transition(db, bid, "shortlist", owner)
        bid.priority = ("high", "medium", "low")[index % 3]
        if index % 2:
            transition(
                db, bid, "request_decision", owner, "Go: matches our range and the timeline is workable."
            )
        if index % 6 == 1:
            transition(db, bid, "approve_go", manager, "Approved.")
    db.commit()
    scoring.rescore(db)
    log.info("demo data ready: %s bids", bid_count)


def open_demo_logins(db: Session) -> list[str]:
    """Demo logins that still have the password printed in the README."""
    emails = [email for _, email, _ in DEMO_USERS]
    users = db.scalars(select(User).where(User.email.in_(emails), User.is_active))
    return [u.email for u in users if verify_password(u.password_hash, DEMO_PASSWORD)]


def turn_off_demo_logins(db: Session) -> None:
    """For moving a tried-out copy to a server: `python -m app.bootstrap --turn-off-demo-logins`."""
    emails = [email for _, email, _ in DEMO_USERS]
    demo = db.scalars(select(User).where(User.email.in_(emails), User.is_active).with_for_update()).all()
    others = db.scalars(select(User).where(User.email.not_in(emails), User.is_active)).all()
    if not any("admin" in u.roles for u in others):
        sys.exit("Nothing was changed: no other admin can log in. Add your own admin login first.")
    for user in demo:
        user.is_active = False
        end_all_sessions(db, user.id)
        audit.record(
            db,
            company_id=user.company_id,
            actor_id=None,
            action="user.updated",
            details={"user_id": user.id, "is_active": {"old": True, "new": False}},
        )
    db.commit()
    log.info("turned off %s demo logins", len(demo))


def turn_off_phone_code(db: Session, email: str) -> None:
    """For the only admin, without phone and recovery codes: `… app.bootstrap --turn-off-phone-code EMAIL`."""
    user = db.scalar(select(User).where(User.email == email.lower()).with_for_update())
    if user is None or not user.phone_code:
        sys.exit("Nothing was changed: no login with this email uses a phone code.")
    phone_code.turn_off(db, user)
    end_all_sessions(db, user.id)
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=None,
        action="user.updated",
        details={"user_id": user.id, "phone_code_off": True},
    )
    db.commit()
    log.info("the phone code is off; log in with the password and set it up again")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = get_settings()
    with SessionLocal() as db:
        # Several containers may start together; only one may set up.
        db.execute(text("SELECT pg_advisory_lock(727001)"))
        if "--turn-off-demo-logins" in sys.argv:
            turn_off_demo_logins(db)
            return
        if "--turn-off-phone-code" in sys.argv:
            turn_off_phone_code(db, sys.argv[-1])
            return
        if settings.is_production and (open_logins := open_demo_logins(db)):
            sys.exit(
                "These demo logins still have the public demo password, so the app will not start: "
                f"{', '.join(open_logins)}. See docs/server-setup.md, 'If demo logins block the start'."
            )
        if db.scalar(select(User.id).limit(1)):
            return
        if settings.seed_demo_data:
            seed_demo(db)
            return
        if not settings.bootstrap_admin_email or len(settings.bootstrap_admin_password) < 12:
            sys.exit(
                "No users exist. Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD (12+ characters), "
                "or SEED_DEMO_DATA=true for a demo."
            )
        company = Company(name=settings.bootstrap_company)
        db.add(company)
        db.flush()
        db.add(
            User(
                company_id=company.id,
                name="Administrator",
                email=settings.bootstrap_admin_email.lower(),
                roles=["admin"],
                password_hash=hash_password(settings.bootstrap_admin_password),
            )
        )
        db.commit()
        log.info("created the first admin")


if __name__ == "__main__":
    main()
