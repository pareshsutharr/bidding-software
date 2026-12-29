from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import alerts, apify, audit, backups, downloads, phone_code, security
from app.config import get_settings
from app.db import get_db
from app.errors import AppError, Conflict, Forbidden, NotFound
from app.models import BackupReport, Company, DataSource, Job, SyncRun, User
from app.permissions import Permission, Role, permissions_for
from app.security import require
from app.worker import queue_sync

router = APIRouter(prefix="/api", tags=["settings"])
Admin = Annotated[User, Depends(require(Permission.MANAGE_SETTINGS))]
Viewer = Annotated[User, Depends(require(Permission.VIEW_BIDS))]
Db = Annotated[Session, Depends(get_db)]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    roles: list[str]
    is_active: bool
    phone_code: bool


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    roles: list[Role] = Field(min_length=1)
    password: str = Field(min_length=12, max_length=200)


class UserPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    roles: list[Role] | None = Field(None, min_length=1)
    is_active: bool | None = None
    password: str | None = Field(None, min_length=12, max_length=200)
    turn_off_phone_code: bool = False  # for someone who lost the phone and the recovery codes


@router.get("/people")
def people(user: Viewer, db: Db) -> list[dict]:
    """Names of people who can own a bid."""
    users = db.scalars(
        select(User).where(User.company_id == user.company_id, User.is_active).order_by(User.name)
    )
    return [{"id": u.id, "name": u.name} for u in users if Permission.WORK_BIDS in permissions_for(u.roles)]


@router.get("/users")
def list_users(user: Admin, db: Db) -> list[UserOut]:
    return db.scalars(select(User).where(User.company_id == user.company_id).order_by(User.name)).all()


