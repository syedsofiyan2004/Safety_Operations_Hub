"""Reviewed export -> release signature -> simulated SafetyOne import with ACK / rejection / retry.

A simulator acknowledgement is recorded as simulated and never as a regulatory submission. Rejected or
failed imports stay outstanding (and alert) until a later attempt is accepted. Outdated exports are
never released, queued or transmitted; historical attempts and ACKs are preserved.
"""
import logging
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import audit, cases
from ..audit import canonical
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
    """The release signature must be this export's, with the exact decision that was signed."""
    if not exp.release_signature_id:
        return False
    sig = db.get(Signature, exp.release_signature_id)
    if sig is None or sig.meaning != "export_release" or sig.record_type != "export" or sig.record_id != exp.id:
        return False
    if sig.record_revision != exp.case_revision or sig.decision_payload is None:
        return False
    if xml_contract.sha256(exp.xml.encode("utf-8")) != exp.sha256:
        return False
    if canonical(sig.decision_payload) != canonical(_release_decision(exp)):
        return False
    return sig.content_hash == canonical_decision_hash(exp.sha256, sig.decision_payload)


def _clock_identity(c: dict) -> tuple:
    return (c.get("clock_type"), c.get("source_intake_item_id"), c.get("day_zero_local_date"), c.get("due_date"))


def _content_problems(db: Session, exp: Export, case: Case) -> list[str]:
    """Cross-check the stored XML and covered clocks against the live case before any release or send."""
    problems = []
    rev = cases.current_revision(db, case)
    try:
        doc = xml_contract.safe_parse(exp.xml.encode("utf-8"))
    except Exception:  # noqa: BLE001 - any parse failure is a refusal
        return ["export XML cannot be parsed"]
    ns = {"s": xml_contract.NS}
    expect = {"s:header/s:messageId": exp.export_ref, "s:case/s:caseRef": case.case_ref,
              "s:case/s:revision": str(exp.case_revision), "s:case/s:revisionHash": rev.content_hash}
    assessment = cases.valid_assessment(db, case, rev)
    if assessment is not None:
        expect["s:case/s:medicalAssessment/s:signatureId"] = str(assessment.signature_id)
    for path, value in expect.items():
        if doc.findtext(path, namespaces=ns) != value:
            problems.append(f"export XML {path.split('/')[-1][2:]} does not match the current case")
    covered = sorted(_clock_identity(c) for c in exp.covered_clocks or [])
    live = sorted(_clock_identity(c) for c in _active_clock_keys(db, case))
    if covered != live:
        problems.append("reporting clocks changed since this export was generated")
    return problems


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
    problems = _content_problems(db, exp, case)
    if problems:
        raise HTTPException(409, "Export integrity check failed: " + "; ".join(problems))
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
                ImportAttempt.export_id == old.id, ImportAttempt.status == "queued")).scalars():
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
    if any(a.status == "sending" for a in attempts):
        raise HTTPException(409, "An attempt is in flight; wait for the simulator outcome")
    waiting = next((a for a in attempts if a.status == "queued"), None)
    if waiting is not None:
        if not waiting.not_before or waiting.not_before <= utcnow():
            raise HTTPException(409, "An attempt is already queued")
        # A user may bring a scheduled automatic retry forward; it is the same attempt, not a new one.
        before = waiting.not_before
        waiting.not_before = utcnow()
        audit.record(db, user, "import_retry_expedited", "export", exp.id, entity_ref=exp.export_ref,
                     revision=exp.case_revision,
                     before={"not_before": before}, after={"attempt_no": waiting.attempt_no, "not_before": waiting.not_before})
        return waiting
    att = ImportAttempt(export_id=exp.id, attempt_no=len(attempts) + 1, status="queued", requested_by=user.id,
                        requested_at=utcnow(), simulated=True, auto_retry=False)
    db.add(att)
    db.flush()
    audit.record(db, user, "import_attempt_queued", "export", exp.id, entity_ref=exp.export_ref,
                 revision=exp.case_revision, after={"attempt_no": att.attempt_no, "retry": att.attempt_no > 1})
    return att


