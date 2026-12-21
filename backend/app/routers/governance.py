from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, config_control, evidence, user_admin
from ..config import get_settings
from ..db import get_db
from ..extraction.service import mode_description
from ..gateway import xml_contract
from ..models import AuditEvent, ConfigRevision, Signature, User
from ..security import require
from ..serial import row
from ..signatures import to_dict

router = APIRouter(prefix="/api", tags=["governance"])


@router.get("/system")
def system(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    active = {k: {"id": r.id, "version": r.version, "status": r.status} for k in config_control.SCHEMAS
              for r in [config_control.active(db, k)]}
    return {
        "product": "Safety Operations Hub (local pilot)",
        "data_mode": "SYNTHETIC DATA ONLY",
        "pilot_timezone": get_settings().pilot_timezone,
        "extraction": mode_description(config_control.active(db, "extraction").content),
        "gateway": {"contract": xml_contract.CONTRACT, "target": "Local SafetyOne import SIMULATOR",
                    "e2b_r3_validation": xml_contract.E2B_STATUS},
        "active_configuration": active,
        "validation_status": "Prototype - not a validated GxP system; no Part 11 certification claimed.",
    }


@router.get("/audit")
def audit_events(actor: str | None = None, action: str | None = None, entity_type: str | None = None,
                 entity_ref: str | None = None, entity_id: int | None = None, since: datetime | None = None,
                 until: datetime | None = None, limit: int = 200, _: User = Depends(require("audit.read")),
                 db: Session = Depends(get_db)):
    q = select(AuditEvent).order_by(AuditEvent.id.desc())
    if actor:
        q = q.where(AuditEvent.actor_username == actor)
    if action:
        q = q.where(AuditEvent.action == action)
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    if entity_ref:
        q = q.where(AuditEvent.entity_ref.ilike(f"%{entity_ref}%"))
    if entity_id is not None:
        q = q.where(AuditEvent.entity_id == entity_id)
    if since:
        q = q.where(AuditEvent.occurred_at >= since)
    if until:
        q = q.where(AuditEvent.occurred_at <= until)
    return [row(e) for e in db.execute(q.limit(min(limit, 1000))).scalars()]


@router.get("/audit/verify")
def audit_verify(_: User = Depends(require("audit.read")), db: Session = Depends(get_db)):
    return audit.verify_chain(db) | {"note": "Local hash chain integrity check; not a regulatory certification."}


@router.get("/signatures")
def signatures(_: User = Depends(require("audit.read")), db: Session = Depends(get_db)):
    return [to_dict(s) for s in db.execute(select(Signature).order_by(Signature.id.desc()).limit(500)).scalars()]


@router.get("/config")
def config(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    revs = db.execute(select(ConfigRevision).order_by(ConfigRevision.config_key, ConfigRevision.version.desc())).scalars()
    users = {u.id: u.display_name for u in db.execute(select(User)).scalars()}
    out: dict[str, list] = {k: [] for k in config_control.SCHEMAS}
    for r in revs:
        out[r.config_key].append(row(r) | {"proposed_by_name": users.get(r.proposed_by, "installer"),
                                           "approved_by_name": users.get(r.approved_by)})
    return out


class ProposeIn(BaseModel):
    content: dict
    rationale: str = Field(max_length=4000)


@router.post("/config/{key}/propose")
def propose(key: str, body: ProposeIn, user: User = Depends(require("config.propose")), db: Session = Depends(get_db)):
    r = config_control.propose(db, user, key, body.content, body.rationale)
    db.commit()
    return row(r)


@router.post("/config/revisions/{rev_id}/test")
def test(rev_id: int, user: User = Depends(require("config.test")), db: Session = Depends(get_db)):
    r = config_control.run_tests(db, user, rev_id)
    db.commit()
    return row(r)


class ApproveIn(BaseModel):
    password: str
    reason: str = Field(min_length=10, max_length=2000)


@router.post("/config/revisions/{rev_id}/approve")
def approve(rev_id: int, body: ApproveIn, user: User = Depends(require("config.approve")),
            db: Session = Depends(get_db)):
    r = config_control.approve(db, user, rev_id, body.password, body.reason)
    db.commit()
    return row(r)


class ReasonIn(BaseModel):
    reason: str = Field(max_length=2000)


@router.post("/config/revisions/{rev_id}/reject")
def reject(rev_id: int, body: ReasonIn, user: User = Depends(require("config.approve")), db: Session = Depends(get_db)):
    r = config_control.reject(db, user, rev_id, body.reason)
    db.commit()
    return row(r)


@router.post("/config/revisions/{rev_id}/activate")
def activate(rev_id: int, user: User = Depends(require("config.activate")), db: Session = Depends(get_db)):
    r = config_control.activate(db, user, rev_id)
    db.commit()
    return row(r)


class RollbackIn(BaseModel):
    rationale: str = Field(max_length=2000)


@router.post("/config/revisions/{rev_id}/rollback")
def rollback(rev_id: int, body: RollbackIn, user: User = Depends(require("config.propose")),
             db: Session = Depends(get_db)):
    r = config_control.propose_rollback(db, user, rev_id, body.rationale)
    db.commit()
    return row(r)


class AccountAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admin_password: SecretStr
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("reason")
    @classmethod
    def actual_reason(cls, value):
        if len(value.strip()) < 10:
            raise ValueError("Enter a meaningful reason (at least 10 characters)")
        return value.strip()


class AccountDetails(AccountAction):
    display_name: str = Field(min_length=1, max_length=128)
    role: Literal["processor", "medical_reviewer", "supervisor", "admin", "auditor"]

    @field_validator("display_name")
    @classmethod
    def actual_name(cls, value):
        if not value.strip():
            raise ValueError("Display name is required")
        return value.strip()


class CreateUserIn(AccountDetails):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*@pharmacovigilance\.com$")
    password: SecretStr


class EditUserIn(AccountDetails):
    username: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*@pharmacovigilance\.com$")
    active: bool


class ResetUserPasswordIn(AccountAction):
    password: SecretStr


@router.get("/users")
def users(_: User = Depends(require("user.admin")), db: Session = Depends(get_db)):
    return [user_admin.view(u) for u in db.execute(select(User).order_by(User.id)).scalars()]


@router.post("/users")
def create_user(body: CreateUserIn, admin: User = Depends(require("user.admin")), db: Session = Depends(get_db)):
    user_admin.authorize(db, admin, body.admin_password.get_secret_value())
    result = user_admin.create(db, admin, body.username, body.display_name, body.role,
                               body.password.get_secret_value(), body.reason)
    db.commit()
    return result


@router.put("/users/{user_id}")
def edit_user(user_id: int, body: EditUserIn, admin: User = Depends(require("user.admin")),
              db: Session = Depends(get_db)):
    user_admin.authorize(db, admin, body.admin_password.get_secret_value())
    result = user_admin.edit(db, admin, user_id, body.display_name, body.role, body.active, body.reason, body.username)
    db.commit()
    return result


@router.post("/users/{user_id}/reset-password")
def reset_user_password(user_id: int, body: ResetUserPasswordIn, admin: User = Depends(require("user.admin")),
                        db: Session = Depends(get_db)):
    user_admin.authorize(db, admin, body.admin_password.get_secret_value())
    result = user_admin.reset(db, admin, user_id, body.password.get_secret_value(), body.reason)
    db.commit()
    return result


@router.post("/users/{user_id}/unlock")
def unlock(user_id: int, body: ReasonIn, admin: User = Depends(require("user.admin")), db: Session = Depends(get_db)):
    u = db.get(User, user_id, with_for_update=True)
    if u is None:
        raise HTTPException(404, "User not found")
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    before = u.failed_attempts
    u.failed_attempts = 0
    audit.record(db, admin, "user_unlocked", "user", u.id, entity_ref=u.username, reason=body.reason,
                 before={"failed_attempts": before}, after={"failed_attempts": 0})
    db.commit()
    return {"ok": True}


@router.post("/inspection-pack")
def inspection_pack(user: User = Depends(require("audit.read")), db: Session = Depends(get_db)):
    data, digest, name = evidence.inspection_pack(db, user)
    db.commit()
    return Response(data, media_type="application/zip",
                    headers={"content-disposition": f'attachment; filename="{name}"', "x-content-sha256": digest})
