"""Case lifecycle: immutable revisions, source links, verification, medical assessment and clocks.

Every material change creates a new revision with a new content hash. Signatures are bound to the
exact revision and hash, so any later change leaves earlier signatures historical and requires new
verification / assessment. Seriousness, causality and expectedness can only be set by a medical
reviewer through a re-authenticated signature.
"""
import copy
import hashlib
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, clocks, config_control, timings
from .audit import canonical
from .clock import utcnow
from .intake.service import lock_item, temp_ref
from .models import (
    Case,
    CaseRevision,
    CaseSource,
    Export,
    FollowupDecision,
    ImportAttempt,
    IntakeItem,
    MedicalAssessment,
    ReportingClock,
    Signature,
    User,
)
from .signatures import canonical_decision_hash, sign

CRITERIA = clocks.CRITERIA
REVIEWABLE_ITEM_STATES = ("in_review", "info_requested")
SERIOUSNESS_CRITERIA = ("death", "life_threatening", "hospitalisation", "disability", "congenital_anomaly",
                        "other_medically_important")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CriterionInput(Strict):
    status: Literal["present", "absent", "uncertain"]
    evidence: str = Field(default="", max_length=400)


class CriteriaInput(Strict):
    patient: CriterionInput
    reporter: CriterionInput
    suspect_product: CriterionInput
    adverse_event: CriterionInput


class CaseFields(Strict):
    patient_token: str | None = Field(default=None, max_length=64)
    reporter_token: str | None = Field(default=None, max_length=64)
    suspect_product: str | None = Field(default=None, max_length=128)
    event_terms: list[str] = Field(default_factory=list, max_length=10)
    event_date_text: str | None = Field(default=None, max_length=64)
    processor_note: str | None = Field(default=None, max_length=1000)


class AssessmentInput(Strict):
    expected_revision: int
    seriousness: Literal["serious", "non_serious"]
    seriousness_criteria: list[Literal[SERIOUSNESS_CRITERIA]] = Field(default_factory=list)
    expectedness: Literal["expected", "unexpected"]
    causality: Literal["related", "not_related", "unassessable"]
    rationale: str = Field(min_length=10, max_length=4000)
    password: str


def rev_hash(data: dict) -> str:
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def _source_snapshot(item: IntakeItem, link_type: str) -> dict:
    return {
        "item_id": item.id, "item_ref": item.item_ref, "source_id": item.source_id, "channel": item.channel,
        "language": item.language, "link_type": link_type, "receipt_status": item.receipt_status,
        "company_received_at": item.company_received_at.isoformat() if item.company_received_at else None,
        "company_received_date": item.company_received_date.isoformat() if item.company_received_date else None,
    }


def _check_evidence(item: IntakeItem, criteria: CriteriaInput) -> list[dict]:
    entries = []
    for name in CRITERIA:
        c: CriterionInput = getattr(criteria, name)
        if c.status == "present":
            if not c.evidence.strip() or c.evidence not in item.narrative:
                raise HTTPException(422, f"{name}: evidence must be an exact quote from {item.item_ref}")
        entries.append({"criterion": name, "item_id": item.id, "item_ref": item.item_ref, "status": c.status,
                        "evidence": c.evidence if c.status != "absent" else ""})
    return entries


def _check_fields(fields: CaseFields, items: list[IntakeItem]) -> None:
    corpus = "\n".join(i.narrative for i in items).lower()
    checks = {"patient_token": fields.patient_token, "reporter_token": fields.reporter_token,
              "suspect_product": fields.suspect_product, "event_date_text": fields.event_date_text}
    for name, value in checks.items():
        if value and value.lower() not in corpus:
            raise HTTPException(422, f"{name} '{value}' does not appear in any linked source; "
                                     "identifiers, products and dates must come from source evidence")
    for term in fields.event_terms:
        if term.lower() not in corpus:
            raise HTTPException(422, f"event term '{term}' does not appear in any linked source")


