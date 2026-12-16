import hashlib
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..audit import canonical
from ..clock import utcnow
from ..config import get_settings
from ..models import IntakeBatch, IntakeItem, IntakeQuarantine, IntakeSourceRepeat, ReceiptCorrection, User
from .adapters import ADAPTERS


def parse_receipt(value, now: datetime) -> tuple[str, datetime | None, date | None]:
    """Return (receipt_status, aware UTC instant, calendar date) without inventing missing parts."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "unknown", None, None
    if not isinstance(value, str):
        return "unparseable", None, None
    v = value.strip()
    if len(v) == 10:
        try:
            return "date_only", None, date.fromisoformat(v)
        except ValueError:
            return "unparseable", None, None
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


def import_batch(db: Session, user: User, filename: str, adapter: str, data: bytes) -> IntakeBatch:
    settings = get_settings()
    if adapter not in ADAPTERS:
        raise HTTPException(422, f"Unknown adapter '{adapter}'")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds the configured upload limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "File must be UTF-8 encoded text")
    rows = ADAPTERS[adapter](text)
    if len(rows) > settings.max_rows_per_batch:
        raise HTTPException(413, "Batch exceeds the configured row limit")

    now = utcnow()
    batch = IntakeBatch(
        batch_ref=temp_ref(), filename=filename[:255], adapter=adapter,
        file_sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user.id, uploaded_at=now,
        rows_received=len(rows), accepted=0, exact_repeats=0, quarantined=0, reconciled=False,
    )
    db.add(batch)
    db.flush()
    batch.batch_ref = f"B-{batch.id:05d}"

    ids = [r.envelope["source_id"] for r in rows if not r.error_code]
    known: dict[str, IntakeItem] = {}
    for i in range(0, len(ids), 1000):
        known.update((it.source_id, it) for it in db.execute(
            select(IntakeItem).where(IntakeItem.source_id.in_(ids[i:i + 1000]))).scalars())

    for row in rows:
        if row.error_code:
            db.add(IntakeQuarantine(batch_id=batch.id, row_number=row.row_number, raw_record=row.raw,
                                    error_code=row.error_code, error_detail=row.error_detail, status="open",
                                    created_at=now))
            batch.quarantined += 1
            continue
        env = row.envelope
        checksum = hashlib.sha256(canonical(env).encode()).hexdigest()
        existing = known.get(env["source_id"])
        if existing is not None:
            if existing.checksum == checksum:
                db.add(IntakeSourceRepeat(batch_id=batch.id, row_number=row.row_number, source_id=env["source_id"],
                                          original_item_id=existing.id, checksum=checksum, recorded_at=now))
                batch.exact_repeats += 1
            else:
                db.add(IntakeQuarantine(
                    batch_id=batch.id, row_number=row.row_number, raw_record=row.raw,
                    error_code="conflicting_source_id",
                    error_detail=f"Source ID {env['source_id']} already imported as {existing.item_ref} with different content",
                    status="open", created_at=now))
                batch.quarantined += 1
            continue
        status, at, d = parse_receipt(env["company_received_at"], now)
        s_status, s_at, _ = parse_receipt(env["safety_received_at"], now)
        item = IntakeItem(
            item_ref=temp_ref(), batch_id=batch.id, row_number=row.row_number,
            source_id=env["source_id"], channel=env["channel"], language=env["language"] or "und",
            raw_record=row.raw, narrative=env["narrative"], checksum=checksum,
            original_company_received_raw=(str(env["company_received_at"])[:64] if env["company_received_at"] else None),
            company_received_at=at, company_received_date=d, receipt_status=status,
            receipt_evidence=env["receipt_evidence"], safety_received_at=s_at, ingested_at=now,
            status="awaiting_screening", screening_reasons=[], urgent=status not in ("source_timestamp", "date_only"),
            extraction_status="pending", version=1,
        )
        db.add(item)
        db.flush()
        known[item.source_id] = item
        item.item_ref = f"IN-{item.id:06d}"
        audit.record(db, user, "intake_item_created", "intake_item", item.id, entity_ref=item.item_ref,
                     after={"source_id": item.source_id, "channel": item.channel, "language": item.language,
                            "receipt_status": status, "company_received_at": at, "batch": batch.batch_ref,
                            "checksum": checksum})
        batch.accepted += 1

    batch.reconciled = batch.rows_received == batch.accepted + batch.exact_repeats + batch.quarantined
    audit.record(db, user, "intake_batch_imported", "intake_batch", batch.id, entity_ref=batch.batch_ref,
                 after={"filename": batch.filename, "adapter": adapter, "sha256": batch.file_sha256,
                        "rows_received": batch.rows_received, "accepted": batch.accepted,
                        "exact_repeats": batch.exact_repeats, "quarantined": batch.quarantined,
                        "reconciled": batch.reconciled})
    return batch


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
    item = lock_item(db, item_id, expected_version)
    status, at, _ = parse_receipt(new_value, utcnow())
    if status != "source_timestamp":
        raise HTTPException(422, "Corrected receipt must be a full timestamp with UTC offset, not in the future")
    before = {"receipt_status": item.receipt_status, "company_received_at": item.company_received_at,
              "company_received_date": item.company_received_date}
    db.add(ReceiptCorrection(intake_item_id=item.id, previous_at=item.company_received_at,
                             previous_status=item.receipt_status, new_at=at,
                             evidence_reference=evidence_reference, reason=reason,
                             corrected_by=user.id, corrected_at=utcnow()))
    item.company_received_at = at
    item.company_received_date = None
    item.receipt_status = "corrected"
    item.urgent = False
    item.version += 1
    audit.record(db, user, "receipt_corrected", "intake_item", item.id, entity_ref=item.item_ref,
                 reason=reason, before=before,
                 after={"receipt_status": "corrected", "company_received_at": at, "evidence": evidence_reference})
    return item


QUARANTINE_KINDS = {
    "authorised_disposition": "resolved",
    "recover_for_reprocessing": "awaiting_reprocess",
}


def resolve_quarantine(db: Session, user: User, qid: int, resolution: str, *,
                       resolution_kind: str, password: str) -> IntakeQuarantine:
    """Leave quarantine only via signed authorised disposition or recovery for reprocessing."""
    from ..signatures import sign

    if resolution_kind not in QUARANTINE_KINDS:
        raise HTTPException(422, "resolution_kind must be authorised_disposition or recover_for_reprocessing")
    if len(resolution.strip()) < 10:
        raise HTTPException(422, "A resolution note of at least 10 characters is required")
    q = db.get(IntakeQuarantine, qid, with_for_update=True)
    if q is None:
        raise HTTPException(404, "Quarantine record not found")
    if q.status != "open":
        raise HTTPException(409, "Quarantine record already resolved")
    decision = {
        "resolution_kind": resolution_kind,
        "resolution": resolution.strip(),
        "error_code": q.error_code,
        "batch_id": q.batch_id,
        "row_number": q.row_number,
    }
    # Bind to an evidence fingerprint of the immutable quarantined raw record.
    import hashlib
    evidence_hash = hashlib.sha256(q.raw_record.encode("utf-8")).hexdigest()
    sig = sign(db, user, password, "quarantine_disposition", "quarantine", q.id, 1, evidence_hash,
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
