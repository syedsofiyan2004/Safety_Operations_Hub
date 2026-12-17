from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from .. import audit, cases, timings
from ..clock import utcnow
from ..db import get_db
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
from ..paging import Page, count, text_filter
from ..security import require
from ..serial import row
from ..signatures import sign, signatures_for, to_dict

router = APIRouter(prefix="/api/intake", tags=["intake"])


class ReasonOnlyIn(BaseModel):
    reason: str = Field(max_length=2000)


@router.get("/adapters")
def adapters(_: User = Depends(require("read"))):
    return sorted(ADAPTERS)


def _batch_view(b: IntakeBatch) -> dict:
    done = b.rows_processed or 0
    return row(b) | {"progress_pct": round(100 * done / b.rows_received) if b.rows_received else 100,
                     "rows_remaining": max(b.rows_received - done, 0)}


@router.post("/batches")
async def upload(file: UploadFile = File(...), adapter: str = Form(...), user: User = Depends(require("intake.import")),
                 db: Session = Depends(get_db)):
    data = await file.read()
    batch = intake.enqueue_batch(db, user, file.filename or "upload", adapter, data)
    db.commit()
    return _batch_view(batch)


@router.get("/batches")
def batches(response: Response, page: Page = Depends(), _: User = Depends(require("read")),
            db: Session = Depends(get_db)):
    q = select(IntakeBatch).order_by(IntakeBatch.id.desc())
    page.headers(response, count(db, q))
    return [_batch_view(b) for b in db.execute(q.offset(page.offset).limit(page.page_size)).scalars()]