def _merge_criteria(data: dict, entries: list[dict]) -> None:
    for e in entries:
        lst = data["criteria"].setdefault(e["criterion"], [])
        lst[:] = [x for x in lst if x["item_id"] != e["item_id"]]
        lst.append({k: v for k, v in e.items() if k != "criterion"})


def current_revision(db: Session, case: Case) -> CaseRevision:
    return db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id,
                                                 CaseRevision.revision == case.current_revision)).scalar_one()


def linked_items(db: Session, case: Case) -> list[IntakeItem]:
    return list(db.execute(select(IntakeItem).join(CaseSource, CaseSource.intake_item_id == IntakeItem.id)
                           .where(CaseSource.case_id == case.id).order_by(IntakeItem.id)).scalars())


def supersede_stale_exports(db: Session, case: Case) -> list[str]:
    """Mark non-accepted released/validated exports as superseded when the case revision advances.

    Historical import attempts and acknowledgements on those exports are retained (append-only).
    Queued attempts on superseded exports are cancelled so they are never transmitted. Attempts already
    in flight ("sending") are left for the gateway to record, so a simulator outcome is never lost.
    """
    refs: list[str] = []
    for exp in db.execute(select(Export).where(
            Export.case_id == case.id,
            Export.status.in_(("validated", "failed_validation", "released", "pending")))).scalars():
        accepted = db.execute(select(ImportAttempt.id).where(
            ImportAttempt.export_id == exp.id, ImportAttempt.status == "accepted")).first()
        if accepted:
            continue
        if exp.status != "superseded":
            refs.append(exp.export_ref)
            exp.status = "superseded"
        for att in db.execute(select(ImportAttempt).where(
                ImportAttempt.export_id == exp.id, ImportAttempt.status == "queued")).scalars():
            att.status = "cancelled"
            att.completed_at = utcnow()
            att.simulator_response = {"error": "export_superseded",
                                      "detail": "Case changed; queued attempt cancelled without transmission"}
    return refs


def _new_revision(db: Session, user: User, case: Case, data: dict, reason: str) -> CaseRevision:
    case.current_revision += 1
    case.updated_at = utcnow()
    rev = CaseRevision(case_id=case.id, revision=case.current_revision, data=data, content_hash=rev_hash(data),
                       change_reason=reason, created_by=user.id, created_at=case.updated_at)
    db.add(rev)
    db.flush()
    superseded = supersede_stale_exports(db, case)
    if superseded:
        audit.record(db, user, "exports_superseded", "case", case.id, entity_ref=case.case_ref,
                     revision=rev.revision, reason=reason, after={"exports": superseded})
    return rev


def export_blockers(db: Session, case: Case) -> list[str]:
    """Reasons an export must not be generated, released or transmitted for the current revision."""
    blockers: list[str] = []
    rev = current_revision(db, case)
    if case.status not in ("assessed", "released"):
        blockers.append(f"case status is {case.status}; verified medical assessment required")
    if not _valid_signature(db, case, rev, "case_verification"):
        blockers.append("current revision lacks a valid verification signature")
    if not valid_assessment(db, case, rev):
        blockers.append("current revision lacks a valid medical assessment signature")
    pending_fu = [i for i in rev.data.get("followups", []) if not db.execute(
        select(FollowupDecision.id).where(FollowupDecision.case_id == case.id,
                                          FollowupDecision.intake_item_id == i)).first()]
    if pending_fu:
        blockers.append(f"follow-up decision required for item(s) {pending_fu}")
    for clk in db.execute(select(ReportingClock).where(
            ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
            ReportingClock.completed_at.is_(None))).scalars():
        if clk.status == "unknown_start":
            blockers.append(f"{clk.clock_type} clock has unresolved company receipt (unknown_start)")
        if clk.status == "awaiting_criteria":
            blockers.append(f"{clk.clock_type} clock is awaiting minimum criteria")
    tz = ZoneInfo(config_control.active(db, "clock_rules").content["timezone"])
    for item in linked_items(db, case):
        # date_only is usable; any other unresolved receipt status (unknown, ambiguous_offset, unparseable,
        # implausible_future) on a linked source blocks export.
        if item.receipt_status not in clocks.KNOWN_RECEIPT and item.receipt_status != "date_only":
            blockers.append(f"linked source {item.item_ref} has unresolved receipt ({item.receipt_status})")
        elif clocks.handover_precedes_receipt(item, tz):
            blockers.append(f"linked source {item.item_ref}: company receipt is later than the Safety handover; "
                            "correct the receipt evidence")
    missing_fields = [k for k in ("patient_token", "reporter_token", "suspect_product")
                      if not (rev.data.get("fields") or {}).get(k)]
    if missing_fields:
        blockers.append("essential fields missing: " + ", ".join(missing_fields))
    if not (rev.data.get("fields") or {}).get("event_terms"):
        blockers.append("essential fields missing: event_terms")
    return blockers


