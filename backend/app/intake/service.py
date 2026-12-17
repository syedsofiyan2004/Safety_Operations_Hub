"""Batch intake: validated upload, background chunked ingestion with progress, quarantine and recovery.

Upload stores the exact file bytes on the batch (immutable evidence) and queues it. The worker parses the
stored file deterministically and ingests rows in committed chunks, so progress is visible and a crash
resumes from the last committed row. Each row runs in its own savepoint: a row that fails for any reason
is quarantined with its raw text, never dropped and never able to abort the rest of the batch.
"""
import hashlib
import json
import logging
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .. import audit
from ..audit import canonical
from ..clock import utcnow
from ..config import get_settings
from ..models import IntakeBatch, IntakeItem, IntakeQuarantine, IntakeSourceRepeat, ReceiptCorrection, User
from .adapters import ADAPTERS, ParsedRow, _envelope

log = logging.getLogger("soh.intake")
CHUNK_ROWS = 250
ACTIVE_BATCH_STATES = ("queued", "processing")


def parse_receipt(value, now: datetime) -> tuple[str, datetime | None, date | None]:
    """Return (receipt_status, aware UTC instant, calendar date) without inventing missing parts."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "unknown", None, None
    if not isinstance(value, str):
        return "unparseable", None, None
    v = value.strip()
    if len(v) == 10:
        try:
            d = date.fromisoformat(v)
        except ValueError:
            return "unparseable", None, None
        if d > now.date() + timedelta(days=1):
            return "implausible_future", None, None
        return "date_only", None, d
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return "unparseable", None, None
    if dt.tzinfo is None:
        return "ambiguous_offset", None, None
    dt = dt.astimezone(timezone.utc)
    if dt > now + timedelta(minutes=10):
        return "implausible_future", None, None
    return "source_timestamp", dt, None


def temp_ref() -> str:
    return f"TMP-{uuid.uuid4().hex[:24]}"


def storable(text: str) -> str:
    """PostgreSQL text cannot hold NUL or unpaired surrogates; escape them visibly (raw_sha256 keeps the original)."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8").replace("\x00", "\\x00")


def raw_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def parse_rows(adapter: str, data: bytes) -> list[ParsedRow]:
    text = data.decode("utf-8-sig")
    try:
        return ADAPTERS[adapter](text)
    except Exception as exc:  # an adapter defect must not lose the file: keep it visible as one record
        return [ParsedRow(1, text[:4000], None, "unparseable_file", f"Adapter failed ({type(exc).__name__})")]


def enqueue_batch(db: Session, user: User, filename: str, adapter: str, data: bytes) -> IntakeBatch:
    settings = get_settings()
    if adapter not in ADAPTERS:
        raise HTTPException(422, f"Unknown adapter '{adapter}'")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds the configured upload limit")
    if not data.strip():
        raise HTTPException(422, "File is empty")
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "File must be UTF-8 encoded text")
    rows = parse_rows(adapter, data)
    if len(rows) > settings.max_rows_per_batch:
        raise HTTPException(413, "Batch exceeds the configured row limit")
    now = utcnow()
    batch = IntakeBatch(
        batch_ref=temp_ref(), filename=filename[:255], adapter=adapter, file_sha256=hashlib.sha256(data).hexdigest(),
        uploaded_by=user.id, uploaded_at=now, rows_received=len(rows), accepted=0, exact_repeats=0, quarantined=0,
        reconciled=False, status="queued", source_bytes=data, rows_processed=0,
    )
    db.add(batch)
    db.flush()
    batch.batch_ref = f"B-{batch.id:05d}"
    audit.record(db, user, "intake_batch_queued", "intake_batch", batch.id, entity_ref=batch.batch_ref,
                 after={"filename": batch.filename, "adapter": adapter, "sha256": batch.file_sha256,
                        "rows_received": batch.rows_received, "bytes": len(data)})
    return batch


def _quarantine(db: Session, batch_id: int, row_number: int, raw: str, code: str, detail: str,
                now: datetime) -> IntakeQuarantine:
    q = IntakeQuarantine(batch_id=batch_id, row_number=row_number, raw_record=storable(raw), raw_sha256=raw_hash(raw),
                         error_code=code[:64], error_detail=storable(detail), status="open", created_at=now)
    db.add(q)
    db.flush()
    return q


