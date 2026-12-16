from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit, cases
from ..clock import utcnow
from ..db import get_db
from ..screening import screen
from ..extraction import service as extraction
from ..intake import service as intake
from ..intake.adapters import ADAPTERS
from ..models import (
    AuditEvent,
    Case,
    DuplicateCandidate,
    ExtractionRun,
    IntakeBatch,
    IntakeItem,
    IntakeQuarantine,
    IntakeSourceRepeat,
    ReceiptCorrection,
    User,
)
from ..security import require
from ..serial import row
from ..signatures import sign, signatures_for, to_dict

router = APIRouter(prefix="/api/intake", tags=["intake"])


@router.get("/adapters")
def adapters(_: User = Depends(require("read"))):
    return sorted(ADAPTERS)


@router.post("/batches")
async def upload(file: UploadFile = File(...), adapter: str = Form(...), user: User = Depends(require("intake.import")),
                 db: Session = Depends(get_db)):
    data = await file.read()
    batch = intake.import_batch(db, user, file.filename or "upload", adapter, data)
    db.commit()
    return row(batch)


@router.get("/batches")
def batches(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    return [row(b) for b in db.execute(select(IntakeBatch).order_by(IntakeBatch.id.desc())).scalars()]


@router.get("/batches/{batch_id}")
def batch_detail(batch_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    b = db.get(IntakeBatch, batch_id)
    if b is None:
        raise HTTPException(404, "Batch not found")
    items = db.execute(select(IntakeItem).where(IntakeItem.batch_id == b.id).order_by(IntakeItem.row_number)).scalars()
    return {
        "batch": row(b),
        "items": [row(i, {"raw_record", "narrative"}) for i in items],
        "repeats": [row(r) for r in db.execute(select(IntakeSourceRepeat).where(IntakeSourceRepeat.batch_id == b.id))
                    .scalars()],
        "quarantine": [row(q) for q in db.execute(select(IntakeQuarantine).where(IntakeQuarantine.batch_id == b.id))
                       .scalars()],
    }


@router.get("/items")
def items(status: str | None = None, category: str | None = None, pending: bool = False,
          _: User = Depends(require("read")), db: Session = Depends(get_db)):
    q = select(IntakeItem).order_by(IntakeItem.urgent.desc(), IntakeItem.id)
    if pending:
        q = q.where(IntakeItem.status.in_(("awaiting_screening", "in_review", "info_requested")))
    if status:
        q = q.where(IntakeItem.status == status)
    if category:
        q = q.where(IntakeItem.screening_category == category)
    return [row(i, {"raw_record", "narrative"}) for i in db.execute(q.limit(1000)).scalars()]


@router.get("/items/{item_id}")
def item_detail(item_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    item = db.get(IntakeItem, item_id)
    if item is None:
        raise HTTPException(404, "Item not found")
    runs = db.execute(select(ExtractionRun).where(ExtractionRun.intake_item_id == item.id)
                      .order_by(ExtractionRun.id.desc())).scalars().all()
    dups = db.execute(select(DuplicateCandidate).where(or_(DuplicateCandidate.left_item_id == item.id,
                                                           DuplicateCandidate.right_item_id == item.id))).scalars().all()
    case = db.get(Case, item.case_id) if item.case_id else None
    events = db.execute(select(AuditEvent).where(AuditEvent.entity_type == "intake_item", AuditEvent.entity_id == item.id)
                        .order_by(AuditEvent.id)).scalars()
    return {
        "item": row(item),
        "latest_extraction": row(runs[0]) if runs else None,
        "extraction_history": [row(r, {"suggestions"}) for r in runs],
        "duplicate_candidates": [_dup_view(db, d) for d in dups],
        "receipt_corrections": [row(c) for c in db.execute(select(ReceiptCorrection)
                                                           .where(ReceiptCorrection.intake_item_id == item.id)).scalars()],
        "case": {"id": case.id, "case_ref": case.case_ref, "status": case.status,
                 "current_revision": case.current_revision} if case else None,
        "signatures": [to_dict(s) for s in signatures_for(db, "intake_item", item.id)],
        "audit": [row(e, {"before", "after"}) | {"after": e.after} for e in events],
    }


def _dup_view(db: Session, d: DuplicateCandidate) -> dict:
    left, right = db.get(IntakeItem, d.left_item_id), db.get(IntakeItem, d.right_item_id)
    return row(d) | {"left_ref": left.item_ref, "left_source": left.source_id,
                     "right_ref": right.item_ref, "right_source": right.source_id}


class CreateCaseIn(BaseModel):
    expected_version: int
    fields: cases.CaseFields
    criteria: cases.CriteriaInput
    reason: str = Field(max_length=2000)


@router.post("/items/{item_id}/create-case")
def create_case(item_id: int, body: CreateCaseIn, user: User = Depends(require("intake.review")),
                db: Session = Depends(get_db)):
    case = cases.create_case(db, user, item_id, body.expected_version, body.fields, body.criteria, body.reason)
    db.commit()
    return {"case_id": case.id, "case_ref": case.case_ref}


class LinkIn(BaseModel):
    expected_version: int
    case_id: int
    expected_case_revision: int
    link_type: str
    criteria: cases.CriteriaInput
    reason: str = Field(max_length=2000)


@router.post("/items/{item_id}/link")
def link(item_id: int, body: LinkIn, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    case = cases.link_item(db, user, item_id, body.expected_version, body.case_id, body.expected_case_revision,
                           body.link_type, body.criteria, body.reason)
    db.commit()
    return {"case_id": case.id, "case_ref": case.case_ref, "revision": case.current_revision}


class ExcludeIn(BaseModel):
    expected_version: int
    reason: str = Field(max_length=2000)
    password: str


@router.post("/items/{item_id}/exclude")
def exclude(item_id: int, body: ExcludeIn, user: User = Depends(require("intake.review")),
            db: Session = Depends(get_db)):
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "Exclusion requires a reason of at least 10 characters")
    item = intake.lock_item(db, item_id, body.expected_version)
    if item.status not in cases.REVIEWABLE_ITEM_STATES:
        raise HTTPException(409, f"Item is not open for triage (status {item.status})")
    sig = sign(db, user, body.password, "intake_exclusion", "intake_item", item.id, item.version, item.checksum,
               decision={"reason": body.reason, "item_ref": item.item_ref, "source_id": item.source_id})
    before = {"status": item.status}
    item.status = "excluded"
    item.disposition = "excluded"
    item.disposition_reason = body.reason
    item.triaged_by = user.id
    item.triaged_at = utcnow()
    item.version += 1
    audit.record(db, user, "intake_excluded", "intake_item", item.id, entity_ref=item.item_ref, reason=body.reason,
                 signature_id=sig.id, before=before, after={"status": "excluded"})
    db.commit()
    return row(item, {"raw_record", "narrative"})


class ReasonIn(BaseModel):
    expected_version: int
    reason: str = Field(max_length=2000)


@router.post("/items/{item_id}/request-info")
def request_info(item_id: int, body: ReasonIn, user: User = Depends(require("intake.review")),
                 db: Session = Depends(get_db)):
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    item = intake.lock_item(db, item_id, body.expected_version)
    if item.status != "in_review":
        raise HTTPException(409, f"Item is not in review (status {item.status})")
    item.status = "info_requested"
    item.disposition = "information_requested"
    item.disposition_reason = body.reason
    item.version += 1
    audit.record(db, user, "intake_information_requested", "intake_item", item.id, entity_ref=item.item_ref,
                 reason=body.reason, after={"status": item.status})
    db.commit()
    return row(item, {"raw_record", "narrative"})


@router.post("/items/{item_id}/reopen")
def reopen(item_id: int, body: ReasonIn, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    if user.role != "supervisor":
        raise HTTPException(403, "Only a supervisor can reopen an excluded item")
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    item = intake.lock_item(db, item_id, body.expected_version)
    if item.status != "excluded":
        raise HTTPException(409, "Only excluded items can be reopened")
    item.status = "in_review"
    item.disposition = None
    item.triaged_at = None
    item.version += 1
    audit.record(db, user, "intake_reopened", "intake_item", item.id, entity_ref=item.item_ref, reason=body.reason,
                 before={"status": "excluded"}, after={"status": "in_review"})
    db.commit()
    return row(item, {"raw_record", "narrative"})


class ReceiptIn(BaseModel):
    expected_version: int
    company_received_at: str = Field(max_length=64)
    evidence_reference: str = Field(max_length=500)
    reason: str = Field(max_length=2000)


@router.post("/items/{item_id}/correct-receipt")
def correct_receipt(item_id: int, body: ReceiptIn, user: User = Depends(require("receipt.correct")),
                    db: Session = Depends(get_db)):
    item = intake.correct_receipt(db, user, item_id, body.expected_version, body.company_received_at,
                                  body.evidence_reference, body.reason)
    if item.latest_extraction_id:
        run = db.get(ExtractionRun, item.latest_extraction_id)
        item.screening_category, item.screening_reasons, item.urgent = screen(item, run.suggestions, run.status)
    cases.snapshot_receipt_change(db, user, item, body.reason)
    db.commit()
    return row(item, {"raw_record", "narrative"})


class VersionIn(BaseModel):
    expected_version: int


@router.post("/items/{item_id}/rerun-extraction")
def rerun(item_id: int, body: VersionIn, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    item = intake.lock_item(db, item_id, body.expected_version)
    extraction.request_rerun(db, user, item)
    db.commit()
    return {"ok": True}


@router.get("/quarantine")
def quarantine(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    return [row(q) for q in db.execute(select(IntakeQuarantine).order_by(IntakeQuarantine.status.desc(),
                                                                         IntakeQuarantine.id)).scalars()]


class ResolveIn(BaseModel):
    resolution: str = Field(max_length=2000)
    resolution_kind: str = Field(description="authorised_disposition or recover_for_reprocessing")
    password: str


@router.post("/quarantine/{qid}/resolve")
def resolve(qid: int, body: ResolveIn, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    q = intake.resolve_quarantine(db, user, qid, body.resolution, resolution_kind=body.resolution_kind,
                                  password=body.password)
    db.commit()
    return row(q)