@router.get("/batches/{batch_id}")
def batch_detail(batch_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    b = db.get(IntakeBatch, batch_id)
    if b is None:
        raise HTTPException(404, "Batch not found")
    items = db.execute(select(IntakeItem).where(IntakeItem.batch_id == b.id).order_by(IntakeItem.row_number)).scalars()
    return {
        "batch": _batch_view(b),
        "items": [row(i, {"raw_record", "narrative"}) for i in items],
        "repeats": [row(r) for r in db.execute(select(IntakeSourceRepeat).where(IntakeSourceRepeat.batch_id == b.id)
                                               .order_by(IntakeSourceRepeat.row_number)).scalars()],
        "quarantine": [row(q) for q in db.execute(select(IntakeQuarantine).where(IntakeQuarantine.batch_id == b.id)
                                                  .order_by(IntakeQuarantine.row_number)).scalars()],
    }


@router.post("/batches/{batch_id}/retry")
def retry_batch(batch_id: int, body: ReasonOnlyIn, user: User = Depends(require("intake.retry")),
                db: Session = Depends(get_db)):
    b = intake.retry_batch(db, user, batch_id, body.reason)
    db.commit()
    return _batch_view(b)


def _users(db: Session) -> dict[int, str]:
    return {u.id: u.display_name for u in db.execute(select(User)).scalars()}


def assignee_filter(column, assignee: str | None, user: User):
    if not assignee:
        return None
    if assignee == "me":
        return column == user.id
    if assignee == "unassigned":
        return column.is_(None)
    if assignee.isdigit():
        return column == int(assignee)
    raise HTTPException(422, "assignee must be me, unassigned or a user id")


@router.get("/items")
def items(response: Response, status: str | None = None, category: str | None = None, pending: bool = False,
          channel: str | None = None, language: str | None = None, q: str | None = None,
          assignee: str | None = None, urgent: bool | None = None, batch_id: int | None = None,
          page: Page = Depends(), user: User = Depends(require("read")), db: Session = Depends(get_db)):
    stmt = select(IntakeItem).order_by(IntakeItem.urgent.desc(), IntakeItem.id)
    if pending:
        stmt = stmt.where(IntakeItem.status.in_(("awaiting_screening", "in_review", "info_requested")))
    if status:
        stmt = stmt.where(IntakeItem.status == status)
    if category:
        stmt = stmt.where(IntakeItem.screening_category == category)
    if channel:
        stmt = stmt.where(IntakeItem.channel == channel)
    if language:
        stmt = stmt.where(IntakeItem.language == language)
    if urgent is not None:
        stmt = stmt.where(IntakeItem.urgent.is_(urgent))
    if batch_id is not None:
        stmt = stmt.where(IntakeItem.batch_id == batch_id)
    for cond in (text_filter((IntakeItem.item_ref, IntakeItem.source_id, IntakeItem.narrative), q),
                 assignee_filter(IntakeItem.assignee_id, assignee, user)):
        if cond is not None:
            stmt = stmt.where(cond)
    page.headers(response, count(db, stmt))
    names = _users(db)
    manual = timings.manual_item_ids(db, user)
    return [_masked(row(i, {"raw_record", "narrative"}), i.id in manual) | {"assignee": names.get(i.assignee_id)}
            for i in db.execute(stmt.offset(page.offset).limit(page.page_size)).scalars()]


MASKED = {"screening_category": "hidden (manual timing)", "screening_reasons": [], "urgent": None}


def _masked(view: dict, manual: bool) -> dict:
    """During a manual timed session the processor sees no AI/local-rules output for that item."""
    return view | {k: v for k, v in MASKED.items() if k in view} if manual else view


@router.get("/items/{item_id}")
def item_detail(item_id: int, user: User = Depends(require("read")), db: Session = Depends(get_db)):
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
    recovered = db.get(IntakeQuarantine, item.recovered_from_quarantine_id) if item.recovered_from_quarantine_id else None
    manual = item.id in timings.manual_item_ids(db, user)
    latest = row(runs[0]) if runs else None
    if manual and latest:
        latest |= {"suggestions": None, "agreement": None}
    return {
        "item": _masked(row(item), manual) | {"assignee": _users(db).get(item.assignee_id)},
        "manual_timing": manual,
        "recovered_from": row(recovered) if recovered else None,
        "latest_extraction": latest,
        "extraction_history": [row(r, {"suggestions", "agreement"}) for r in runs],
        "duplicate_candidates": [_dup_view(db, d) for d in dups],
        "receipt_corrections": [row(c) for c in db.execute(select(ReceiptCorrection)
                                                           .where(ReceiptCorrection.intake_item_id == item.id)).scalars()],
        "case": {"id": case.id, "case_ref": case.case_ref, "status": case.status,
                 "current_revision": case.current_revision} if case else None,
        "signatures": [to_dict(s) for s in signatures_for(db, "intake_item", item.id)],
        "audit": [row(e, {"before", "after"}) | {"after": e.after} for e in events],
    }


@router.get("/timing/current")
def timing_current(user: User = Depends(require("read")), db: Session = Depends(get_db)):
    t = timings.current(db, user)
    return row(t) if t else None


@router.post("/timing/next")
def timing_next(user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    t = timings.start_next(db, user)
    db.commit()
    return row(t)


@router.post("/items/{item_id}/timing/start")
def timing_start(item_id: int, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    t = timings.start(db, user, item_id)
    db.commit()
    return row(t)


class ActiveIn(BaseModel):
    active_ms: int = Field(ge=0, le=24 * 3600 * 1000)


@router.post("/timings/{timing_id}/active")
def timing_active(timing_id: int, body: ActiveIn, user: User = Depends(require("intake.review")),
                  db: Session = Depends(get_db)):
    t = timings.report_active(db, user, timing_id, body.active_ms)
    db.commit()
    return row(t)


@router.post("/timings/{timing_id}/abandon")
def timing_abandon(timing_id: int, body: ReasonOnlyIn, user: User = Depends(require("intake.review")),
                   db: Session = Depends(get_db)):
    if len(body.reason.strip()) < 5:
        raise HTTPException(422, "A reason is required")
    t = timings.abandon(db, user, timing_id, body.reason)
    db.commit()
    return row(t)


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
    timings.on_disposition(db, user, item)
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
def quarantine(response: Response, status: str | None = None, open_only: bool = False, q: str | None = None,
               assignee: str | None = None, page: Page = Depends(), user: User = Depends(require("read")),
               db: Session = Depends(get_db)):
    open_first = case((IntakeQuarantine.status.in_(intake.OPEN_QUARANTINE), 0), else_=1)
    stmt = select(IntakeQuarantine).order_by(open_first, IntakeQuarantine.id)
    if open_only:
        stmt = stmt.where(IntakeQuarantine.status.in_(intake.OPEN_QUARANTINE))
    if status:
        stmt = stmt.where(IntakeQuarantine.status == status)
    for cond in (text_filter((IntakeQuarantine.error_code, IntakeQuarantine.raw_record), q),
                 assignee_filter(IntakeQuarantine.assignee_id, assignee, user)):
        if cond is not None:
            stmt = stmt.where(cond)
    page.headers(response, count(db, stmt))
    names = _users(db)
    rows = db.execute(stmt.offset(page.offset).limit(page.page_size)).scalars().all()
    refs = {i.id: i.item_ref for i in db.execute(select(IntakeItem).where(
        IntakeItem.id.in_([r.recovered_item_id for r in rows if r.recovered_item_id]))).scalars()}
    batches = {b.id: b.batch_ref for b in db.execute(select(IntakeBatch).where(
        IntakeBatch.id.in_({r.batch_id for r in rows}))).scalars()}
    return [row(r) | {"assignee": names.get(r.assignee_id), "recovered_item_ref": refs.get(r.recovered_item_id),
                      "batch_ref": batches.get(r.batch_id)} for r in rows]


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


class RecoverIn(BaseModel):
    mode: Literal["corrected_record", "existing_item"]
    reason: str = Field(max_length=2000)
    password: str
    record: dict | None = None
    item_ref: str | None = Field(default=None, max_length=32)
    evidence_reference: str | None = Field(default=None, max_length=500)


@router.post("/quarantine/{qid}/recover")
def recover(qid: int, body: RecoverIn, user: User = Depends(require("intake.review")), db: Session = Depends(get_db)):
    item_id = None
    if body.mode == "existing_item":
        item = db.execute(select(IntakeItem).where(IntakeItem.item_ref == (body.item_ref or "").strip())
                          ).scalar_one_or_none()
        if item is None:
            raise HTTPException(422, f"Intake item '{body.item_ref}' not found")
        item_id = item.id
    q = intake.recover_quarantine(db, user, qid, mode=body.mode, reason=body.reason, password=body.password,
                                  record=body.record, item_id=item_id, evidence_reference=body.evidence_reference)
    db.commit()
    return row(q)