def _send(xml: str, idempotency_key: str, payload_sha256: str, transport=None) -> tuple[str, dict]:
    try:
        with httpx.Client(base_url=get_settings().simulator_url, timeout=10, transport=transport) as client:
            r = client.post("/imports", content=xml.encode("utf-8"),
                            headers={"content-type": "application/xml", "idempotency-key": idempotency_key,
                                     "x-payload-sha256": payload_sha256})
    except httpx.HTTPError as exc:
        return "error", {"error": f"simulator unreachable ({type(exc).__name__})"}
    try:
        body = r.json()
    except ValueError:
        body = {"error": f"non-JSON response (HTTP {r.status_code})"}
    if not isinstance(body, dict):
        body = {"error": f"unexpected response shape (HTTP {r.status_code})"}
    if r.status_code == 200 and body.get("status") in ("accepted", "duplicate_of_accepted"):
        if body.get("payload_sha256") != payload_sha256:
            # An ACK that does not echo the exact payload we sent cannot prove what was imported.
            return "error", {**body, "error": "ack_payload_hash_mismatch",
                             "detail": "simulator ACK did not confirm the transmitted payload hash"}
        return "accepted", body
    if r.status_code in (200, 422) and body.get("status") == "rejected":
        return "rejected", body
    return "error", {**body, "http_status": r.status_code}


def _cancel(db: Session, att: ImportAttempt, exp: Export, reason: str, error: str = "export_not_current") -> None:
    att.status = "cancelled" if error == "export_not_current" else "error"
    att.completed_at = utcnow()
    att.simulator_response = {"error": error, "detail": reason}
    audit.record(db, None, "import_cancelled" if att.status == "cancelled" else "import_error", "export", exp.id,
                 entity_ref=exp.export_ref, revision=exp.case_revision,
                 after={"attempt_no": att.attempt_no, "reason": reason, "simulated": True},
                 system_actor="gateway-worker")
    cases.refresh(db, db.get(Case, exp.case_id), None)


def _claim(db: Session, limit: int) -> tuple[list[tuple[int, str, str, str]], int]:
    """Phase 1: revalidate and mark due attempts as 'sending'. No network I/O while rows are locked."""
    now = utcnow()
    stale = now - timedelta(seconds=get_settings().gateway_sending_stale_seconds)
    attempts = db.execute(select(ImportAttempt).where(or_(
        and_(ImportAttempt.status == "queued",
             or_(ImportAttempt.not_before.is_(None), ImportAttempt.not_before <= now)),
        and_(ImportAttempt.status == "sending", ImportAttempt.sent_at < stale),
    )).order_by(ImportAttempt.id).limit(limit).with_for_update(skip_locked=True)).scalars().all()
    claimed, closed = [], 0
    for att in attempts:
        exp = db.get(Export, att.export_id, with_for_update=True)
        try:
            assert_export_current(db, exp, for_transmit=True)
        except HTTPException as exc:
            closed += 1
            if att.status == "sending":
                # It may or may not have reached the simulator; never resend content that is no longer current.
                _cancel(db, att, exp, f"outcome unknown after interrupted send; export no longer current "
                                      f"({exc.detail}); check the simulator log", error="outcome_unknown")
            else:
                _cancel(db, att, exp, exc.detail)
            continue
        if att.status == "sending":
            audit.record(db, None, "import_resend_after_interruption", "export", exp.id, entity_ref=exp.export_ref,
                         revision=exp.case_revision,
                         after={"attempt_no": att.attempt_no, "first_sent_at": att.sent_at,
                                "note": "same idempotency key; the simulator replays any prior outcome"},
                         system_actor="gateway-worker")
        att.status = "sending"
        att.sent_at = now
        att.payload_sha256 = exp.sha256
        claimed.append((att.id, exp.xml, f"{exp.export_ref}:{att.attempt_no}", exp.sha256))
    return claimed, closed


def _complete_covered_clocks(db: Session, exp: Export, case: Case, att: ImportAttempt) -> None:
    covered = {(c.get("clock_type"), c.get("source_intake_item_id")) for c in (exp.covered_clocks or [])}
    for clk in db.execute(select(ReportingClock).where(
            ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
            ReportingClock.completed_at.is_(None))).scalars():
        if (clk.clock_type, clk.source_intake_item_id) not in covered:
            continue  # independent obligation not covered by this export
        clk.completed_at = att.completed_at
        clk.completion_basis = "simulated_import_ack"
    audit.record(db, None, "clock_simulated_handoff_complete", "case", case.id, entity_ref=case.case_ref,
                 revision=case.current_revision,
                 after={"basis": "simulated_import_ack", "ack_id": att.simulator_ack_id,
                        "covered_clocks": exp.covered_clocks,
                        "note": "simulated handoff only; not a regulatory submission"},
                 system_actor="gateway-worker")


