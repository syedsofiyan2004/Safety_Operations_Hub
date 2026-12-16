"""Reviewed export -> release signature -> simulated SafetyOne import with ACK / rejection / retry.

A simulator acknowledgement is recorded as simulated and never as a regulatory submission. Rejected or
failed imports stay outstanding (and alert) until a later attempt is accepted.
"""
import logging

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, cases
from ..clock import utcnow
from ..config import get_settings
from ..intake.service import temp_ref
from ..models import Case, Export, ImportAttempt, ReportingClock, Signature, User
from ..signatures import sign
from . import xml_contract

log = logging.getLogger("soh.gateway")


def generate(db: Session, user: User, case_id: int, expected_revision: int) -> Export:
    case = cases.lock_case(db, case_id, expected_revision)
    rev = cases.current_revision(db, case)
    if case.status != "assessed":
        raise HTTPException(409, f"Export requires a verified and medically assessed current revision (status {case.status})")
    assessment = cases.valid_assessment(db, case, rev)
    sig = db.get(Signature, assessment.signature_id)
    clock = db.execute(select(ReportingClock).where(ReportingClock.case_id == case.id,
                                                    ReportingClock.clock_type == "initial",
                                                    ReportingClock.superseded_at.is_(None))).scalars().first()
    for old in db.execute(select(Export).where(Export.case_id == case.id, Export.status.in_(("validated", "failed_validation")))).scalars():
        old.status = "superseded"
    now = utcnow()
    exp = Export(export_ref=temp_ref(), case_id=case.id, case_revision=rev.revision, contract=xml_contract.CONTRACT,
                 xml="", sha256="0" * 64, validation_status="pending", validation_errors=[], status="pending",
                 created_by=user.id, created_at=now)
    db.add(exp)
    db.flush()
    exp.export_ref = f"EXP-{exp.id:06d}"
    xml = xml_contract.build(exp.export_ref, now, case, rev, clock, assessment, sig.signer_name, sig,
                             rev.data["sources"])
    errors = xml_contract.validate(xml)
    exp.xml = xml.decode("utf-8")
    exp.sha256 = xml_contract.sha256(xml)
    exp.validation_status = "valid_demo_contract" if not errors else "invalid"
    exp.validation_errors = errors
    exp.status = "validated" if not errors else "failed_validation"
    audit.record(db, user, "export_generated", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 after={"export": exp.export_ref, "sha256": exp.sha256, "contract": exp.contract,
                        "validation": exp.validation_status, "errors": errors[:5]})
    return exp


def release(db: Session, user: User, export_id: int, password: str) -> Export:
    exp = db.get(Export, export_id, with_for_update=True)
    if exp is None:
        raise HTTPException(404, "Export not found")
    case = db.get(Case, exp.case_id, with_for_update=True)
    if exp.status != "validated":
        raise HTTPException(409, f"Only validated exports can be released (status {exp.status})")
    if exp.case_revision != case.current_revision or case.status != "assessed":
        raise HTTPException(409, "Case changed since this export was generated; generate a new export")
    if xml_contract.sha256(exp.xml.encode("utf-8")) != exp.sha256:
        raise HTTPException(409, "Export content hash mismatch; release refused")
    sig = sign(db, user, password, "export_release", "export", exp.id, exp.case_revision, exp.sha256)
    exp.status = "released"
    exp.release_signature_id = sig.id
    audit.record(db, user, "export_released", "case", case.id, entity_ref=case.case_ref, revision=exp.case_revision,
                 signature_id=sig.id, after={"export": exp.export_ref, "sha256": exp.sha256})
    cases.refresh(db, case, user)
    return exp


def submit(db: Session, user: User, export_id: int) -> ImportAttempt:
    exp = db.get(Export, export_id, with_for_update=True)
    if exp is None:
        raise HTTPException(404, "Export not found")
    if exp.status != "released":
        raise HTTPException(409, "Only released exports can be submitted to the simulator")
    attempts = db.execute(select(ImportAttempt).where(ImportAttempt.export_id == exp.id)
                          .order_by(ImportAttempt.attempt_no)).scalars().all()
    if any(a.status == "accepted" for a in attempts):
        raise HTTPException(409, "This export was already accepted by the simulator")
    if any(a.status in ("queued", "sending") for a in attempts):
        raise HTTPException(409, "An attempt is already in progress")
    att = ImportAttempt(export_id=exp.id, attempt_no=len(attempts) + 1, status="queued", requested_by=user.id,
                        requested_at=utcnow(), simulated=True)
    db.add(att)
    db.flush()
    audit.record(db, user, "import_attempt_queued", "export", exp.id, entity_ref=exp.export_ref,
                 revision=exp.case_revision, after={"attempt_no": att.attempt_no, "retry": att.attempt_no > 1})
    return att


def _send(xml: str, idempotency_key: str, transport=None) -> tuple[str, dict]:
    try:
        with httpx.Client(base_url=get_settings().simulator_url, timeout=10, transport=transport) as client:
            r = client.post("/imports", content=xml.encode("utf-8"),
                            headers={"content-type": "application/xml", "idempotency-key": idempotency_key})
    except httpx.HTTPError as exc:
        return "error", {"error": f"simulator unreachable ({type(exc).__name__})"}
    try:
        body = r.json()
    except ValueError:
        body = {"error": f"non-JSON response (HTTP {r.status_code})"}
    if r.status_code == 200 and body.get("status") in ("accepted", "duplicate_of_accepted"):
        return "accepted", body
    if r.status_code in (200, 422) and body.get("status") == "rejected":
        return "rejected", body
    return "error", {**body, "http_status": r.status_code}


def process_queued(db: Session, limit: int = 10, transport=None) -> int:
    attempts = db.execute(select(ImportAttempt).where(ImportAttempt.status == "queued").order_by(ImportAttempt.id)
                          .limit(limit).with_for_update(skip_locked=True)).scalars().all()
    for att in attempts:
        exp = db.get(Export, att.export_id)
        status, body = _send(exp.xml, f"{exp.export_ref}:{att.attempt_no}", transport)
        att.status = status
        att.completed_at = utcnow()
        att.simulator_response = body
        att.simulator_ack_id = body.get("ack_id")
        log.info("import attempt export=%s attempt=%s status=%s", exp.export_ref, att.attempt_no, status)
        audit.record(db, None, f"import_{status}", "export", exp.id, entity_ref=exp.export_ref,
                     revision=exp.case_revision,
                     after={"attempt_no": att.attempt_no, "ack_id": att.simulator_ack_id, "simulated": True,
                            "errors": body.get("errors"), "error": body.get("error")},
                     system_actor="gateway-worker")
        case = db.get(Case, exp.case_id, with_for_update=True)
        if status == "accepted" and exp.case_revision == case.current_revision:
            for clk in db.execute(select(ReportingClock).where(
                    ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
                    ReportingClock.completed_at.is_(None))).scalars():
                clk.completed_at = att.completed_at
                clk.completion_basis = "simulated_import_ack"
            audit.record(db, None, "clock_simulated_handoff_complete", "case", case.id, entity_ref=case.case_ref,
                         revision=case.current_revision,
                         after={"basis": "simulated_import_ack", "ack_id": att.simulator_ack_id,
                                "note": "simulated handoff only; not a regulatory submission"},
                         system_actor="gateway-worker")
        cases.refresh(db, case, None)
    return len(attempts)


def attempt_counts(db: Session) -> dict:
    rows = db.execute(select(ImportAttempt.status, func.count()).group_by(ImportAttempt.status)).all()
    return {s: n for s, n in rows}
