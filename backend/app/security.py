import hashlib
import hmac
import ipaddress
import secrets
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import alerts, audit, phone_code
from app.config import DEMO_PASSWORD, get_settings
from app.db import get_db, utcnow
from app.errors import AppError, Forbidden
from app.models import LoginFailure, User, UserSession
from app.permissions import Permission, permissions_for

COOKIE = "gem_session"
WRONG_LOGIN = "Email or password is incorrect, or the account is locked for a few minutes."
WRONG_PASSWORD = "Your current password is incorrect, or your login is locked for a few minutes."  # noqa: S105
WRONG_CODE = "That code is not right, is too old, or was already used. Enter the newest one."
TOO_MANY_CODES = (
    "Too many wrong codes today. Use a recovery code, or ask an admin to turn off your phone code."
)
_hasher = PasswordHasher()
# Verified when the email is unknown, so response time does not reveal which accounts exist.
_dummy_hash = _hasher.hash(secrets.token_urlsafe(16))


class NotLoggedIn(AppError):
    status_code = 401


class TooManyLogins(AppError):
    status_code = 429


def network_of(address: str | None) -> str:
    """One IPv6 customer owns a whole /64, so those addresses count as one."""
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def prove(
    db: Session,
    user: User | None,
    password: str,
    code: str | None,
    address: str | None,
    refused: type[AppError] = NotLoggedIn,
) -> bool:
    """Check the password, and the phone code if this person uses one. False: only the code is missing.

    The caller holds the lock on the user, so that attempts made at the same moment are counted one by one.
    Wrong attempts are saved and raise `refused`. They block the account only for the network they come from,
    so an outsider cannot lock the owner out. Only a guess spread over many networks blocks it for everyone.
    """
    settings, network, now = get_settings(), network_of(address), utcnow()
    minutes = settings.lockout_minutes
    since = now - timedelta(minutes=minutes)

    def failures(*where, since: datetime = since) -> int:
        query = select(func.count()).select_from(LoginFailure).where(LoginFailure.created_at > since, *where)
        return db.scalar(query) or 0

    here = LoginFailure.address == network
    if failures(here) >= settings.max_failed_logins_per_address:
        raise TooManyLogins(f"Too many wrong logins from your network. Try again in {minutes} minutes.")
    known = user is not None and user.is_active
    matches = verify_password(user.password_hash if known else _dummy_hash, password)
    mine = LoginFailure.user_id == (user.id if user else None)
    before = (failures(mine, here), failures(mine)) if known else (0, 0)
    limits = (settings.max_failed_logins, settings.max_failed_logins_per_account)
    blocked = any(n >= limit for n, limit in zip(before, limits, strict=True))

    message, wrong_code = WRONG_LOGIN if refused is NotLoggedIn else WRONG_PASSWORD, False
    if known and matches and not blocked:
        if not user.phone_code:
            return True
        if not (code or "").strip():
            return False
        # Six digits can be guessed in the long run, so they have a daily limit. Recovery codes cannot.
        a_day = now - timedelta(days=1)
        guesses = failures(mine, LoginFailure.wrong_code, since=a_day)
        spent = guesses >= settings.max_wrong_codes_per_day and not phone_code.is_recovery(code)
        if not spent and phone_code.accept(db, user, code):
            if phone_code.is_recovery(code):
                _recovery_code_used(db, user)
            return True
        message, wrong_code = TOO_MANY_CODES if spent else WRONG_CODE, True

    db.add(LoginFailure(address=network, user_id=user.id if known else None, wrong_code=wrong_code))
    if known and not blocked and any(n + 1 >= limit for n, limit in zip(before, limits, strict=True)):
        details = {"user_id": user.id, "email": user.email, "address": network}
        if wrong_code:
            details["wrong_code"] = True
            people = {user.id, *alerts.people_with(db, user.company_id, Permission.MANAGE_SETTINGS)}
            alerts.notify(
                db,
                user.company_id,
                people,
                alerts.Kind.SYSTEM,
                f"Someone entered the right password of {user.name} and then wrong phone codes. "
                f"If this was not {user.name}, change the password now.",
            )
        audit.record(db, company_id=user.company_id, actor_id=None, action="user.locked", details=details)
    db.commit()
    raise refused(message)


def _recovery_code_used(db: Session, user: User) -> None:
    left = phone_code.recovery_left(db, user)
    audit.record(
        db,
        company_id=user.company_id,
        actor_id=user.id,
        action="user.recovery_code_used",
        details={"left": left},
    )
    alerts.notify(
        db,
        user.company_id,
        [user.id],
        alerts.Kind.SYSTEM,
        f"A recovery code was used for your login. {left} left. "
        "If this was not you, change your password now.",
        link="/phone-code",
    )


def log_in(
    db: Session, email: str, password: str, code: str | None = None, address: str | None = None
) -> str | None:
    """Open a session and return its token, or None if the phone code is still needed. Commits."""
    if password == DEMO_PASSWORD and get_settings().is_production:  # it is printed in the README
        raise Forbidden("Demo logins do not work here. Use your own login.")
    user = db.scalar(select(User).where(User.email == email.lower()).with_for_update())
    if not prove(db, user, password, code, address):
        db.rollback()
        return None
    here = LoginFailure.address == network_of(address)
    db.execute(delete(LoginFailure).where(LoginFailure.user_id == user.id, here))
    token = open_session(db, user)
    db.commit()
    return token


def prove_again(db: Session, user: User, password: str, code: str | None, address: str | None) -> None:
    """Before someone who is logged in changes how they log in. A stolen session is not enough for it."""
    db.refresh(user, with_for_update=True)
    if not prove(db, user, password, code, address, refused=AppError):
        raise AppError("Enter the code from your phone, or a recovery code, as well.")


def open_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    expires = utcnow() + timedelta(hours=get_settings().session_hours)
    db.add(UserSession(token_hash=_hash_token(token), user_id=user.id, expires_at=expires))
    return token


def forget_failures(db: Session, user_id: int) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.user_id == user_id))


def log_out(db: Session, token: str) -> None:
    db.execute(delete(UserSession).where(UserSession.token_hash == _hash_token(token)))


def end_all_sessions(db: Session, user_id: int) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user_id))


def signed_in(request: Request, db: Session = Depends(get_db)) -> User:
    """Anyone with a session, also someone who must still set up a phone code. See `current_user`."""
    token = request.cookies.get(COOKIE)
    user = token and db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == _hash_token(token),
            UserSession.expires_at > utcnow(),
            User.is_active,
        )
    )
    if not user:
        raise NotLoggedIn("Please log in.")
    return user


def current_user(user: User = Depends(signed_in), db: Session = Depends(get_db)) -> User:
    if not user.phone_code and phone_code.required(db, user):
        raise Forbidden("Set up the phone code for your login first.")
    return user


def require(permission: Permission):
    def check(user: User = Depends(current_user)) -> User:
        if permission not in permissions_for(user.roles):
            raise Forbidden("Your role does not allow this.")
        return user

    return check


def sign_file(file_id: int, expires: int) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"file:{file_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def file_signature_ok(file_id: int, expires: int, signature: str) -> bool:
    fresh = expires >= int(utcnow().timestamp())
    return fresh and hmac.compare_digest(sign_file(file_id, expires), signature)
