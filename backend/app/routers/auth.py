from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..clock import utcnow
from ..config import get_settings
from ..db import get_db
from ..models import User, UserSession
from ..security import (
    CSRF_COOKIE,
    PERMISSIONS,
    SESSION_COOKIE,
    create_session,
    current_session,
    current_user,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


def user_view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role,
            "permissions": sorted(p for p, roles in PERMISSIONS.items() if user.role in roles)}


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    settings = get_settings()
    user = db.execute(select(User).where(User.username == body.username).with_for_update()).scalar_one_or_none()
    if user is None:
        raise HTTPException(401, "Invalid username or password")
    if not user.active or user.failed_attempts >= settings.reauth_max_failures:
        audit.record(db, user, "login_refused_locked", "user", user.id)
        db.commit()
        raise HTTPException(423, "Account locked or inactive; contact an administrator")
    if not verify_password(user.password_hash, body.password):
        user.failed_attempts += 1
        audit.record(db, user, "login_failed", "user", user.id)
        db.commit()
        raise HTTPException(401, "Invalid username or password")
    user.failed_attempts = 0
    token, csrf = create_session(db, user)
    audit.record(db, user, "login", "user", user.id)
    db.commit()
    secure = settings.cookie_secure
    max_age = settings.session_hours * 3600
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="strict", secure=secure, max_age=max_age, path="/")
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="strict", secure=secure, max_age=max_age, path="/")
    return {"user": user_view(user), "csrf_token": csrf}


@router.post("/logout")
def logout(response: Response, sess: UserSession = Depends(current_session), user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    s = db.get(UserSession, sess.id)
    s.revoked_at = utcnow()
    audit.record(db, user, "logout", "user", user.id)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_view(user)