def lock_case(db: Session, case_id: int, expected_revision: int) -> Case:
    case = db.get(Case, case_id, with_for_update=True)
    if case is None:
        raise HTTPException(404, "Case not found")
    if case.current_revision != expected_revision:
        raise HTTPException(409, f"Case changed (now revision {case.current_revision}); reload before acting")
    return case


def _require_reason(reason: str) -> None:
    if not reason or len(reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")


def create_case(db: Session, user: User, item_id: int, expected_version: int, fields: CaseFields,
                criteria: CriteriaInput, reason: str) -> Case:
    _require_reason(reason)
    item = lock_item(db, item_id, expected_version)
    if item.status not in REVIEWABLE_ITEM_STATES or item.case_id:
        raise HTTPException(409, f"Item is not open for triage (status {item.status})")
    entries = _check_evidence(item, criteria)
    _check_fields(fields, [item])
    now = utcnow()
    case = Case(case_ref=temp_ref(), status="open", current_revision=0, created_by=user.id, created_at=now,
                updated_at=now, assignee_id=user.id, assigned_at=now)
    db.add(case)
    db.flush()
    case.case_ref = f"SOH-{case.id:06d}"
    data = {"fields": fields.model_dump(), "criteria": {}, "sources": [_source_snapshot(item, "initial")],
            "followups": []}
    _merge_criteria(data, entries)
    rev = _new_revision(db, user, case, data, reason)
    db.add(CaseSource(case_id=case.id, intake_item_id=item.id, link_type="initial", reason=reason,
                      linked_by=user.id, linked_at=now, case_revision=rev.revision))
    _disposition(db, user, item, "case_created", reason, case)
    audit.record(db, user, "case_created", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 reason=reason, after={"content_hash": rev.content_hash, "data": data,
                                       "suggestion_comparison": _compare_to_suggestion(db, item, entries)})
    timings.on_disposition(db, user, item)
    refresh(db, case, user)
    return case


def _compare_to_suggestion(db: Session, item: IntakeItem, entries: list[dict]) -> dict:
    from .models import ExtractionRun

    run = db.get(ExtractionRun, item.latest_extraction_id) if item.latest_extraction_id else None
    if not run or not run.suggestions:
        return {"extraction_run": None, "note": "no suggestions available; human-entered"}
    out = {"extraction_run": run.id, "mode": run.mode, "accepted": [], "changed": []}
    for e in entries:
        sug = run.suggestions["criteria"].get(e["criterion"], {})
        same = sug.get("status") == e["status"] and (sug.get("evidence") or "") == (e["evidence"] or "")
        out["accepted" if same else "changed"].append(e["criterion"])
    return out


def _disposition(db: Session, user: User, item: IntakeItem, disposition: str, reason: str, case: Case | None):
    before = {"status": item.status, "disposition": item.disposition}
    item.status = "linked" if case else item.status
    item.case_id = case.id if case else item.case_id
    item.disposition = disposition
    item.disposition_reason = reason
    item.triaged_by = user.id
    item.triaged_at = item.triaged_at or utcnow()
    item.version += 1
    audit.record(db, user, "intake_dispositioned", "intake_item", item.id, entity_ref=item.item_ref, reason=reason,
                 before=before, after={"status": item.status, "disposition": disposition,
                                       "case": case.case_ref if case else None})


def link_item(db: Session, user: User, item_id: int, expected_version: int, case_id: int, expected_revision: int,
              link_type: str, criteria: CriteriaInput, reason: str) -> Case:
    _require_reason(reason)
    if link_type not in ("followup", "duplicate_source", "additional_information"):
        raise HTTPException(422, "link_type must be followup, duplicate_source or additional_information")
    case = lock_case(db, case_id, expected_revision)
    item = lock_item(db, item_id, expected_version)
    if item.status not in REVIEWABLE_ITEM_STATES or item.case_id:
        raise HTTPException(409, f"Item is not open for triage (status {item.status})")
    entries = _check_evidence(item, criteria)
    data = copy.deepcopy(current_revision(db, case).data)
    _merge_criteria(data, entries)
    data["sources"].append(_source_snapshot(item, link_type))
    if link_type == "followup":
        data["followups"].append(item.id)
    rev = _new_revision(db, user, case, data, f"Linked {item.item_ref} as {link_type}: {reason}")
    db.add(CaseSource(case_id=case.id, intake_item_id=item.id, link_type=link_type, reason=reason,
                      linked_by=user.id, linked_at=utcnow(), case_revision=rev.revision))
    _disposition(db, user, item, f"linked_{link_type}", reason, case)
    audit.record(db, user, "case_source_linked", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 reason=reason, after={"item": item.item_ref, "link_type": link_type, "content_hash": rev.content_hash,
                                       "suggestion_comparison": _compare_to_suggestion(db, item, entries)})
    timings.on_disposition(db, user, item)
    refresh(db, case, user)
    return case


def revise_case(db: Session, user: User, case_id: int, expected_revision: int, fields: CaseFields,
                criteria_by_item: dict[int, CriteriaInput], reason: str) -> Case:
    _require_reason(reason)
    case = lock_case(db, case_id, expected_revision)
    items = {i.id: i for i in linked_items(db, case)}
    data = copy.deepcopy(current_revision(db, case).data)
    _check_fields(fields, list(items.values()))
    before_fields = data["fields"]
    data["fields"] = fields.model_dump()
    for item_id, crit in criteria_by_item.items():
        if item_id not in items:
            raise HTTPException(422, f"Item {item_id} is not linked to this case")
        _merge_criteria(data, _check_evidence(items[item_id], crit))
    if rev_hash(data) == current_revision(db, case).content_hash:
        raise HTTPException(409, "No change to record")
    rev = _new_revision(db, user, case, data, reason)
    audit.record(db, user, "case_revised", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 reason=reason, before={"fields": before_fields}, after={"fields": data["fields"],
                                                                        "content_hash": rev.content_hash})
    refresh(db, case, user)
    return case


def snapshot_receipt_change(db: Session, user: User, item: IntakeItem, reason: str) -> None:
    """A receipt correction on a linked item is a material change to the case (day-zero basis)."""
    if not item.case_id:
        return
    case = db.get(Case, item.case_id, with_for_update=True)
    data = copy.deepcopy(current_revision(db, case).data)
    for s in data["sources"]:
        if s["item_id"] == item.id:
            s.update({k: v for k, v in _source_snapshot(item, s["link_type"]).items() if k != "link_type"})
    rev = _new_revision(db, user, case, data, f"Receipt correction on {item.item_ref}: {reason}")
    audit.record(db, user, "case_revised", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 reason=f"Receipt correction on {item.item_ref}", after={"content_hash": rev.content_hash})
    refresh(db, case, user)


def _valid_signature(db: Session, case: Case, rev: CaseRevision, meaning: str) -> Signature | None:
    return db.execute(select(Signature).where(
        Signature.record_type == "case", Signature.record_id == case.id, Signature.meaning == meaning,
        Signature.record_revision == rev.revision, Signature.content_hash == rev.content_hash,
    ).order_by(Signature.id.desc())).scalars().first()


def _assessment_decision(a: MedicalAssessment) -> dict:
    return {
        "seriousness": a.seriousness,
        "seriousness_criteria": list(a.seriousness_criteria or []),
        "expectedness": a.expectedness,
        "causality": a.causality,
        "rationale": a.rationale,
    }


def valid_assessment(db: Session, case: Case, rev: CaseRevision) -> MedicalAssessment | None:
    a = db.execute(select(MedicalAssessment).where(MedicalAssessment.case_id == case.id,
                                                   MedicalAssessment.case_revision == rev.revision)
                   .order_by(MedicalAssessment.id.desc())).scalars().first()
    if a is None:
        return None
    sig = db.get(Signature, a.signature_id)
    if sig is None:
        return None
    expected = canonical_decision_hash(rev.content_hash, _assessment_decision(a))
    return a if sig.content_hash == expected else None


def verify_case(db: Session, user: User, case_id: int, expected_revision: int, password: str) -> Case:
    case = lock_case(db, case_id, expected_revision)
    rev = current_revision(db, case)
    missing = [c for c in CRITERIA if not any(e["status"] == "present" for e in rev.data["criteria"].get(c, []))]
    if missing:
        raise HTTPException(409, "Cannot verify: minimum criteria not established: " + ", ".join(missing))
    if _valid_signature(db, case, rev, "case_verification"):
        raise HTTPException(409, "This revision is already verified")
    sig = sign(db, user, password, "case_verification", "case", case.id, rev.revision, rev.content_hash)
    audit.record(db, user, "case_verified", "case", case.id, entity_ref=case.case_ref, revision=rev.revision,
                 signature_id=sig.id, after={"content_hash": rev.content_hash})
    refresh(db, case, user)
    return case


def assess(db: Session, user: User, case_id: int, body: AssessmentInput) -> Case:
    if user.role != "medical_reviewer":  # defence in depth behind the route permission
        raise HTTPException(403, "Only a medical reviewer may record seriousness, expectedness or causality")
    if body.seriousness == "serious" and not body.seriousness_criteria:
        raise HTTPException(422, "Select at least one seriousness criterion for a serious assessment")
    if body.seriousness == "non_serious" and body.seriousness_criteria:
        raise HTTPException(422, "Seriousness criteria apply only to serious assessments")
    case = lock_case(db, case_id, body.expected_revision)
    rev = current_revision(db, case)
    if not _valid_signature(db, case, rev, "case_verification"):
        raise HTTPException(409, "Case revision must be verified by a processor before medical assessment")
    if valid_assessment(db, case, rev):
        raise HTTPException(409, "This revision already has a signed medical assessment")
    decision = {
        "seriousness": body.seriousness,
        "seriousness_criteria": list(body.seriousness_criteria),
        "expectedness": body.expectedness,
        "causality": body.causality,
        "rationale": body.rationale,
    }
    sig = sign(db, user, body.password, "medical_assessment", "case", case.id, rev.revision, rev.content_hash,
               decision=decision)
    a = MedicalAssessment(case_id=case.id, case_revision=rev.revision, seriousness=body.seriousness,
                          seriousness_criteria=list(body.seriousness_criteria), expectedness=body.expectedness,
                          causality=body.causality, rationale=body.rationale, assessed_by=user.id,
                          assessed_at=sig.signed_at, signature_id=sig.id)
    db.add(a)
    db.flush()
    audit.record(db, user, "medical_assessment_signed", "case", case.id, entity_ref=case.case_ref,
                 revision=rev.revision, reason=body.rationale, signature_id=sig.id,
                 after={"seriousness": a.seriousness, "criteria": a.seriousness_criteria,
                        "expectedness": a.expectedness, "causality": a.causality})
    refresh(db, case, user)
    return case


def decide_followup(db: Session, user: User, case_id: int, expected_revision: int, item_id: int,
                    changes_seriousness: bool, rationale: str, password: str) -> Case:
    if user.role != "medical_reviewer":
        raise HTTPException(403, "Only a medical reviewer may decide whether a follow-up changes seriousness")
    _require_reason(rationale)
    case = lock_case(db, case_id, expected_revision)
    rev = current_revision(db, case)
    if item_id not in rev.data.get("followups", []):
        raise HTTPException(422, "Item is not linked to this case as a follow-up")
    if db.execute(select(FollowupDecision.id).where(FollowupDecision.case_id == case.id,
                                                    FollowupDecision.intake_item_id == item_id)).first():
        raise HTTPException(409, "A decision has already been recorded for this follow-up")
    assessment = valid_assessment(db, case, rev)
    rules = config_control.active(db, "clock_rules")
    item = db.get(IntakeItem, item_id)
    receipt = clocks.receipt_point(item, ZoneInfo(rules.content["timezone"]))
    receipt_snapshot = {
        "item_ref": item.item_ref,
        "receipt_status": item.receipt_status,
        "company_received_at": item.company_received_at.isoformat() if item.company_received_at else None,
        "company_received_date": item.company_received_date.isoformat() if item.company_received_date else None,
        "receipt_kind": receipt.status,
        "evidence": item.receipt_evidence,
    }
    assessment_snapshot = _assessment_dict(assessment)
    decision = {"item_id": item_id, "changes_seriousness": changes_seriousness, "rationale": rationale,
                "assessment_snapshot": assessment_snapshot, "receipt_snapshot": receipt_snapshot,
                "rule_version": rules.content["rule_version"]}
    sig = sign(db, user, password, "followup_significance", "case", case.id, rev.revision, rev.content_hash,
               decision=decision)
    db.add(FollowupDecision(case_id=case.id, intake_item_id=item_id, case_revision=rev.revision,
                            changes_seriousness=changes_seriousness, rationale=rationale,
                            assessment_snapshot=assessment_snapshot, receipt_snapshot=receipt_snapshot,
                            rule_version=rules.content["rule_version"], config_revision_id=rules.id,
                            decided_by=user.id, decided_at=sig.signed_at, signature_id=sig.id))
    db.flush()
    audit.record(db, user, "followup_decision_signed", "case", case.id, entity_ref=case.case_ref,
                 revision=rev.revision, reason=rationale, signature_id=sig.id,
                 after={"item_id": item_id, "changes_seriousness": changes_seriousness,
                        "rule_version": rules.content["rule_version"]})
    refresh(db, case, user)
    return case


def _assessment_dict(a: MedicalAssessment | None) -> dict | None:
    return {"seriousness": a.seriousness, "expectedness": a.expectedness} if a else None


def _segment(data: dict) -> str | int:
    """The information segment a revision belongs to: the initial report, or the latest linked follow-up."""
    fus = data.get("followups") or []
    return fus[-1] if fus else "initial"


def segment_assessments(db: Session, case: Case) -> list[tuple[str | int, MedicalAssessment]]:
    """Valid signed assessments in revision order, each attributed to the segment it was made on."""
    revs = {r.revision: r for r in db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id)).scalars()}
    out = []
    for a in db.execute(select(MedicalAssessment).where(MedicalAssessment.case_id == case.id)
                        .order_by(MedicalAssessment.case_revision, MedicalAssessment.id)).scalars():
        rev = revs.get(a.case_revision)
        sig = db.get(Signature, a.signature_id)
        if rev is None or sig is None:
            continue
        if sig.content_hash != canonical_decision_hash(rev.content_hash, _assessment_decision(a)):
            continue
        out.append((_segment(rev.data), a))
    return out


