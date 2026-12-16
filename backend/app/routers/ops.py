from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from .. import alerts, audit, work
from ..clock import utcnow
from ..config import get_settings
from ..db import get_db
from ..duplicates import ALGORITHM_VERSION, THRESHOLD
from ..gateway import service as gateway
from ..gateway import xml_contract
from ..models import Alert, Case, DuplicateCandidate, Export, ExtractionRun, ImportAttempt, IntakeItem, User
from ..security import require
from ..serial import row

router = APIRouter(prefix="/api", tags=["operations"])


@router.get("/ops/overview")
def overview(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    return work.overview(db)


@router.get("/ops/queue")
def queue(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    return work.queue(db)


@router.get("/ops/metrics")
def metrics(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    return work.metrics(db)


@router.get("/alerts")
def list_alerts(status: str | None = None, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    status_rank = case({"open": 0, "acknowledged": 1}, value=Alert.status, else_=2)
    severity_rank = case({"critical": 0, "high": 1, "warning": 2}, value=Alert.severity, else_=3)
    q = select(Alert).order_by(status_rank, Alert.escalated_at.is_(None), severity_rank,
                               Alert.due_at.asc().nulls_first(), Alert.id.desc())
    if status:
        q = q.where(Alert.status == status)
    return [row(a) for a in db.execute(q.limit(500)).scalars()]


class AckIn(BaseModel):
    note: str = Field(max_length=1000)


@router.post("/alerts/{alert_id}/ack")
def ack(alert_id: int, body: AckIn, user: User = Depends(require("alert.ack")), db: Session = Depends(get_db)):
    a = alerts.acknowledge(db, user, alert_id, body.note)
    db.commit()
    return row(a)


@router.post("/alerts/evaluate")
def evaluate(user: User = Depends(require("alert.evaluate")), db: Session = Depends(get_db)):
    result = alerts.evaluate(db)
    audit.record(db, user, "alert_evaluation_requested", "alert", None, after=result)
    db.commit()
    return result


def _item_brief(db: Session, item_id: int) -> dict:
    i = db.get(IntakeItem, item_id)
    run = db.get(ExtractionRun, i.latest_extraction_id) if i.latest_extraction_id else None
    case = db.get(Case, i.case_id) if i.case_id else None
    return {"id": i.id, "item_ref": i.item_ref, "source_id": i.source_id, "channel": i.channel,
            "language": i.language, "narrative": i.narrative, "status": i.status, "version": i.version,
            "company_received_at": i.company_received_at, "receipt_status": i.receipt_status,
            "suggestions": run.suggestions if run else None, "extraction_mode": run.mode if run else None,
            "case": {"id": case.id, "case_ref": case.case_ref, "current_revision": case.current_revision} if case else None}


@router.get("/duplicates")
def duplicates(status: str | None = None, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    q = select(DuplicateCandidate).order_by(DuplicateCandidate.status.desc(), DuplicateCandidate.score.desc())
    if status:
        q = q.where(DuplicateCandidate.status == status)
    return {"algorithm_version": ALGORITHM_VERSION, "threshold": THRESHOLD,
            "candidates": [row(d) | {"left": _item_brief(db, d.left_item_id), "right": _item_brief(db, d.right_item_id)}
                           for d in db.execute(q).scalars()]}


class DecideIn(BaseModel):
    decision: Literal["confirmed_same_case", "rejected", "deferred"]
    reason: str = Field(max_length=2000)


@router.post("/duplicates/{cand_id}/decide")
def decide(cand_id: int, body: DecideIn, user: User = Depends(require("duplicate.decide")),
           db: Session = Depends(get_db)):
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    d = db.get(DuplicateCandidate, cand_id, with_for_update=True)
    if d is None:
        raise HTTPException(404, "Candidate not found")
    if d.status in ("confirmed_same_case", "rejected"):
        raise HTTPException(409, f"Candidate already decided ({d.status})")
    before = d.status
    d.status = body.decision
    d.decided_by = user.id
    d.decided_at = utcnow()
    d.reason = body.reason
    audit.record(db, user, "duplicate_decided", "duplicate_candidate", d.id, reason=body.reason,
                 before={"status": before}, after={"status": d.status, "left": d.left_item_id,
                                                   "right": d.right_item_id, "score": d.score})
    db.commit()
    return row(d)


@router.get("/gateway/exports")
def exports(_: User = Depends(require("read")), db: Session = Depends(get_db)):
    out = []
    for e in db.execute(select(Export).order_by(Export.id.desc())).scalars():
        case = db.get(Case, e.case_id)
        atts = db.execute(select(ImportAttempt).where(ImportAttempt.export_id == e.id)
                          .order_by(ImportAttempt.attempt_no)).scalars()
        out.append(row(e, {"xml"}) | {"case_ref": case.case_ref, "case_current_revision": case.current_revision,
                                      "attempts": [row(a) for a in atts]})
    return {"contract": xml_contract.CONTRACT, "e2b_r3_validation": xml_contract.E2B_STATUS, "exports": out}


@router.get("/gateway/exports/{export_id}/xml")
def export_xml(export_id: int, _: User = Depends(require("read")), db: Session = Depends(get_db)):
    e = db.get(Export, export_id)
    if e is None:
        raise HTTPException(404, "Export not found")
    return Response(e.xml, media_type="application/xml",
                    headers={"content-disposition": f'attachment; filename="{e.export_ref}.xml"'})


class PasswordIn(BaseModel):
    password: str


@router.post("/gateway/exports/{export_id}/release")
def release(export_id: int, body: PasswordIn, user: User = Depends(require("export.release")),
            db: Session = Depends(get_db)):
    e = gateway.release(db, user, export_id, body.password)
    db.commit()
    return row(e, {"xml"})


@router.post("/gateway/exports/{export_id}/submit")
def submit(export_id: int, user: User = Depends(require("import.submit")), db: Session = Depends(get_db)):
    a = gateway.submit(db, user, export_id)
    db.commit()
    return row(a)


@router.get("/gateway/simulator")
def simulator_status(_: User = Depends(require("read"))):
    try:
        with httpx.Client(base_url=get_settings().simulator_url, timeout=5) as c:
            return {"reachable": True, "control": c.get("/control").json(), "imports": c.get("/imports").json()["imports"]}
    except (httpx.HTTPError, ValueError, KeyError):
        return {"reachable": False, "control": None, "imports": []}


class SimControlIn(BaseModel):
    mode: Literal["normal", "reject_next", "error_next"]


@router.put("/gateway/simulator/control")
def simulator_control(body: SimControlIn, user: User = Depends(require("simulator.control")),
                      db: Session = Depends(get_db)):
    try:
        with httpx.Client(base_url=get_settings().simulator_url, timeout=5) as c:
            r = c.put("/control", json={"mode": body.mode})
            r.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(502, "Simulator unreachable")
    audit.record(db, user, "simulator_fault_injection_set", "simulator", None, after={"mode": body.mode})
    db.commit()
    return r.json()
