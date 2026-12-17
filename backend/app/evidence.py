"""Downloadable evidence packs: one case, or a system-wide inspection snapshot.

Each pack is a ZIP of JSON/CSV/XML files plus MANIFEST.json listing every file with its SHA-256, so a
reviewer can check that nothing was altered after download. Generation is audited with the SHA-256 of
the ZIP itself. Packs contain synthetic pilot data only and are labelled as such; the simulator
acknowledgement is never presented as a regulatory acknowledgement.
"""
import csv
import hashlib
import io
import json
import zipfile
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import audit, cases, work
from .clock import utcnow
from .config_control import SCHEMAS, active
from .models import (
    Alert,
    AuditEvent,
    Case,
    CaseRevision,
    CaseSource,
    ConfigRevision,
    DuplicateCandidate,
    Export,
    ExtractionRun,
    FollowupDecision,
    ImportAttempt,
    IntakeItem,
    IntakeQuarantine,
    MedicalAssessment,
    ReceiptCorrection,
    ReportingClock,
    Signature,
    TaskTiming,
    User,
)
from .serial import row

LABEL = ("SYNTHETIC DATA ONLY - local pilot prototype, not a validated GxP system. Simulator acknowledgements "
         "are local SafetyOne-simulator responses, not regulatory acknowledgements.")
_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def _json(obj) -> bytes:
    def default(o):
        if isinstance(o, (datetime, date)):
            return o.isoformat()
        return str(o)

    return json.dumps(obj, indent=2, sort_keys=True, default=default, ensure_ascii=False).encode("utf-8")


def _csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    if rows:
        cols = list(rows[0].keys())
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, default=str) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
    return buf.getvalue().encode("utf-8")


class Pack:
    def __init__(self):
        self.files: dict[str, bytes] = {}

    def add(self, path: str, content: bytes) -> None:
        self.files[path] = content

    def build(self, manifest: dict) -> bytes:
        manifest["files"] = [{"path": p, "sha256": hashlib.sha256(c).hexdigest(), "bytes": len(c)}
                             for p, c in sorted(self.files.items())]
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for path, content in [("MANIFEST.json", _json(manifest))] + sorted(self.files.items()):
                info = zipfile.ZipInfo(path, date_time=_FIXED_ZIP_TIME)
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, content)
        return out.getvalue()


def _audit_for(db: Session, pairs: list[tuple[str, int]]) -> list[dict]:
    if not pairs:
        return []
    conds = [((AuditEvent.entity_type == t) & (AuditEvent.entity_id == i)) for t, i in pairs]
    return [row(e) for e in db.execute(select(AuditEvent).where(or_(*conds)).order_by(AuditEvent.id)).scalars()]


def _signatures(db: Session, pairs: list[tuple[str, int]]) -> list[dict]:
    if not pairs:
        return []
    conds = [((Signature.record_type == t) & (Signature.record_id == i)) for t, i in pairs]
    return [row(s) for s in db.execute(select(Signature).where(or_(*conds)).order_by(Signature.id)).scalars()]


def _finish(db: Session, user: User, pack: Pack, manifest: dict, entity_type: str, entity_id: int | None,
            entity_ref: str | None) -> tuple[bytes, str]:
    data = pack.build(manifest)
    digest = hashlib.sha256(data).hexdigest()
    audit.record(db, user, "evidence_pack_generated", entity_type, entity_id, entity_ref=entity_ref,
                 after={"scope": manifest["scope"], "zip_sha256": digest, "files": len(manifest["files"])})
    return data, digest


