import hashlib
import hmac
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .clock import utcnow
from .config import get_settings
from .db import get_db, get_sessionmaker
from .models import User, UserSession

ROLES = ("processor", "medical_reviewer", "supervisor", "admin", "auditor")

PERMISSIONS: dict[str, set[str]] = {
    "read": set(ROLES),
    "intake.import": {"processor", "supervisor"},
    "intake.review": {"processor", "supervisor"},
    "intake.retry": {"processor", "supervisor"},
    "work.claim": {"processor", "medical_reviewer", "supervisor"},
    "work.assign": {"supervisor"},
    "receipt.correct": {"processor", "supervisor"},
    "case.edit": {"processor", "supervisor"},
    "case.verify": {"processor", "supervisor"},
    "duplicate.decide": {"processor", "supervisor"},
    "medical.assess": {"medical_reviewer"},
    "followup.decide": {"medical_reviewer"},
    "export.generate": {"processor", "supervisor"},
    "export.release": {"supervisor"},
    "import.submit": {"processor", "supervisor"},
    "simulator.control": {"supervisor", "admin"},
    "alert.ack": {"processor", "medical_reviewer", "supervisor"},
    "alert.evaluate": {"supervisor", "admin"},
    "config.propose": {"supervisor", "admin"},
    "config.test": {"supervisor", "admin"},
    "config.approve": {"supervisor"},
    "config.activate": {"supervisor", "admin"},
    "audit.read": {"auditor", "supervisor", "admin"},
    "user.admin": {"admin"},
}

SESSION_COOKIE = "soh_session"
CSRF_COOKIE = "soh_csrf"
CSRF_HEADER = "x-csrf-token"

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def create_session(db: Session, user: User) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = utcnow()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=_sha(token),
            csrf_hash=_sha(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=get_settings().session_hours),
        )
    )
    return token, csrf


def _load_session(db: Session, request: Request) -> tuple[User, UserSession]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Not authenticated")
    sess = db.execute(select(UserSession).where(UserSession.token_hash == _sha(token))).scalar_one_or_none()
    if not sess or sess.revoked_at is not None or sess.expires_at <= utcnow():
        raise HTTPException(401, "Session expired")
    user = db.get(User, sess.user_id)
    if not user or not user.active:
        raise HTTPException(401, "Account inactive")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        supplied = request.headers.get(CSRF_HEADER, "")
        if not supplied or not hmac.compare_digest(_sha(supplied), sess.csrf_hash):
            raise HTTPException(403, "CSRF token missing or invalid")
    return user, sess


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user, _ = _load_session(db, request)
    request.state.user = user
    return user


def current_session(request: Request, db: Session = Depends(get_db)) -> UserSession:
    _, sess = _load_session(db, request)
    return sess


def _record_denial(user: User, permission: str, path: str) -> None:
    # Separate transaction so the denial evidence survives the rejected request.
    with get_sessionmaker()() as s:
        audit.record(s, user, "access_denied", "permission", None, reason=f"{permission} on {path}")
        s.commit()


def has_permission(user: User, permission: str) -> bool:
    return user.role in PERMISSIONS[permission]


def require(permission: str):
    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if not has_permission(user, permission):
            _record_denial(user, permission, request.url.path)
            raise HTTPException(403, f"Role '{user.role}' is not permitted to perform '{permission}'")
        return user

    return dep


def reauthenticate(db: Session, user: User, password: str | None) -> None:
    """Critical signing requires the signer to re-enter their password for this action."""
    settings = get_settings()
    if user.failed_attempts >= settings.reauth_max_failures:
        raise HTTPException(423, "Account locked after repeated failed re-authentication; contact an administrator")
    if not password or not verify_password(user.password_hash, password):
        with get_sessionmaker()() as s:
            u = s.get(User, user.id)
            u.failed_attempts += 1
            audit.record(s, u, "reauthentication_failed", "user", u.id)
            s.commit()
        raise HTTPException(403, "Re-authentication failed: signature password not accepted")
    if user.failed_attempts:
        user.failed_attempts = 0