def _with_source(clock: dict, source: str, a: MedicalAssessment | None) -> dict:
    clock["basis"] = {**clock.get("basis", {}), "assessment_source": source,
                      "assessment_revision": a.case_revision if a else None}
    return clock


def compute_clock_set(db: Session, case: Case) -> list[dict]:
    """Initial and follow-up clocks are judged on their own segment's assessment.

    A reassessment made after a follow-up was linked belongs to that follow-up and never rewrites the
    initial obligation (which would hide a due report or invent an overdue one).
    """
    rules = config_control.active(db, "clock_rules")
    rev = current_revision(db, case)
    items = {i.id: i for i in linked_items(db, case)}
    verified = _valid_signature(db, case, rev, "case_verification") is not None
    attributed = segment_assessments(db, case)
    out = []
    initial_seg = [a for seg, a in attributed if seg == "initial"]
    if initial_seg:
        source, a_init, v_init = "initial_segment", initial_seg[-1], True
    elif attributed:
        source, a_init, v_init = "first_assessment", attributed[0][1], True
    else:
        source, a_init, v_init = "none", None, verified
    initial = clocks.compute_initial(rev.data, items, _assessment_dict(a_init), v_init, rules.content)
    out.append({**_with_source(initial, source, a_init), "clock_type": "initial", "source_intake_item_id": None})
    decisions = db.execute(select(FollowupDecision).where(FollowupDecision.case_id == case.id,
                                                          FollowupDecision.changes_seriousness.is_(True))).scalars()
    for d in decisions:
        own = [a for seg, a in attributed if seg == d.intake_item_id]
        if own:
            fu = clocks.compute_followup(items[d.intake_item_id], _assessment_dict(own[-1]), True, rules.content)
            _with_source(fu, "followup_segment", own[-1])
        else:
            fu = clocks.compute_followup(items[d.intake_item_id], d.assessment_snapshot, verified, rules.content)
            _with_source(fu, "decision_snapshot" if d.assessment_snapshot else "none", None)
        if d.receipt_snapshot:
            fu["basis"] = {**fu.get("basis", {}), "decision_receipt_snapshot": d.receipt_snapshot,
                           "decision_rule_version": d.rule_version}
        out.append({**fu, "clock_type": "followup", "source_intake_item_id": d.intake_item_id})
    for c in out:
        c["rule_version"] = rules.content["rule_version"]
        c["config_revision_id"] = rules.id
    return out


