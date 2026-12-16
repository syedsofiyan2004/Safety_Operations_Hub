"""Append-only, hash-chained audit trail.

Audit rows are written in the same database transaction as the business change they describe; if
either fails, both roll back. The runtime database role has INSERT/SELECT only on this table and a
trigger rejects UPDATE/DELETE for every role.
"""
import hashlib
import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .clock import utcnow
from .models import AuditEvent, User

GENESIS = "0" * 64
AUDIT_LOCK_KEY = 70011


def _default(o: Any):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    raise TypeError(f"not serialisable: {type(o)}")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=_default, ensure_ascii=False)


def _event_hash(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(payload)).encode("utf-8")).hexdigest()


def _payload(e: AuditEvent) -> dict:
    return {
        "occurred_at": e.occurred_at.isoformat(),
        "actor_id": e.actor_id,
        "actor_username": e.actor_username,
        "actor_role": e.actor_role,
        "action": e.action,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "entity_ref": e.entity_ref,
        "revision": e.revision,
        "reason": e.reason,
        "before": e.before,
        "after": e.after,
        "signature_id": e.signature_id,
    }


def record(
    db: Session,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    *,
    entity_ref: str | None = None,
    revision: int | None = None,
    reason: str | None = None,
    before: Any = None,
    after: Any = None,
    signature_id: int | None = None,
    system_actor: str = "system",
) -> AuditEvent:
    txn = db.get_transaction()
    tail = db.info.get("audit_tail")
    if txn is not None and tail is not None and tail[0] is txn:
        # The transaction-scoped advisory lock is still held, so no other writer can have extended the chain.
        prev = tail[1]
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})
        prev = db.execute(select(AuditEvent.hash).order_by(AuditEvent.id.desc()).limit(1)).scalar()
    event = AuditEvent(
        occurred_at=utcnow(),
        actor_id=actor.id if actor else None,
        actor_username=actor.username if actor else system_actor,
        actor_role=actor.role if actor else "system",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_ref=entity_ref,
        revision=revision,
        reason=reason,
        before=json.loads(canonical(before)) if before is not None else None,
        after=json.loads(canonical(after)) if after is not None else None,
        signature_id=signature_id,
        prev_hash=prev or GENESIS,
        hash="",
    )
    event.hash = _event_hash(event.prev_hash, _payload(event))
    db.add(event)
    db.flush()
    db.info["audit_tail"] = (db.get_transaction(), event.hash)
    return event


def verify_chain(db: Session) -> dict:
    prev = GENESIS
    count = 0
    for e in db.execute(select(AuditEvent).order_by(AuditEvent.id)).scalars():
        if e.prev_hash != prev or _event_hash(prev, _payload(e)) != e.hash:
            return {"valid": False, "events_checked": count, "first_invalid_id": e.id}
        prev = e.hash
        count += 1
    return {"valid": True, "events_checked": count, "first_invalid_id": None}