def _new_item(db: Session, user: User, *, batch_id: int, batch_ref: str, row_number: int, env: dict, raw: str,
              checksum: str, now: datetime, recovered_from: int | None = None) -> IntakeItem:
    status, at, d = parse_receipt(env["company_received_at"], now)
    s_status, s_at, _ = parse_receipt(env["safety_received_at"], now)
    item = IntakeItem(
        item_ref=temp_ref(), batch_id=batch_id, row_number=row_number,
        source_id=env["source_id"], channel=env["channel"], language=env["language"] or "und",
        raw_record=raw, narrative=env["narrative"], checksum=checksum,
        original_company_received_raw=(str(env["company_received_at"])[:64] if env["company_received_at"] else None),
        company_received_at=at, company_received_date=d, receipt_status=status,
        receipt_evidence=env["receipt_evidence"], safety_received_at=s_at, ingested_at=now,
        original_safety_received_raw=(str(env["safety_received_at"])[:64] if env["safety_received_at"] else None),
        safety_receipt_status=s_status,
        status="awaiting_screening", screening_reasons=[], urgent=status not in ("source_timestamp", "date_only"),
        extraction_status="pending", version=1, recovered_from_quarantine_id=recovered_from,
    )
    db.add(item)
    db.flush()
    item.item_ref = f"IN-{item.id:06d}"
    after = {"source_id": item.source_id, "channel": item.channel, "language": item.language,
             "receipt_status": status, "company_received_at": at, "batch": batch_ref, "checksum": checksum}
    if recovered_from:
        after["recovered_from_quarantine"] = recovered_from
    audit.record(db, user, "intake_item_created", "intake_item", item.id, entity_ref=item.item_ref, after=after)
    return item


def _ingest_row(db: Session, user: User, batch: IntakeBatch, row: ParsedRow, known: dict[str, IntakeItem],
                now: datetime) -> tuple[str, IntakeItem | None]:
    if row.error_code:
        _quarantine(db, batch.id, row.row_number, row.raw, row.error_code, row.error_detail, now)
        return "quarantined", None
    env = row.envelope
    checksum = hashlib.sha256(canonical(env).encode()).hexdigest()
    existing = known.get(env["source_id"])
    if existing is not None:
        if existing.checksum == checksum:
            db.add(IntakeSourceRepeat(batch_id=batch.id, row_number=row.row_number, source_id=env["source_id"],
                                      original_item_id=existing.id, checksum=checksum, recorded_at=now))
            db.flush()
            return "repeat", None
        _quarantine(db, batch.id, row.row_number, row.raw, "conflicting_source_id",
                    f"Source ID {env['source_id']} already imported as {existing.item_ref} with different content", now)
        return "quarantined", None
    item = _new_item(db, user, batch_id=batch.id, batch_ref=batch.batch_ref, row_number=row.row_number, env=env,
                     raw=row.raw, checksum=checksum, now=now)
    return "accepted", item


def _ingest_rows(db: Session, batch: IntakeBatch, rows: list[ParsedRow]) -> None:
    user = db.get(User, batch.uploaded_by)
    now = utcnow()
    ids = [r.envelope["source_id"] for r in rows if not r.error_code]
    known: dict[str, IntakeItem] = {}
    for i in range(0, len(ids), 1000):
        known.update((it.source_id, it) for it in db.execute(
            select(IntakeItem).where(IntakeItem.source_id.in_(ids[i:i + 1000]))).scalars())
    for row in rows:
        savepoint = db.begin_nested()
        try:
            outcome, item = _ingest_row(db, user, batch, row, known, now)
            savepoint.commit()
        except Exception as exc:
            savepoint.rollback()
            # A rolled-back audit row must not become the cached chain tail.
            db.info.pop("audit_tail", None)
            log.warning("intake row %s of %s failed (%s); quarantined", row.row_number, batch.batch_ref,
                        type(exc).__name__)
            _quarantine(db, batch.id, row.row_number, row.raw, "row_processing_error",
                        f"Row could not be stored ({type(exc).__name__}); kept for review", now)
            outcome, item = "quarantined", None
        if outcome == "accepted":
            known[item.source_id] = item
            batch.accepted += 1
        elif outcome == "repeat":
            batch.exact_repeats += 1
        else:
            batch.quarantined += 1


_parsed_cache: dict[tuple[int, str], list[ParsedRow]] = {}


def _rows_for(db: Session, batch: IntakeBatch) -> list[ParsedRow]:
    key = (batch.id, batch.file_sha256)
    if key not in _parsed_cache:
        _parsed_cache.clear()
        data = db.execute(select(IntakeBatch.source_bytes).where(IntakeBatch.id == batch.id)).scalar_one()
        if data is None or hashlib.sha256(data).hexdigest() != batch.file_sha256:
            raise RuntimeError("stored batch file missing or does not match its recorded hash")
        _parsed_cache[key] = parse_rows(batch.adapter, data)
    return _parsed_cache[key]


