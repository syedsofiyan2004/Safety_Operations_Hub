"""Administrator-only account lifecycle. Account identities and audit records are retained."""
from fastapi import HTTPException
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from . import audit
from .assignments import ELIGIBLE, PENDING_ITEM_STATES
from .clock import utcnow
from .config import get_settings
from .intake.service import OPEN_QUARANTINE
from .models import Case, IntakeItem, IntakeQuarantine, ReportingClock, TaskTiming, User, UserSession
from .security import hash_password, reauthenticate


def view(user: User) -> dict:
    return {"id": user.id, "username": user.username, "display_name": user.display_name,
            "role": user.role, "active": user.active,
            "locked": user.failed_attempts >= get_settings().reauth_max_failures}


def authorize(db: Session, admin: User, password: str) -> None:
    # Serialize account administration, including concurrent attempts to change each other's roles.
    db.execute(text("SELECT pg_advisory_xact_lock(70012)"))
    db.refresh(admin)
    if not admin.active or admin.role != "admin":
        raise HTTPException(403, "Administrator permission is no longer active")
    reauthenticate(db, admin, password)


def new_password(password: str) -> str:
    if not 12 <= len(password) <= 256 or not password.strip():
        raise HTTPException(422, "New password must contain 12–256 characters")
    return hash_password(password)


def revoke_sessions(db: Session, user_id: int) -> None:
    db.execute(update(UserSession).where(UserSession.user_id == user_id,
                                       UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))


def ensure_work_reassigned(db: Session, user: User, role: str, active: bool) -> None:
    # Preserve historical ownership. Supervisor must reassign open work before removing eligibility.
    queries = [
        ("intake", select(IntakeItem.id).where(IntakeItem.assignee_id == user.id,
                                               IntakeItem.status.in_(PENDING_ITEM_STATES))),
        ("quarantine", select(IntakeQuarantine.id).where(IntakeQuarantine.assignee_id == user.id,
                                                         IntakeQuarantine.status.in_(OPEN_QUARANTINE))),
        ("case", select(Case.id).where(Case.assignee_id == user.id,
                                     (Case.status != "import_accepted") |
                                     Case.id.in_(select(ReportingClock.case_id).where(
                                         ReportingClock.superseded_at.is_(None),
                                         ReportingClock.completed_at.is_(None),
                                         ReportingClock.status.in_(("provisional", "verified", "unknown_start", "awaiting_criteria")))))),
    ]
    for kind, query in queries:
        if (not active or role not in ELIGIBLE[kind]) and db.execute(query.limit(1)).first():
            raise HTTPException(409, f"Supervisor must reassign open {kind} work before changing account access")
    if (not active or role != user.role) and db.execute(select(TaskTiming.id).where(
            TaskTiming.user_id == user.id, TaskTiming.status == "running").limit(1)).first():
        raise HTTPException(409, "Finish or abandon the user's running timing task before changing account access")


def create(db: Session, admin: User, username: str, display_name: str, role: str,
           password: str, reason: str) -> dict:
    if db.execute(select(User.id).where(User.username == username)).first():
        raise HTTPException(409, "Username already exists")
    user = User(username=username, display_name=display_name, role=role, password_hash=new_password(password),
                active=True, failed_attempts=0, created_at=utcnow())
    db.add(user)
    db.flush()
    result = view(user)
    audit.record(db, admin, "user_created", "user", user.id, entity_ref=user.username, reason=reason, after=result)
    return result


def edit(db: Session, admin: User, user_id: int, display_name: str, role: str, active: bool,
         reason: str, username: str | None = None) -> dict:
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "User not found")
    if user.id == admin.id and (role != "admin" or not active):
        raise HTTPException(409, "Administrators cannot demote or deactivate their own account")
    before = view(user)
    rename = username is not None and username != user.username
    if rename and db.execute(select(User.id).where(User.username == username, User.id != user.id)).first():
        raise HTTPException(409, "Username already exists")
    if role != user.role or active != user.active:
        ensure_work_reassigned(db, user, role, active)
    if rename or role != user.role or active != user.active:
        revoke_sessions(db, user.id)
    # Record the administrator before changing their own identity.
    actor = User(id=admin.id, username=admin.username, role=admin.role)
    if rename:
        user.username = username
    user.display_name = display_name
    user.role = role
    user.active = active
    after = view(user)
    if before == after:
        raise HTTPException(409, "No account changes")
    audit.record(db, actor, "user_updated", "user", user.id, entity_ref=user.username, reason=reason,
                 before=before, after=after)
    return after


def reset(db: Session, admin: User, user_id: int, password: str, reason: str) -> dict:
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(404, "User not found")
    user.password_hash = new_password(password)
    user.failed_attempts = 0
    revoke_sessions(db, user.id)
    audit.record(db, admin, "user_password_reset", "user", user.id, entity_ref=user.username,
                 reason=reason, after={"sessions_revoked": True})
    return view(user)
