from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import audit, phone_code, security
from app.config import get_settings
from app.db import get_db
from app.errors import AppError
from app.models import User
from app.permissions import permissions_for
from app.security import signed_in

router = APIRouter(prefix="/api/auth", tags=["auth"])
# These also work for someone who must still set up a phone code. Every other address refuses them.
Me = Annotated[User, Depends(signed_in)]
Db = Annotated[Session, Depends(get_db)]


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    code: str | None = Field(None, max_length=40)  # from the phone, or a recovery code


class LoginOut(BaseModel):
    code_needed: bool  # the password is right; send it again together with the code


class MeOut(BaseModel):
    id: int
    name: str
    email: str
    roles: list[str]
    permissions: list[str]
    phone_code: bool
    phone_code_missing: bool  # the company asks for one, so nothing else works until it is set up


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    code: str | None = Field(None, max_length=40)
    new_password: str = Field(min_length=12, max_length=200)


class ProofIn(BaseModel):
    password: str = Field(max_length=200)
    code: str | None = Field(None, max_length=40)


class PhoneCodeOut(BaseModel):
    on_since: datetime | None
    recovery_left: int
    required: bool


class NewKeyOut(BaseModel):
    key: str
    qr_size: int
    qr_path: str


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class RecoveryOut(BaseModel):
    recovery_codes: list[str]


def describe(db: Session, user: User) -> MeOut:
    return MeOut(
        id=user.id,
        name=user.name,
        email=user.email,
        roles=user.roles,
        permissions=sorted(permissions_for(user.roles)),
        phone_code=user.phone_code,
        phone_code_missing=not user.phone_code and phone_code.required(db, user),
    )


def set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        security.COOKIE,
        token,
        max_age=settings.session_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


def address_of(request: Request) -> str | None:
    if get_settings().vercel:  # there, every visitor comes through Vercel, which writes this header itself
        return request.headers.get("x-forwarded-for", "").split(",")[0].strip() or None
    return request.client.host if request.client else None


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Db) -> LoginOut:
    token = security.log_in(db, body.email.strip(), body.password, body.code, address_of(request))
    if token:
        set_cookie(response, token)
    return LoginOut(code_needed=token is None)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    if token := request.cookies.get(security.COOKIE):
        security.log_out(db, token)
        db.commit()
    response.delete_cookie(security.COOKIE, path="/")


@router.get("/me")
def me(user: Me, db: Db) -> MeOut:
    return describe(db, user)


def _end_other_sessions(db: Session, user: User, response: Response, action: str) -> None:
    """After a change to how someone logs in. Records it and commits; this browser stays logged in."""
    security.end_all_sessions(db, user.id)
    audit.record(db, company_id=user.company_id, actor_id=user.id, action=action)
    token = security.open_session(db, user)
    db.commit()
    set_cookie(response, token)


@router.post("/password")
def change_password(body: PasswordIn, request: Request, response: Response, user: Me, db: Db) -> MeOut:
    security.prove_again(db, user, body.current_password, body.code, address_of(request))
    user.password_hash = security.hash_password(body.new_password)
    security.forget_failures(db, user.id)
    _end_other_sessions(db, user, response, "user.password_changed")
    return describe(db, user)


# --- phone code ---------------------------------------------------------------------------------------


@router.get("/phone-code")
def phone_code_status(user: Me, db: Db) -> PhoneCodeOut:
    return PhoneCodeOut(
        on_since=user.phone_code_at,
        recovery_left=phone_code.recovery_left(db, user),
        required=phone_code.required(db, user),
    )


@router.post("/phone-code/start")
def phone_code_start(body: ProofIn, request: Request, user: Me, db: Db) -> NewKeyOut:
    """A new key, for the first phone or a new one. The old phone works until the new one is confirmed."""
    security.prove_again(db, user, body.password, body.code, address_of(request))
    key, size, path = phone_code.begin(user)
    db.commit()
    return NewKeyOut(key=key, qr_size=size, qr_path=path)


@router.post("/phone-code/confirm")
def phone_code_confirm(body: CodeIn, response: Response, user: Me, db: Db) -> RecoveryOut:
    db.refresh(user, with_for_update=True)
    if not user.phone_secret_pending:
        raise AppError("Start again: the QR code on this page is no longer valid.")
    codes = phone_code.confirm(db, user, body.code)
    if codes is None:
        raise AppError(
            "That code is not right. Enter the newest one, and set the phone's clock to automatic."
        )
    _end_other_sessions(db, user, response, "user.phone_code_on")
    return RecoveryOut(recovery_codes=codes)


@router.post("/phone-code/recovery-codes")
def phone_code_recovery_codes(body: ProofIn, request: Request, user: Me, db: Db) -> RecoveryOut:
    security.prove_again(db, user, body.password, body.code, address_of(request))
    if not user.phone_code:
        raise AppError("Turn the phone code on first.")
    codes = phone_code.new_recovery_codes(db, user)
    audit.record(db, company_id=user.company_id, actor_id=user.id, action="user.recovery_codes_new")
    db.commit()
    return RecoveryOut(recovery_codes=codes)


@router.post("/phone-code/off")
def phone_code_off(body: ProofIn, request: Request, response: Response, user: Me, db: Db) -> MeOut:
    if phone_code.required(db, user):
        raise AppError("Your company asks for a phone code, so it cannot be turned off.")
    security.prove_again(db, user, body.password, body.code, address_of(request))
    phone_code.turn_off(db, user)
    _end_other_sessions(db, user, response, "user.phone_code_off")
    return describe(db, user)