def _finalise(db: Session, batch: IntakeBatch) -> None:
    batch.reconciled = batch.rows_received == batch.accepted + batch.exact_repeats + batch.quarantined
    batch.status = "completed"
    batch.completed_at = utcnow()
    _parsed_cache.pop((batch.id, batch.file_sha256), None)
    audit.record(db, None, "intake_batch_imported", "intake_batch", batch.id, entity_ref=batch.batch_ref,
                 after={"filename": batch.filename, "adapter": batch.adapter, "sha256": batch.file_sha256,
                        "rows_received": batch.rows_received, "accepted": batch.accepted,
                        "exact_repeats": batch.exact_repeats, "quarantined": batch.quarantined,
                        "reconciled": batch.reconciled}, system_actor="intake-worker")


def process_chunk(db: Session, batch: IntakeBatch, chunk_rows: int = CHUNK_ROWS) -> int:
    """Ingest the next chunk of a queued/processing batch in the caller's transaction; returns rows handled."""
    if batch.status == "queued":
        batch.status = "processing"
        batch.started_at = utcnow()
        batch.error_code = batch.error_detail = None
    rows = _rows_for(db, batch)
    if len(rows) != batch.rows_received:
        raise RuntimeError("re-parsed row count differs from the count recorded at upload")
    start = batch.rows_processed
    end = min(start + chunk_rows, len(rows))
    _ingest_rows(db, batch, rows[start:end])
    batch.rows_processed = end
    if end >= len(rows):
        _finalise(db, batch)
    return end - start


def _mark_failed(maker: sessionmaker, batch_id: int, exc: Exception) -> None:
    with maker() as db:
        b = db.get(IntakeBatch, batch_id, with_for_update=True)
        b.status = "failed"
        b.error_code = type(exc).__name__[:64]
        b.error_detail = (f"Processing stopped after row {b.rows_processed} of {b.rows_received}; "
                          "remaining rows are not yet imported. Retry resumes from the last committed row.")
        audit.record(db, None, "intake_batch_failed", "intake_batch", b.id, entity_ref=b.batch_ref,
                     after={"rows_processed": b.rows_processed, "rows_received": b.rows_received,
                            "error": b.error_code}, system_actor="intake-worker")
        db.commit()


def run_import_jobs(maker: sessionmaker, budget_seconds: float = 20.0, chunk_rows: int = CHUNK_ROWS) -> int:
    """Background job: process queued batches chunk by chunk, committing after each chunk."""
    deadline = time.monotonic() + budget_seconds
    total = 0
    while time.monotonic() < deadline:
        with maker() as db:
            batch = db.execute(select(IntakeBatch).where(IntakeBatch.status.in_(ACTIVE_BATCH_STATES))
                               .order_by(IntakeBatch.id).limit(1).with_for_update(skip_locked=True)).scalar_one_or_none()
            if batch is None:
                break
            batch_id = batch.id
            try:
                total += process_chunk(db, batch, chunk_rows)
                db.commit()
            except Exception as exc:
                db.rollback()
                log.error("intake batch %s failed: %s", batch_id, type(exc).__name__)
                _parsed_cache.clear()
                _mark_failed(maker, batch_id, exc)
    return total


def import_batch(db: Session, user: User, filename: str, adapter: str, data: bytes) -> IntakeBatch:
    """Queue and fully ingest a batch in the caller's transaction (CLI and scripts)."""
    batch = enqueue_batch(db, user, filename, adapter, data)
    while batch.status != "completed":
        process_chunk(db, batch, chunk_rows=1000)
    return batch