def case_pack(db: Session, user: User, case_id: int) -> tuple[bytes, str, str]:
    case = db.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "Case not found")
    revs = db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id)
                      .order_by(CaseRevision.revision)).scalars().all()
    links = db.execute(select(CaseSource).where(CaseSource.case_id == case.id).order_by(CaseSource.id)).scalars().all()
    item_ids = [s.intake_item_id for s in links]
    items = [db.get(IntakeItem, i) for i in item_ids]
    exports = db.execute(select(Export).where(Export.case_id == case.id).order_by(Export.id)).scalars().all()
    attempts = [a for e in exports for a in db.execute(select(ImportAttempt).where(ImportAttempt.export_id == e.id)
                                                       .order_by(ImportAttempt.attempt_no)).scalars()]
    dups = db.execute(select(DuplicateCandidate).where(or_(DuplicateCandidate.left_item_id.in_(item_ids),
                                                           DuplicateCandidate.right_item_id.in_(item_ids)))
                      .order_by(DuplicateCandidate.id)).scalars().all() if item_ids else []
    clocks = db.execute(select(ReportingClock).where(ReportingClock.case_id == case.id)
                        .order_by(ReportingClock.id)).scalars().all()
    pairs = ([("case", case.id)] + [("intake_item", i) for i in item_ids] + [("export", e.id) for e in exports]
             + [("duplicate_candidate", d.id) for d in dups])
    pack = Pack()
    pack.add("case.json", _json(row(case)))
    pack.add("revisions.json", _json([row(r) for r in revs]))
    pack.add("sources/links.json", _json([row(s) for s in links]))
    for item in items:
        runs = db.execute(select(ExtractionRun).where(ExtractionRun.intake_item_id == item.id)
                          .order_by(ExtractionRun.id)).scalars().all()
        corrections = db.execute(select(ReceiptCorrection).where(ReceiptCorrection.intake_item_id == item.id)
                                 .order_by(ReceiptCorrection.id)).scalars().all()
        base = f"sources/{item.item_ref}"
        pack.add(f"{base}/item.json", _json(row(item)))
        pack.add(f"{base}/receipt_corrections.json", _json([row(c) for c in corrections]))
        pack.add(f"{base}/extraction_runs.json", _json([row(r) for r in runs]))
    pack.add("clocks.json", _json([row(c) for c in clocks]))
    pack.add("medical_assessments.json", _json([row(a) for a in db.execute(
        select(MedicalAssessment).where(MedicalAssessment.case_id == case.id).order_by(MedicalAssessment.id)).scalars()]))
    pack.add("followup_decisions.json", _json([row(f) for f in db.execute(
        select(FollowupDecision).where(FollowupDecision.case_id == case.id).order_by(FollowupDecision.id)).scalars()]))
    pack.add("signatures.json", _json(_signatures(db, pairs)))
    pack.add("exports.json", _json([row(e, {"xml"}) for e in exports]))
    for e in exports:
        pack.add(f"exports/{e.export_ref}.xml", (e.xml or "").encode("utf-8"))
    pack.add("simulator_import_attempts.json", _json([row(a) for a in attempts]))
    pack.add("duplicate_decisions.json", _json([row(d) for d in dups]))
    pack.add("alerts.json", _json([row(a) for a in db.execute(
        select(Alert).where(or_(Alert.case_id == case.id, Alert.intake_item_id.in_(item_ids or [-1])))
        .order_by(Alert.id)).scalars()]))
    pack.add("audit_events.json", _json(_audit_for(db, pairs)))
    pack.add("audit_chain_verification.json", _json(audit.verify_chain(db)))
    current = [c for c in clocks if c.superseded_at is None]
    pack.add("SUMMARY.json", _json({
        "case_ref": case.case_ref, "status": case.status, "current_revision": case.current_revision,
        "sources": [{"item_ref": i.item_ref, "source_id": i.source_id, "channel": i.channel,
                     "receipt_status": i.receipt_status, "company_received_at": i.company_received_at,
                     "safety_received_at": i.safety_received_at} for i in items],
        "current_clocks": [{"type": c.clock_type, "status": c.status, "day_zero_at": c.day_zero_at,
                            "due_at": c.due_at, "completed_at": c.completed_at} for c in current],
        "export_blockers": cases.export_blockers(db, case),
        "simulated_import_accepted": any(a.status == "accepted" for a in attempts),
    }))
    manifest = {"scope": "case", "case_ref": case.case_ref, "generated_at": utcnow(), "generated_by": user.username,
                "label": LABEL}
    data, digest = _finish(db, user, pack, manifest, "case", case.id, case.case_ref)
    return data, digest, f"{case.case_ref}-evidence-pack.zip"


def inspection_pack(db: Session, user: User) -> tuple[bytes, str, str]:
    now = utcnow()
    pack = Pack()
    pack.add("kpi_metrics.json", _json(work.metrics(db, now)))
    ov = work.overview(db, now)
    pack.add("reconciliation.json", _json(ov["reconciliation"]))
    queue = work.queue(db, now)
    pack.add("at_risk_work.csv", _csv([r for r in queue if r["risk"] in ("overdue", "due_24h", "unknown")]))
    pack.add("configuration_history.json", _json([row(c) for c in db.execute(
        select(ConfigRevision).order_by(ConfigRevision.id)).scalars()]))
    pack.add("active_configuration.json", _json({k: row(active(db, k)) for k in SCHEMAS}))
    pack.add("signature_register.csv", _csv([row(s, {"decision_payload"}) for s in db.execute(
        select(Signature).order_by(Signature.id)).scalars()]))
    clocks = []
    for c in db.execute(select(ReportingClock).order_by(ReportingClock.id)).scalars():
        clocks.append(row(c, {"basis"}) | {"case_ref": db.get(Case, c.case_id).case_ref})
    pack.add("clock_register.csv", _csv(clocks))
    pack.add("alerts.csv", _csv([row(a) for a in db.execute(select(Alert).order_by(Alert.id)).scalars()]))
    excluded = []
    for i in db.execute(select(IntakeItem).where(IntakeItem.status == "excluded").order_by(IntakeItem.id)).scalars():
        sig = db.execute(select(Signature).where(Signature.record_type == "intake_item", Signature.record_id == i.id,
                                                 Signature.meaning == "intake_exclusion")
                         .order_by(Signature.id.desc())).scalars().first()
        excluded.append({"item_ref": i.item_ref, "source_id": i.source_id, "channel": i.channel,
                         "reason": i.disposition_reason, "triaged_at": i.triaged_at,
                         "signed_by": sig.signer_username if sig else None, "signed_at": sig.signed_at if sig else None})
    pack.add("exclusions.csv", _csv(excluded))
    pack.add("quarantine.csv", _csv([row(q, {"raw_record"}) for q in db.execute(
        select(IntakeQuarantine).order_by(IntakeQuarantine.id)).scalars()]))
    runs = {}
    for r in db.execute(select(ExtractionRun)).scalars():
        k = f"{r.mode}|{r.status}|fallback={r.fallback_used}"
        runs[k] = runs.get(k, 0) + 1
    pack.add("extraction_runs_summary.json", _json(runs))
    pack.add("task_timings.csv", _csv([row(t) for t in db.execute(select(TaskTiming).order_by(TaskTiming.id)).scalars()]))
    pack.add("audit_chain_verification.json", _json(audit.verify_chain(db)))
    manifest = {"scope": "inspection", "generated_at": now, "generated_by": user.username, "label": LABEL}
    data, digest = _finish(db, user, pack, manifest, "system", None, "inspection")
    return data, digest, f"inspection-pack-{now:%Y%m%dT%H%M%SZ}.zip"
