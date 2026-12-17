from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, or_, select
from sqlalchemy.orm import Session

from .. import cases, evidence
from ..db import get_db
from ..paging import Page, count, text_filter
from .intake import assignee_filter
from ..gateway import service as gateway
from ..models import (
    AuditEvent,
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
from ..security import require
from ..serial import row
from ..signatures import to_dict

router = APIRouter(prefix="/api/cases", tags=["cases"])


@router.get("")
def list_cases(response: Response, q: str | None = None, status: str | None = None, assignee: str | None = None,
               page: Page = Depends(), user: User = Depends(require("read")), db: Session = Depends(get_db)):
    stmt = (select(Case, CaseRevision).join(CaseRevision, (CaseRevision.case_id == Case.id)
                                            & (CaseRevision.revision == Case.current_revision))
            .order_by(Case.id.desc()))
    if status:
        stmt = stmt.where(Case.status.in_(status.split(",")))
    for cond in (text_filter((Case.case_ref, cast(CaseRevision.data, Text)), q),
                 assignee_filter(Case.assignee_id, assignee, user)):
        if cond is not None:
            stmt = stmt.where(cond)
    page.headers(response, count(db, stmt))
    names = {u.id: u.display_name for u in db.execute(select(User)).scalars()}
    out = []
    for c, rev in db.execute(stmt.offset(page.offset).limit(page.page_size)).all():
        active = db.execute(select(ReportingClock).where(ReportingClock.case_id == c.id,
                                                         ReportingClock.superseded_at.is_(None))).scalars().all()
        clk = next((k for k in active if k.clock_type == "initial"), None)
        open_due = [k.due_at for k in active if k.completed_at is None and k.due_at is not None]
        out.append(row(c) | {"fields": rev.data["fields"], "sources": len(rev.data["sources"]),
                             "initial_clock": row(clk) if clk else None,
                             "next_due_at": min(open_due) if open_due else None,
                             "open_clocks": sum(1 for k in active if k.completed_at is None),
                             "assignee": names.get(c.assignee_id)})
    return out


@router.get("/{case_id}")
def case_detail(case_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "Case not found")
    rev = cases.current_revision(db, case)
    revisions = db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id)
                           .order_by(CaseRevision.revision.desc())).scalars().all()
    items = cases.linked_items(db, case)
    links = {s.intake_item_id: s for s in db.execute(select(CaseSource).where(CaseSource.case_id == case.id)).scalars()}
    sigs = db.execute(select(Signature).where(or_(
        (Signature.record_type == "case") & (Signature.record_id == case.id),
        (Signature.record_type == "export") & Signature.record_id.in_(select(Export.id).where(Export.case_id == case.id)),
    )).order_by(Signature.id)).scalars().all()
    assessments = db.execute(select(MedicalAssessment).where(MedicalAssessment.case_id == case.id)
                             .order_by(MedicalAssessment.id.desc())).scalars().all()
    valid = cases.valid_assessment(db, case, rev)
    clocks_all = db.execute(select(ReportingClock).where(ReportingClock.case_id == case.id)
                            .order_by(ReportingClock.id.desc())).scalars().all()
    exports = db.execute(select(Export).where(Export.case_id == case.id).order_by(Export.id.desc())).scalars().all()
    decisions = db.execute(select(FollowupDecision).where(FollowupDecision.case_id == case.id)).scalars().all()
    events = db.execute(select(AuditEvent).where(AuditEvent.entity_type == "case", AuditEvent.entity_id == case.id)
                        .order_by(AuditEvent.id)).scalars().all()
    owner = db.get(User, case.assignee_id) if case.assignee_id else None
    return {
        "case": row(case) | {"assignee": owner.display_name if owner else None},
        "current": row(rev),
        "revisions": [row(r, {"data"}) for r in revisions],
        "sources": [row(i, {"raw_record"}) | {"link_type": links[i.id].link_type, "link_reason": links[i.id].reason,
                                             "linked_at": links[i.id].linked_at} for i in items],
        "signatures": [to_dict(s, rev.revision if s.record_type == "case" else None,
                               rev.content_hash if s.record_type == "case" else None) for s in sigs],
        "assessments": [row(a) | {"applies_to_current_revision": valid is not None and a.id == valid.id}
                        for a in assessments],
        "followup_decisions": [row(d) for d in decisions],
        "pending_followups": [i for i in rev.data.get("followups", []) if i not in {d.intake_item_id for d in decisions}],
        "export_blockers": cases.export_blockers(db, case),
        "clocks": [row(c) for c in clocks_all if c.superseded_at is None],
        "clock_history": [row(c) for c in clocks_all if c.superseded_at is not None],
        "exports": [row(e, {"xml"}) | {"attempts": [row(a) for a in db.execute(
            select(ImportAttempt).where(ImportAttempt.export_id == e.id).order_by(ImportAttempt.attempt_no)).scalars()]}
            for e in exports],
        "timeline": [row(e, {"before"}) for e in events],
    }