def _schedule_retry(db: Session, exp: Export, failed: ImportAttempt) -> None:
    settings = get_settings()
    attempts = db.execute(select(ImportAttempt).where(ImportAttempt.export_id == exp.id)).scalars().all()
    automatic = sum(1 for a in attempts if a.auto_retry)
    if automatic >= settings.gateway_max_auto_retries:
        audit.record(db, None, "import_auto_retry_exhausted", "export", exp.id, entity_ref=exp.export_ref,
                     revision=exp.case_revision,
                     after={"automatic_retries": automatic, "note": "manual retry required"},
                     system_actor="gateway-worker")
        return
    backoff = settings.gateway_retry_backoff_minutes
    delay = timedelta(minutes=backoff[min(automatic, len(backoff) - 1)])
    now = utcnow()
    nxt = ImportAttempt(export_id=exp.id, attempt_no=max(a.attempt_no for a in attempts) + 1, status="queued",
                        requested_by=failed.requested_by, requested_at=now, simulated=True, auto_retry=True,
                        not_before=now + delay)
    db.add(nxt)
    db.flush()
    audit.record(db, None, "import_auto_retry_scheduled", "export", exp.id, entity_ref=exp.export_ref,
                 revision=exp.case_revision,
                 after={"attempt_no": nxt.attempt_no, "not_before": nxt.not_before, "after_error": failed.attempt_no},
                 system_actor="gateway-worker")


def _record(db: Session, att_id: int, status: str, body: dict) -> None:
    """Phase 3: record the simulator outcome; complete clocks only if the export is still current."""
    att = db.get(ImportAttempt, att_id, with_for_update=True)
    if att is None or att.status != "sending":
        return
    exp = db.get(Export, att.export_id, with_for_update=True)
    case = db.get(Case, exp.case_id, with_for_update=True)
    att.status = status
    att.completed_at = utcnow()
    att.simulator_response = body
    att.simulator_ack_id = body.get("ack_id")
    log.info("import attempt export=%s attempt=%s status=%s", exp.export_ref, att.attempt_no, status)
    audit.record(db, None, f"import_{status}", "export", exp.id, entity_ref=exp.export_ref,
                 revision=exp.case_revision,
                 after={"attempt_no": att.attempt_no, "ack_id": att.simulator_ack_id, "simulated": True,
                        "payload_sha256": att.payload_sha256, "replayed": bool(body.get("replayed")),
                        "errors": body.get("errors"), "error": body.get("error")},
                 system_actor="gateway-worker")
    still_current = exp.status == "released" and exp.case_revision == case.current_revision
    if status == "accepted":
        if still_current:
            _complete_covered_clocks(db, exp, case, att)
        else:
            audit.record(db, None, "import_accepted_after_supersede", "case", case.id, entity_ref=case.case_ref,
                         revision=case.current_revision,
                         after={"export": exp.export_ref, "ack_id": att.simulator_ack_id,
                                "note": "case changed during transmission; obligations stay open for the new export"},
                         system_actor="gateway-worker")
    elif status == "error" and still_current:
        _schedule_retry(db, exp, att)
    cases.refresh(db, case, None)


def process_queued(db: Session, limit: int = 10, transport=None) -> int:
    """Claim, send and record in one session (CLI and tests). The worker uses run_transmissions."""
    claimed, closed = _claim(db, limit)
    db.flush()
    for att_id, xml, key, sha in claimed:
        status, body = _send(xml, key, sha, transport)
        _record(db, att_id, status, body)
    return len(claimed) + closed


def run_transmissions(maker, limit: int = 10, transport=None) -> int:
    """Worker path: commit 'sending' before the HTTP call, then record the outcome in a new transaction.

    If the worker dies mid-send, the attempt stays 'sending' and is resent after a stale interval with
    the same idempotency key, so the simulator returns the original outcome instead of importing twice.
    """
    with maker() as db:
        claimed, closed = _claim(db, limit)
        db.commit()
    for att_id, xml, key, sha in claimed:
        status, body = _send(xml, key, sha, transport)
        try:
            with maker() as db:
                _record(db, att_id, status, body)
                db.commit()
        except Exception:  # noqa: BLE001 - leave 'sending'; stale recovery resends idempotently
            log.exception("failed to record import outcome for attempt %s", att_id)
    return len(claimed) + closed


def attempt_counts(db: Session) -> dict:
    rows = db.execute(select(ImportAttempt.status, func.count()).group_by(ImportAttempt.status)).all()
    return {s: n for s, n in rows}
