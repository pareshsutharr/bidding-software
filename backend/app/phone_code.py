"""The second step at login: a 6-digit code from an authenticator app on the phone (TOTP, RFC 6238).

This protects the login of this app only. It has nothing to do with the OTP that GeM sends, which the app
never asks for. The key is stored encrypted, recovery codes only as hashes, and neither is ever logged.
"""

import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from reportlab.graphics.barcode import qrencoder
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import Company, RecoveryCode, User

APP_NAME = "GeM Bids"
STEP_SECONDS = 30
RECOVERY_CODES = 8
RULES = {"nobody": set(), "deciders": {"manager", "admin"}, "everyone": {"executive", "manager", "admin"}}


def _box() -> Fernet:
    key = hmac.new(get_settings().secret_key.encode(), b"phone-code", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _open(sealed: str | None) -> str | None:
    """None when there is no key, or when SECRET_KEY is no longer the one it was stored with."""
    try:
        return _box().decrypt(sealed.encode()).decode() if sealed else None
    except InvalidToken:
        return None


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), step.to_bytes(8, "big"), hashlib.sha1).digest()
    start = digest[-1] & 15
    return f"{(int.from_bytes(digest[start : start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def _step_of(secret: str, code: str, after: int | None) -> int | None:
    """The time step this code belongs to. One step early or late is accepted, a used one is not."""
    now = int(time.time()) // STEP_SECONDS
    for step in (now, now - 1, now + 1):
        if hmac.compare_digest(code_at(secret, step), code) and (after is None or step > after):
            return step
    return None


def _clean(code: str) -> str:
    return "".join(c for c in code.upper() if c.isascii() and c.isalnum())


def is_recovery(code: str) -> bool:
    return len(_clean(code)) > 6


def _hash(recovery_code: str) -> str:
    return hashlib.sha256(_clean(recovery_code).encode()).hexdigest()


def accept(db: Session, user: User, code: str) -> bool:
    """Whether the code is right. It is used up at once. The caller holds the lock on the user."""
    if is_recovery(code):
        used = db.scalar(
            update(RecoveryCode)
            .where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == _hash(code),
                RecoveryCode.used_at.is_(None),
            )
            .values(used_at=utcnow())
            .returning(RecoveryCode.id)
        )
        return used is not None
    secret = _open(user.phone_secret)
    step = _step_of(secret, _clean(code), user.phone_code_step) if secret else None
    if step is None:
        return False
    user.phone_code_step = step
    return True


def begin(user: User) -> tuple[str, int, str]:
    """A new key that counts only after a first code: the key, and its QR code as size and drawing."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    user.phone_secret_pending = _box().encrypt(secret.encode()).decode()
    label = f"{quote(APP_NAME)}:{quote(user.email)}"
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(f"otpauth://totp/{label}?secret={secret}&issuer={quote(APP_NAME)}")
    code.make()
    size = code.getModuleCount()
    dark = (f"M{x} {y}h1v1h-1z" for y in range(size) for x in range(size) if code.isDark(y, x))
    return secret, size, "".join(dark)


def confirm(db: Session, user: User, code: str) -> list[str] | None:
    """Turns the new key on if the code is right, and gives new recovery codes."""
    secret = _open(user.phone_secret_pending)
    step = _step_of(secret, _clean(code), None) if secret else None
    if step is None:
        return None
    user.phone_secret, user.phone_secret_pending = user.phone_secret_pending, None
    user.phone_code_at, user.phone_code_step = utcnow(), step
    return new_recovery_codes(db, user)


def new_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = [base64.b32encode(secrets.token_bytes(10)).decode() for _ in range(RECOVERY_CODES)]
    db.add_all(RecoveryCode(user_id=user.id, code_hash=_hash(c)) for c in codes)
    return ["-".join(c[i : i + 4] for i in range(0, 16, 4)) for c in codes]


def recovery_left(db: Session, user: User) -> int:
    query = select(func.count()).select_from(RecoveryCode)
    return db.scalar(query.where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))) or 0


def turn_off(db: Session, user: User) -> None:
    user.phone_secret = user.phone_secret_pending = user.phone_code_at = user.phone_code_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))


def required(db: Session, user: User) -> bool:
    rule = db.scalar(select(Company.phone_code_for).where(Company.id == user.company_id))
    return bool(RULES[rule or "nobody"] & set(user.roles))