class ReviseIn(BaseModel):
    expected_revision: int
    fields: cases.CaseFields
    criteria_by_item: dict[int, cases.CriteriaInput] = Field(default_factory=dict)
    reason: str = Field(max_length=2000)


@router.post("/{case_id}/revise")
def revise(case_id: int, body: ReviseIn, user: User = Depends(require("case.edit")), db: Session = Depends(get_db)):
    case = cases.revise_case(db, user, case_id, body.expected_revision, body.fields, body.criteria_by_item, body.reason)
    db.commit()
    return {"revision": case.current_revision, "status": case.status}


class SignIn(BaseModel):
    expected_revision: int
    password: str


@router.post("/{case_id}/verify")
def verify(case_id: int, body: SignIn, user: User = Depends(require("case.verify")), db: Session = Depends(get_db)):
    case = cases.verify_case(db, user, case_id, body.expected_revision, body.password)
    db.commit()
    return {"revision": case.current_revision, "status": case.status}


@router.post("/{case_id}/medical-assessment")
def medical(case_id: int, body: cases.AssessmentInput, user: User = Depends(require("medical.assess")),
            db: Session = Depends(get_db)):
    case = cases.assess(db, user, case_id, body)
    db.commit()
    return {"revision": case.current_revision, "status": case.status}


class FollowupIn(BaseModel):
    expected_revision: int
    intake_item_id: int
    changes_seriousness: bool
    rationale: str = Field(max_length=4000)
    password: str


@router.post("/{case_id}/followup-decision")
def followup(case_id: int, body: FollowupIn, user: User = Depends(require("followup.decide")),
             db: Session = Depends(get_db)):
    case = cases.decide_followup(db, user, case_id, body.expected_revision, body.intake_item_id,
                                 body.changes_seriousness, body.rationale, body.password)
    db.commit()
    return {"revision": case.current_revision, "status": case.status}


class ExportIn(BaseModel):
    expected_revision: int


@router.post("/{case_id}/exports")
def create_export(case_id: int, body: ExportIn, user: User = Depends(require("export.generate")),
                  db: Session = Depends(get_db)):
    exp = gateway.generate(db, user, case_id, body.expected_revision)
    db.commit()
    return row(exp, {"xml"})


@router.get("/{case_id}/items-for-link")
def linkable(case_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    return [row(i, {"raw_record", "narrative"}) for i in db.execute(
        select(IntakeItem).where(IntakeItem.status.in_(cases.REVIEWABLE_ITEM_STATES))).scalars()]


@router.post("/{case_id}/evidence-pack")
def evidence_pack(case_id: int, user: User = Depends(require("read")), db: Session = Depends(get_db)):
    data, digest, name = evidence.case_pack(db, user, case_id)
    db.commit()
    return Response(data, media_type="application/zip",
                    headers={"content-disposition": f'attachment; filename="{name}"', "x-content-sha256": digest})
