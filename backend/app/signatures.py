"""Electronic signatures bound to an exact record revision, content hash and decision payload."""
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .clock import utcnow
from .models import Signature, User
from .security import reauthenticate

MEANINGS = {
    "case_verification": "I verified the case data against the source evidence for this revision",
    "medical_assessment": "I made and approve this medical assessment for this revision",
    "followup_significance": "I determined whether this follow-up changes seriousness",
    "intake_exclusion": "I excluded this intake item from case processing for the stated reason",
    "export_release": "I release this reviewed export revision for simulated import",
    "config_approval": "I independently reviewed and approve this configuration version",
    "quarantine_disposition": "I authorise disposition or recovery of this quarantined source row",
    "quarantine_recovery": "I confirm this corrected or matched record faithfully represents the quarantined source row",
}


def canonical_decision_hash(base_hash: str, decision: dict) -> str:
    """Bind the signature to both the record content hash and the exact decision fields signed."""
    payload = {"base": base_hash, "decision": decision}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def sign(
    db: Session,
    user: User,
    password: str | None,
    meaning: str,
    record_type: str,
    record_id: int,
    record_revision: int,
    content_hash: str,
    decision: dict | None = None,
) -> Signature:
    if meaning not in MEANINGS:
        raise HTTPException(400, "Unknown signature meaning")
    reauthenticate(db, user, password)
    decision_payload = decision
    bound_hash = content_hash
    if decision is not None:
        bound_hash = canonical_decision_hash(content_hash, decision)
    sig = Signature(
        user_id=user.id,
        signer_username=user.username,
        signer_name=user.display_name,
        meaning=meaning,
        record_type=record_type,
        record_id=record_id,
        record_revision=record_revision,
        content_hash=bound_hash,
        decision_payload=decision_payload,
        method="password_reauthentication",
        signed_at=utcnow(),
    )
    db.add(sig)
    db.flush()
    return sig


def signatures_for(db: Session, record_type: str, record_id: int) -> list[Signature]:
    return list(
        db.execute(
            select(Signature)
            .where(Signature.record_type == record_type, Signature.record_id == record_id)
            .order_by(Signature.id)
        ).scalars()
    )


def to_dict(sig: Signature, current_revision: int | None = None, current_hash: str | None = None) -> dict:
    valid = None
    if current_revision is not None:
        if sig.decision_payload is not None and current_hash is not None:
            expected = canonical_decision_hash(current_hash, sig.decision_payload)
            valid = sig.record_revision == current_revision and sig.content_hash == expected
        else:
            valid = sig.record_revision == current_revision and (
                current_hash is None or sig.content_hash == current_hash
            )
    return {
        "id": sig.id,
        "signer_name": sig.signer_name,
        "signer_username": sig.signer_username,
        "meaning": sig.meaning,
        "meaning_text": MEANINGS.get(sig.meaning, sig.meaning),
        "record_type": sig.record_type,
        "record_id": sig.record_id,
        "record_revision": sig.record_revision,
        "content_hash": sig.content_hash,
        "decision_payload": sig.decision_payload,
        "signed_at": sig.signed_at,
        "method": sig.method,
        "applies_to_current_revision": valid,
    }