def refresh(db: Session, case: Case, actor: User | None) -> None:
    """Recompute status and clocks; changed clocks supersede old rows (history is kept)."""
    now = utcnow()
    current = {(c.clock_type, c.source_intake_item_id): c for c in db.execute(
        select(ReportingClock).where(ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None))
    ).scalars()}
    for new in compute_clock_set(db, case):
        key = (new["clock_type"], new["source_intake_item_id"])
        old = current.get(key)
        same = old is not None and (old.status, old.day_zero_local_date, old.due_date, old.config_revision_id) == (
            new["status"], new["day_zero_local_date"], new["due_date"], new["config_revision_id"])
        if same:
            continue
        completed = old.completed_at if old is not None and old.completed_at and \
            (old.day_zero_local_date, old.due_date) == (new["day_zero_local_date"], new["due_date"]) else None
        if old is not None:
            old.superseded_at = now
        row = ReportingClock(case_id=case.id, clock_type=new["clock_type"],
                             source_intake_item_id=new["source_intake_item_id"], status=new["status"],
                             day_zero_at=new["day_zero_at"], day_zero_local_date=new["day_zero_local_date"],
                             due_date=new["due_date"], due_at=new["due_at"], rule_version=new["rule_version"],
                             config_revision_id=new["config_revision_id"], basis=new["basis"],
                             case_revision=case.current_revision, computed_at=now, completed_at=completed,
                             completion_basis=old.completion_basis if completed else None)
        db.add(row)
        db.flush()
        audit.record(db, actor, "clock_computed", "case", case.id, entity_ref=case.case_ref,
                     revision=case.current_revision,
                     before={"status": old.status, "day_zero": old.day_zero_local_date, "due": old.due_date} if old else None,
                     after={"clock": new["clock_type"], "status": new["status"], "day_zero": new["day_zero_local_date"],
                            "due": new["due_date"], "rule": new["rule_version"]})
    _derive_status(db, case)


def _derive_status(db: Session, case: Case) -> None:
    rev = current_revision(db, case)
    status = "open"
    if _valid_signature(db, case, rev, "case_verification"):
        status = "verified"
        if valid_assessment(db, case, rev):
            status = "assessed"
            exp = db.execute(select(Export).where(Export.case_id == case.id, Export.case_revision == rev.revision,
                                                  Export.status == "released")).scalars().first()
            if exp:
                status = "released"
                if db.execute(select(ImportAttempt.id).where(ImportAttempt.export_id == exp.id,
                                                             ImportAttempt.status == "accepted")).first():
                    status = "import_accepted"
    if status != case.status:
        case.status = status
