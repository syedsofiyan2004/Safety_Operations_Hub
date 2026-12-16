"""Work assignment: named owners for intake items, cases and quarantined rows.

Assignment is operational metadata: it never changes a case revision, signature or clock. Anyone eligible
may claim unowned work or release their own; reassigning someone else's work is a supervisor action that
needs a reason. Every change is audited.
"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .clock import utcnow
from .intake.service import OPEN_QUARANTINE
from .models import Case, IntakeItem, IntakeQuarantine, User

PENDING_ITEM_STATES = ("awaiting_screening", "in_review", "info_requested")
ELIGIBLE = {
    "intake": {"processor", "supervisor"},
    "quarantine": {"processor", "supervisor"},
    "case": {"processor", "medical_reviewer", "supervisor"},
}
MODELS = {"intake": IntakeItem, "quarantine": IntakeQuarantine, "case": Case}


def _ref(kind: str, obj) -> str:
    return {"intake": lambda o: o.item_ref, "case": lambda o: o.case_ref, "quarantine": lambda o: f"Q-{o.id}"}[kind](obj)


def assign(db: Session, actor: User, kind: str, entity_id: int, assignee_id: int | None, reason: str | None) -> dict:
    if kind not in MODELS:
        raise HTTPException(422, "kind must be intake, case or quarantine")
    obj = db.get(MODELS[kind], entity_id, with_for_update=True)
    if obj is None:
        raise HTTPException(404, f"{kind} not found")
    if kind == "intake" and obj.status not in PENDING_ITEM_STATES:
        raise HTTPException(409, f"Item is {obj.status}; only open triage work can be assigned")
    if kind == "quarantine" and obj.status not in OPEN_QUARANTINE:
        raise HTTPException(409, f"Quarantine row is {obj.status}; nothing to assign")

    current = obj.assignee_id
    target = db.get(User, assignee_id) if assignee_id is not None else None
    if assignee_id is not None:
        if target is None or not target.active:
            raise HTTPException(422, "Assignee is not an active user")
        if target.role not in ELIGIBLE[kind]:
            raise HTTPException(422, f"A {target.role} cannot own {kind} work")
    if current == assignee_id:
        raise HTTPException(409, "No change to assignment")

    supervisor = actor.role == "supervisor"
    self_claim = assignee_id == actor.id and current is None and actor.role in ELIGIBLE[kind]
    self_release = assignee_id is None and current == actor.id
    if not (supervisor or self_claim or self_release):
        raise HTTPException(403, "Only a supervisor can assign work to others or take over owned work")
    if current is not None and current != actor.id and (not reason or len(reason.strip()) < 5):
        raise HTTPException(422, "A reason is required when reassigning someone else's work")

    names = {u.id: u.display_name for u in db.execute(select(User).where(
        User.id.in_([i for i in (current, assignee_id) if i is not None]))).scalars()}
    obj.assignee_id = assignee_id
    obj.assigned_at = utcnow() if assignee_id is not None else None
    ref = _ref(kind, obj)
    audit.record(db, actor, "work_assigned", kind if kind != "intake" else "intake_item", obj.id, entity_ref=ref,
                 reason=reason, before={"assignee": names.get(current)}, after={"assignee": names.get(assignee_id)})
    return {"kind": kind, "id": obj.id, "ref": ref, "assignee_id": assignee_id,
            "assignee": names.get(assignee_id), "assigned_at": obj.assigned_at}