def retry_batch(db: Session, user: User, batch_id: int, reason: str) -> IntakeBatch:
    if len(reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    b = db.get(IntakeBatch, batch_id, with_for_update=True)
    if b is None:
        raise HTTPException(404, "Batch not found")
    if b.status != "failed":
        raise HTTPException(409, f"Only failed batches can be retried (status {b.status})")
    b.status = "queued"
    audit.record(db, user, "intake_batch_retry_requested", "intake_batch", b.id, entity_ref=b.batch_ref,
                 reason=reason, after={"resume_from_row": b.rows_processed, "rows_received": b.rows_received})
    return b


def lock_item(db: Session, item_id: int, expected_version: int) -> IntakeItem:
    item = db.get(IntakeItem, item_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Intake item not found")
    if item.version != expected_version:
        raise HTTPException(409, f"Intake item changed (version {item.version}); reload before acting")
    return item


def correct_receipt(db: Session, user: User, item_id: int, expected_version: int, new_value: str,
                    evidence_reference: str, reason: str) -> IntakeItem:
    if len(reason.strip()) < 10 or len(evidence_reference.strip()) < 3:
        raise HTTPException(422, "Evidence reference and a reason of at least 10 characters are required")
    from ..models import ExtractionRun
    from ..screening import receipt_flags, screen

    item = lock_item(db, item_id, expected_version)
    status, at, _ = parse_receipt(new_value, utcnow())
    if status != "source_timestamp":
        raise HTTPException(422, "Corrected receipt must be a full timestamp with UTC offset, not in the future")
    if item.safety_received_at is not None and at > item.safety_received_at:
        raise HTTPException(422, f"Corrected company receipt {at.isoformat()} is later than the documented Safety "
                                 f"handover {item.safety_received_at.isoformat()}; Safety is part of the company, so "
                                 "company receipt cannot be later. Check the evidence.")
    before = {"receipt_status": item.receipt_status, "company_received_at": item.company_received_at,
              "company_received_date": item.company_received_date}
    db.add(ReceiptCorrection(intake_item_id=item.id, previous_at=item.company_received_at,
                             previous_status=item.receipt_status, new_at=at,
                             evidence_reference=evidence_reference, reason=reason,
                             corrected_by=user.id, corrected_at=utcnow()))
    item.company_received_at = at
    item.company_received_date = None
    item.receipt_status = "corrected"
    run = db.get(ExtractionRun, item.latest_extraction_id) if item.latest_extraction_id else None
    if run is not None:
        item.screening_category, item.screening_reasons, item.urgent = screen(
            item, run.suggestions, run.external_status or run.status, run.fallback_used)
    else:
        item.screening_reasons, item.urgent = receipt_flags(item)
    item.version += 1
    audit.record(db, user, "receipt_corrected", "intake_item", item.id, entity_ref=item.item_ref,
                 reason=reason, before=before,
                 after={"receipt_status": "corrected", "company_received_at": at, "evidence": evidence_reference})
    return item


QUARANTINE_KINDS = {
    "authorised_disposition": "resolved",
    "recover_for_reprocessing": "awaiting_reprocess",
}
OPEN_QUARANTINE = ("open", "awaiting_reprocess")


def _lock_quarantine(db: Session, qid: int) -> IntakeQuarantine:
    q = db.get(IntakeQuarantine, qid, with_for_update=True)
    if q is None:
        raise HTTPException(404, "Quarantine record not found")
    return q


def _evidence_hash(q: IntakeQuarantine) -> str:
    return q.raw_sha256 or hashlib.sha256(q.raw_record.encode("utf-8")).hexdigest()


def resolve_quarantine(db: Session, user: User, qid: int, resolution: str, *,
                       resolution_kind: str, password: str) -> IntakeQuarantine:
    """Leave quarantine only via signed authorised disposition or recovery for reprocessing."""
    from ..signatures import sign

    if resolution_kind not in QUARANTINE_KINDS:
        raise HTTPException(422, "resolution_kind must be authorised_disposition or recover_for_reprocessing")
    if len(resolution.strip()) < 10:
        raise HTTPException(422, "A resolution note of at least 10 characters is required")
    q = _lock_quarantine(db, qid)
    if q.status != "open":
        raise HTTPException(409, "Quarantine record already resolved")
    decision = {
        "resolution_kind": resolution_kind,
        "resolution": resolution.strip(),
        "error_code": q.error_code,
        "batch_id": q.batch_id,
        "row_number": q.row_number,
    }
    sig = sign(db, user, password, "quarantine_disposition", "quarantine", q.id, 1, _evidence_hash(q),
               decision=decision)
    q.status = QUARANTINE_KINDS[resolution_kind]
    q.resolution = resolution.strip()
    q.resolution_kind = resolution_kind
    q.signature_id = sig.id
    q.resolved_by = user.id
    q.resolved_at = utcnow()
    audit.record(db, user, "quarantine_resolved", "quarantine", q.id, reason=resolution,
                 signature_id=sig.id,
                 after={"error_code": q.error_code, "batch_id": q.batch_id, "row": q.row_number,
                        "resolution_kind": resolution_kind, "status": q.status})
    return q


RECOVERY_FIELDS = ("source_id", "channel", "language", "company_received_at", "safety_received_at", "narrative",
                   "synthetic")


def recover_quarantine(db: Session, user: User, qid: int, *, mode: str, reason: str, password: str,
                       record: dict | None = None, item_id: int | None = None,
                       evidence_reference: str | None = None) -> IntakeQuarantine:
    """Bring a quarantined row back into intake as a new item (corrected record) or tie it to an existing item.

    The original quarantined raw text stays immutable; the corrected record is stored as the new item's
    source text with provenance to the quarantine row. Both paths require a re-authenticated signature.
    """
    from ..signatures import sign

    if len(reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    q = _lock_quarantine(db, qid)
    if q.status not in OPEN_QUARANTINE:
        raise HTTPException(409, f"Quarantine record is {q.status}; nothing to recover")
    batch = db.get(IntakeBatch, q.batch_id)
    now = utcnow()

    if mode == "corrected_record":
        if not isinstance(record, dict):
            raise HTTPException(422, "A corrected record object is required")
        unknown = sorted(set(record) - set(RECOVERY_FIELDS))
        if unknown:
            raise HTTPException(422, f"Unsupported fields in corrected record: {', '.join(unknown)}")
        if record.get("synthetic") is not True:
            raise HTTPException(422, "Pilot accepts only records marked synthetic=true")
        raw = json.dumps(record, ensure_ascii=False, sort_keys=True)
        parsed = _envelope(q.row_number, raw, source_id=record.get("source_id"), channel=record.get("channel"),
                           language=record.get("language"), company_received_at=record.get("company_received_at"),
                           safety_received_at=record.get("safety_received_at"), narrative=record.get("narrative"))
        if parsed.error_code:
            raise HTTPException(422, f"Corrected record still invalid: {parsed.error_code} - {parsed.error_detail}")
        env = parsed.envelope
        if env["company_received_at"] and (not evidence_reference or len(evidence_reference.strip()) < 3):
            raise HTTPException(422, "An evidence reference is required for the company receipt time")
        env["receipt_evidence"] = {"kind": "quarantine_recovery", "quarantine_id": q.id,
                                   "reference": (evidence_reference or "").strip()[:500] or None}
        clash = db.execute(select(IntakeItem).where(IntakeItem.source_id == env["source_id"])).scalar_one_or_none()
        if clash is not None:
            raise HTTPException(409, f"Source ID {env['source_id']} already imported as {clash.item_ref}; "
                                     "link the quarantined row to that item instead")
        checksum = hashlib.sha256(canonical(env).encode()).hexdigest()
        decision = {"mode": mode, "reason": reason.strip(), "error_code": q.error_code, "batch_id": q.batch_id,
                    "row_number": q.row_number, "corrected_checksum": checksum, "source_id": env["source_id"],
                    "evidence_reference": env["receipt_evidence"]["reference"]}
        sig = sign(db, user, password, "quarantine_recovery", "quarantine", q.id, 1, _evidence_hash(q),
                   decision=decision)
        item = _new_item(db, user, batch_id=q.batch_id, batch_ref=batch.batch_ref, row_number=q.row_number,
                         env=env, raw=raw, checksum=checksum, now=now, recovered_from=q.id)
    elif mode == "existing_item":
        item = db.get(IntakeItem, item_id) if item_id else None
        if item is None:
            raise HTTPException(422, "An existing intake item is required")
        decision = {"mode": mode, "reason": reason.strip(), "error_code": q.error_code, "batch_id": q.batch_id,
                    "row_number": q.row_number, "item_ref": item.item_ref, "item_checksum": item.checksum}
        sig = sign(db, user, password, "quarantine_recovery", "quarantine", q.id, 1, _evidence_hash(q),
                   decision=decision)
    else:
        raise HTTPException(422, "mode must be corrected_record or existing_item")

    before = {"status": q.status}
    q.status = "reprocessed"
    q.recovered_item_id = item.id
    q.resolution = reason.strip()
    q.resolution_kind = mode
    q.signature_id = sig.id
    q.resolved_by = user.id
    q.resolved_at = now
    q.assignee_id = None
    audit.record(db, user, "quarantine_recovered", "quarantine", q.id, entity_ref=f"Q-{q.id}", reason=reason,
                 signature_id=sig.id, before=before,
                 after={"mode": mode, "item": item.item_ref, "error_code": q.error_code, "batch": batch.batch_ref,
                        "row": q.row_number})
    return q