@router.post("/users", status_code=201)
def create_user(body: UserIn, admin: Admin, db: Db) -> UserOut:
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise Conflict("Someone already uses this email.")
    user = User(
        company_id=admin.company_id,
        email=email,
        name=body.name.strip(),
        roles=sorted(set(body.roles)),
        password_hash=security.hash_password(body.password),
    )
    db.add(user)
    db.flush()
    audit.record(
        db,
        company_id=admin.company_id,
        actor_id=admin.id,
        action="user.created",
        details={"user_id": user.id, "email": email, "roles": user.roles},
    )
    db.commit()
    return user


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserPatch, admin: Admin, db: Db) -> UserOut:
    # Lock all of the company's users, so two admins cannot remove each other at the same moment.
    users = db.scalars(
        select(User)
        .where(User.company_id == admin.company_id)
        .order_by(User.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if not admin.is_active or Role.ADMIN not in admin.roles:
        raise Forbidden("Your role does not allow this.")  # another admin just removed it
    user = next((u for u in users if u.id == user_id), None)
    if user is None:
        raise NotFound("User not found.")
    changes: dict = {}
    if body.name is not None:
        user.name = body.name.strip()
    if body.roles is not None and set(body.roles) != set(user.roles):
        changes["roles"] = {"old": user.roles, "new": sorted(set(body.roles))}
        user.roles = sorted(set(body.roles))
    if body.is_active is not None and body.is_active != user.is_active:
        changes["is_active"] = {"old": user.is_active, "new": body.is_active}
        user.is_active = body.is_active
    if body.password is not None:
        changes["password_reset"] = True
        user.password_hash = security.hash_password(body.password)
        security.forget_failures(db, user.id)
    if body.turn_off_phone_code and user.phone_code:
        if user.id == admin.id:
            raise AppError("Turn off your own phone code under your name, Phone code.")
        changes["phone_code_off"] = True
        phone_code.turn_off(db, user)
    if not any(u.is_active and Role.ADMIN in u.roles for u in users):
        raise AppError("At least one active admin is needed.")
    if changes:
        new_login = {"password_reset", "phone_code_off"} & changes.keys()
        if new_login or not user.is_active:
            security.end_all_sessions(db, user.id)
        if new_login and user.id != admin.id:
            what = " and ".join(
                text
                for key, text in (
                    ("password_reset", "changed your password"),
                    ("phone_code_off", "turned off your phone code"),
                )
                if key in changes
            )
            alerts.notify(
                db,
                admin.company_id,
                [user.id],
                alerts.Kind.SYSTEM,
                f"{admin.name} {what}. If you did not ask for this, tell another admin.",
                link="/phone-code",
            )
        audit.record(
            db,
            company_id=admin.company_id,
            actor_id=admin.id,
            action="user.updated",
            details={"user_id": user.id, **changes},
        )
    db.commit()
    return user


class LoginRules(BaseModel):
    phone_code_for: Literal["nobody", "deciders", "everyone"]


@router.get("/login-rules")
def login_rules(admin: Admin, db: Db) -> LoginRules:
    return LoginRules(phone_code_for=db.get_one(Company, admin.company_id).phone_code_for)


@router.put("/login-rules")
def save_login_rules(body: LoginRules, admin: Admin, db: Db) -> LoginRules:
    company = db.get_one(Company, admin.company_id, with_for_update=True)
    if body.phone_code_for != "nobody" and not admin.phone_code:
        raise AppError("Turn on your own phone code first, so that you know it works.")
    if body.phone_code_for != company.phone_code_for:
        audit.record(
            db,
            company_id=admin.company_id,
            actor_id=admin.id,
            action="user.phone_code_rule",
            details={"old": company.phone_code_for, "new": body.phone_code_for},
        )
        company.phone_code_for = body.phone_code_for
        db.commit()
    return body


class BackupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ok: bool
    message: str | None
    filename: str | None
    size_bytes: int | None
    new_files: int | None
    created_at: datetime


class BackupsOut(BaseModel):
    state: backups.State
    warning: str | None
    warn_hours: int
    last_good: BackupOut | None
    reports: list[BackupOut]


@router.get("/backups")
def backup_status(admin: Admin, db: Db) -> BackupsOut:
    return BackupsOut(
        state=backups.state(db),
        warning=backups.summary(db),
        warn_hours=get_settings().backup_warn_hours,
        last_good=backups.latest(db, good=True),
        reports=db.scalars(select(BackupReport).order_by(BackupReport.id.desc()).limit(14)).all(),
    )


# These have places of their own, or are no longer sources: those rows stay because past runs point to them.
NOT_LISTED = (apify.KIND, "tender_iq", "gem_site", downloads.KIND)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    attempt: int
    created_count: int
    updated_count: int
    unchanged_count: int
    failed_count: int
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class SourceOut(BaseModel):
    id: int
    kind: str
    name: str
    enabled: bool
    interval_minutes: int | None
    last_success_at: datetime | None
    sync_waiting: bool
    runs: list[RunOut]


class SourcePatch(BaseModel):
    enabled: bool
    interval_minutes: int | None = Field(ge=5, le=7 * 24 * 60)


def _source(db: Session, admin: User, source_id: int) -> DataSource:
    source = db.scalar(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.company_id == admin.company_id,
            DataSource.kind.not_in(NOT_LISTED),
        )
    )
    if source is None:
        raise NotFound("Data source not found.")
    return source


def _source_out(db: Session, source: DataSource) -> SourceOut:
    runs = db.scalars(
        select(SyncRun).where(SyncRun.source_id == source.id).order_by(SyncRun.id.desc()).limit(10)
    ).all()
    waiting = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.dedupe_key == f"sync:{source.id}", Job.status.in_(("queued", "running")))
    )
    return SourceOut(
        id=source.id,
        kind=source.kind,
        name=source.name,
        enabled=source.enabled,
        interval_minutes=source.interval_minutes,
        last_success_at=source.last_success_at,
        sync_waiting=bool(waiting),
        runs=[RunOut.model_validate(r) for r in runs],
    )


@router.get("/sources")
def list_sources(admin: Admin, db: Db) -> list[SourceOut]:
    sources = db.scalars(
        select(DataSource)
        .where(DataSource.company_id == admin.company_id, DataSource.kind.not_in(NOT_LISTED))
        .order_by(DataSource.id)
    )
    return [_source_out(db, s) for s in sources]


@router.put("/sources/{source_id}")
def update_source(source_id: int, body: SourcePatch, admin: Admin, db: Db) -> SourceOut:
    source = _source(db, admin, source_id)
    audit.record(
        db,
        company_id=admin.company_id,
        actor_id=admin.id,
        action="source.updated",
        details={"source_id": source.id, **body.model_dump()},
    )
    source.enabled, source.interval_minutes = body.enabled, body.interval_minutes
    db.commit()
    return _source_out(db, source)


@router.post("/sources/{source_id}/sync", status_code=202)
def sync_now(source_id: int, admin: Admin, db: Db) -> SourceOut:
    source = _source(db, admin, source_id)
    if not source.enabled:
        raise Conflict("Turn the source on first.")
    if not queue_sync(db, source.id):
        raise Conflict("A sync is already waiting or running.")
    db.commit()
    return _source_out(db, source)
