"""Reviewed export -> release signature -> simulated SafetyOne import with ACK / rejection / retry.

A simulator acknowledgement is recorded as simulated and never as a regulatory submission. Rejected or
failed imports stay outstanding (and alert) until a later attempt is accepted. Outdated exports are
never released, queued or transmitted; historical attempts and ACKs are preserved.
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
from ..signatures import canonical_decision_hash, sign
from . import xml_contract

log = logging.getLogger("soh.gateway")


def _active_clock_keys(db: Session, case: Case) -> list[dict]:
    keys = []
    for clk in db.execute(select(ReportingClock).where(
            ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
            ReportingClock.completed_at.is_(None)).order_by(ReportingClock.id)).scalars():
        keys.append({"clock_type": clk.clock_type, "source_intake_item_id": clk.source_intake_item_id,
                     "status": clk.status, "rule_version": clk.rule_version,
                     "day_zero_local_date": clk.day_zero_local_date.isoformat() if clk.day_zero_local_date else None,
                     "due_date": clk.due_date.isoformat() if clk.due_date else None})
    return keys


def _release_decision(exp: Export) -> dict:
    return {"export_ref": exp.export_ref, "sha256": exp.sha256, "contract": exp.contract,
            "case_revision": exp.case_revision, "covered_clocks": exp.covered_clocks or []}


def release_signature_valid(db: Session, exp: Export) -> bool:
    if not exp.release_signature_id:
        return False
    sig = db.get(Signature, exp.release_signature_id)
    if sig is None or sig.record_revision != exp.case_revision:
        return False
    if xml_contract.sha256(exp.xml.encode("utf-8")) != exp.sha256:
        return False
    if sig.decision_payload is not None:
        return sig.content_hash == canonical_decision_hash(exp.sha256, sig.decision_payload)
    return sig.content_hash == exp.sha256


def assert_export_current(db: Session, exp: Export, *, for_transmit: bool = False) -> Case:
    """Revalidate that an export still matches the live case and is eligible for release or transmit."""
    case = db.get(Case, exp.case_id, with_for_update=True)
    if case is None:
        raise HTTPException(404, "Case not found")
    if exp.status == "superseded":
        raise HTTPException(409, "Export was superseded by a later case revision")
    if exp.case_revision != case.current_revision:
        raise HTTPException(409, "Case changed since this export was generated; generate a new export")
    blockers = cases.export_blockers(db, case)
    if blockers:
        raise HTTPException(409, "Export blocked: " + "; ".join(blockers))
    if xml_contract.sha256(exp.xml.encode("utf-8")) != exp.sha256:
        raise HTTPException(409, "Export content hash mismatch; action refused")
    if for_transmit:
        if exp.status != "released":
            raise HTTPException(409, f"Only released exports can be transmitted (status {exp.status})")
        if not release_signature_valid(db, exp):
            raise HTTPException(409, "Release signature no longer valid for this export")
    return case


def generate(db: Session, user: User, case_id: int, expected_revision: int) -> Export:
    case = cases.lock_case(db, case_id, expected_revision)
    rev = cases.current_revision(db, case)
    blockers = cases.export_blockers(db, case)
    if blockers:
        raise HTTPException(409, "Export blocked: " + "; ".join(blockers))
    assessment = cases.valid_assessment(db, case, rev)
    sig = db.get(Signature, assessment.signature_id)
    clock = db.execute(select(ReportingClock).where(ReportingClock.case_id == case.id,
                                                    ReportingClock.clock_type == "initial",
                                                    ReportingClock.superseded_at.is_(None))).scalars().first()
    covered = _active_clock_keys(db, case)
    for old in db.execute(select(Export).where(
            Export.case_id == case.id,
            Export.status.in_(("validated", "failed_validation", "pending", "released")))).scalars():
        if db.execute(select(ImportAttempt.id).where(ImportAttempt.export_id == old.id,
                                                     ImportAttempt.status == "accepted")).first():
            continue
        old.status = "superseded"
        for att in db.execute(select(ImportAttempt).where(
                ImportAttempt.export_id == old.id, ImportAttempt.status.in_(("queued", "sending")))).scalars():
            att.status = "cancelled"
            att.completed_at = utcnow()
            att.simulator_response = {"error": "export_superseded",
                                      "detail": "Replaced by a newer export before transmission"}
    now = utcnow()
    exp = Export(export_ref=temp_ref(), case_id=case.id, case_revision=rev.revision, contract=xml_contract.CONTRACT,
                 xml="", sha256="0" * 64, validation_status="pending", validation_errors=[], covered_clocks=covered,
                 status="pending", created_by=user.id, created_at=now)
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
                        "validation": exp.validation_status, "errors": errors[:5], "covered_clocks": covered})
    return exp


def release(db: Session, user: User, export_id: int, password: str) -> Export:
    exp = db.get(Export, export_id, with_for_update=True)
    if exp is None:
        raise HTTPException(404, "Export not found")
    if exp.status != "validated":
        raise HTTPException(409, f"Only validated exports can be released (status {exp.status})")
    assert_export_current(db, exp, for_transmit=False)
    decision = _release_decision(exp)
    sig = sign(db, user, password, "export_release", "export", exp.id, exp.case_revision, exp.sha256,
               decision=decision)
    exp.status = "released"
    exp.release_signature_id = sig.id
    case = db.get(Case, exp.case_id)
    audit.record(db, user, "export_released", "case", case.id, entity_ref=case.case_ref, revision=exp.case_revision,
                 signature_id=sig.id, after={"export": exp.export_ref, "sha256": exp.sha256})
    cases.refresh(db, case, user)
    return exp


def submit(db: Session, user: User, export_id: int) -> ImportAttempt:
    exp = db.get(Export, export_id, with_for_update=True)
    if exp is None:
        raise HTTPException(404, "Export not found")
    assert_export_current(db, exp, for_transmit=True)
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
        exp = db.get(Export, att.export_id, with_for_update=True)
        try:
            case = assert_export_current(db, exp, for_transmit=True)
        except HTTPException as exc:
            att.status = "cancelled"
            att.completed_at = utcnow()
            att.simulator_response = {"error": "export_not_current", "detail": exc.detail}
            audit.record(db, None, "import_cancelled", "export", exp.id, entity_ref=exp.export_ref,
                         revision=exp.case_revision,
                         after={"attempt_no": att.attempt_no, "reason": exc.detail, "simulated": True},
                         system_actor="gateway-worker")
            cases.refresh(db, db.get(Case, exp.case_id), None)
            continue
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
        if status == "accepted":
            covered = {(c.get("clock_type"), c.get("source_intake_item_id")) for c in (exp.covered_clocks or [])}
            for clk in db.execute(select(ReportingClock).where(
                    ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
                    ReportingClock.completed_at.is_(None))).scalars():
                key = (clk.clock_type, clk.source_intake_item_id)
                if covered and key not in covered:
                    continue  # independent obligation not covered by this export
                if not covered and clk.clock_type != "initial":
                    continue
                clk.completed_at = att.completed_at
                clk.completion_basis = "simulated_import_ack"
            audit.record(db, None, "clock_simulated_handoff_complete", "case", case.id, entity_ref=case.case_ref,
                         revision=case.current_revision,
                         after={"basis": "simulated_import_ack", "ack_id": att.simulator_ack_id,
                                "covered_clocks": exp.covered_clocks,
                                "note": "simulated handoff only; not a regulatory submission"},
                         system_actor="gateway-worker")
        cases.refresh(db, case, None)
    return len(attempts)


def attempt_counts(db: Session) -> dict:
    rows = db.execute(select(ImportAttempt.status, func.count()).group_by(ImportAttempt.status)).all()
    return {s: n for s, n in rows}
