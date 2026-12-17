from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

TS = DateTime(timezone=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    password_hash: Mapped[str] = mapped_column(String(256))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TS)


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    csrf_hash: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class IntakeBatch(Base):
    __tablename__ = "intake_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_ref: Mapped[str] = mapped_column(String(32), unique=True)
    filename: Mapped[str] = mapped_column(String(255))
    adapter: Mapped[str] = mapped_column(String(64))
    file_sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(TS)
    rows_received: Mapped[int] = mapped_column(Integer)
    accepted: Mapped[int] = mapped_column(Integer)
    exact_repeats: Mapped[int] = mapped_column(Integer)
    quarantined: Mapped[int] = mapped_column(Integer)
    reconciled: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16), default="completed")
    source_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    rows_processed: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeItem(Base):
    __tablename__ = "intake_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_ref: Mapped[str] = mapped_column(String(32), unique=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("intake_batches.id"))
    row_number: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[str] = mapped_column(String(128), unique=True)
    channel: Mapped[str] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(8))
    raw_record: Mapped[str] = mapped_column(Text)
    narrative: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    original_company_received_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    company_received_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    company_received_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    receipt_status: Mapped[str] = mapped_column(String(32))
    receipt_evidence: Mapped[Any] = mapped_column(JSONB, nullable=True)
    safety_received_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    original_safety_received_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    safety_receipt_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String(32))
    screening_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    screening_reasons: Mapped[Any] = mapped_column(JSONB, default=list)
    urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    extraction_status: Mapped[str] = mapped_column(String(32))
    extraction_claimed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    latest_extraction_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_patient: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    match_product: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    match_reporter: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"), nullable=True)
    disposition: Mapped[str | None] = mapped_column(String(32), nullable=True)
    disposition_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    triaged_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    triaged_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    recovered_from_quarantine_id: Mapped[int | None] = mapped_column(ForeignKey("intake_quarantine.id"),
                                                                     nullable=True)


class IntakeQuarantine(Base):
    __tablename__ = "intake_quarantine"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("intake_batches.id"))
    row_number: Mapped[int] = mapped_column(Integer)
    raw_record: Mapped[str] = mapped_column(Text)
    error_code: Mapped[str] = mapped_column(String(64))
    error_detail: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"), nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS)
    raw_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recovered_item_id: Mapped[int | None] = mapped_column(ForeignKey("intake_items.id"), nullable=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class IntakeSourceRepeat(Base):
    __tablename__ = "intake_source_repeats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("intake_batches.id"))
    row_number: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[str] = mapped_column(String(128))
    original_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    checksum: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(TS)


class ReceiptCorrection(Base):
    __tablename__ = "receipt_corrections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intake_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    previous_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    previous_status: Mapped[str] = mapped_column(String(32))
    new_at: Mapped[datetime] = mapped_column(TS)
    evidence_reference: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    corrected_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    corrected_at: Mapped[datetime] = mapped_column(TS)


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intake_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    mode: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    development_only: Mapped[bool] = mapped_column(Boolean)
    config_revision_id: Mapped[int | None] = mapped_column(ForeignKey("config_revisions.id"), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    schema_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outbound_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outbound_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suggestions: Mapped[Any] = mapped_column(JSONB, nullable=True)
    external_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False)
    agreement: Mapped[Any] = mapped_column(JSONB, nullable=True)


class TaskTiming(Base):
    __tablename__ = "task_timings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    intake_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    task_type: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16))
    assignment_basis: Mapped[str] = mapped_column(String(64))
    extraction_run_id: Mapped[int | None] = mapped_column(ForeignKey("extraction_runs.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    wall_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    corrections: Mapped[Any] = mapped_column(JSONB, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Case(Base):
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_ref: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(32))
    current_revision: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class CaseRevision(Base):
    __tablename__ = "case_revisions"
    __table_args__ = (UniqueConstraint("case_id", "revision"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    revision: Mapped[int] = mapped_column(Integer)
    data: Mapped[Any] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    change_reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS)


class CaseSource(Base):
    __tablename__ = "case_sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    intake_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"), unique=True)
    link_type: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    linked_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    linked_at: Mapped[datetime] = mapped_column(TS)
    case_revision: Mapped[int] = mapped_column(Integer)


class MedicalAssessment(Base):
    __tablename__ = "medical_assessments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    case_revision: Mapped[int] = mapped_column(Integer)
    seriousness: Mapped[str] = mapped_column(String(32))
    seriousness_criteria: Mapped[Any] = mapped_column(JSONB, default=list)
    expectedness: Mapped[str] = mapped_column(String(32))
    causality: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text)
    assessed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    assessed_at: Mapped[datetime] = mapped_column(TS)
    signature_id: Mapped[int] = mapped_column(ForeignKey("signatures.id"))


class FollowupDecision(Base):
    __tablename__ = "followup_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    intake_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    case_revision: Mapped[int] = mapped_column(Integer)
    changes_seriousness: Mapped[bool] = mapped_column(Boolean)
    rationale: Mapped[str] = mapped_column(Text)
    assessment_snapshot: Mapped[Any] = mapped_column(JSONB, nullable=True)
    receipt_snapshot: Mapped[Any] = mapped_column(JSONB, nullable=True)
    rule_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_revision_id: Mapped[int | None] = mapped_column(ForeignKey("config_revisions.id"), nullable=True)
    decided_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime] = mapped_column(TS)
    signature_id: Mapped[int] = mapped_column(ForeignKey("signatures.id"))


class ReportingClock(Base):
    __tablename__ = "reporting_clocks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    clock_type: Mapped[str] = mapped_column(String(16))
    source_intake_item_id: Mapped[int | None] = mapped_column(ForeignKey("intake_items.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    day_zero_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    day_zero_local_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    rule_version: Mapped[str] = mapped_column(String(64))
    config_revision_id: Mapped[int | None] = mapped_column(ForeignKey("config_revisions.id"), nullable=True)
    basis: Mapped[Any] = mapped_column(JSONB)
    case_revision: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(TS)
    superseded_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    completion_basis: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_key: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(16))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("cases.id"), nullable=True)
    intake_item_id: Mapped[int | None] = mapped_column(ForeignKey("intake_items.id"), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(TS)
    responsible_role: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    acknowledged_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class DuplicateCandidate(Base):
    __tablename__ = "duplicate_candidates"
    __table_args__ = (UniqueConstraint("left_item_id", "right_item_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    left_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    right_item_id: Mapped[int] = mapped_column(ForeignKey("intake_items.id"))
    score: Mapped[float] = mapped_column(Float)
    features: Mapped[Any] = mapped_column(JSONB)
    algorithm_version: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS)


class Export(Base):
    __tablename__ = "exports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    export_ref: Mapped[str] = mapped_column(String(32), unique=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    case_revision: Mapped[int] = mapped_column(Integer)
    contract: Mapped[str] = mapped_column(String(64))
    xml: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    validation_status: Mapped[str] = mapped_column(String(32))
    validation_errors: Mapped[Any] = mapped_column(JSONB, default=list)
    covered_clocks: Mapped[Any] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(TS)
    release_signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"), nullable=True)


class ImportAttempt(Base):
    __tablename__ = "import_attempts"
    __table_args__ = (UniqueConstraint("export_id", "attempt_no"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    export_id: Mapped[int] = mapped_column(ForeignKey("exports.id"))
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    simulator_ack_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    simulator_response: Mapped[Any] = mapped_column(JSONB, nullable=True)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    sent_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    not_before: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    auto_retry: Mapped[bool] = mapped_column(Boolean, default=False)
    payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Signature(Base):
    __tablename__ = "signatures"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    signer_username: Mapped[str] = mapped_column(String(64))
    signer_name: Mapped[str] = mapped_column(String(128))
    meaning: Mapped[str] = mapped_column(String(64))
    record_type: Mapped[str] = mapped_column(String(32))
    record_id: Mapped[int] = mapped_column(Integer)
    record_revision: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    decision_payload: Mapped[Any] = mapped_column(JSONB, nullable=True)
    method: Mapped[str] = mapped_column(String(32))
    signed_at: Mapped[datetime] = mapped_column(TS)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(TS)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_username: Mapped[str] = mapped_column(String(64))
    actor_role: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entity_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    before: Mapped[Any] = mapped_column(JSONB, nullable=True)
    after: Mapped[Any] = mapped_column(JSONB, nullable=True)
    signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"), nullable=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class ConfigRevision(Base):
    __tablename__ = "config_revisions"
    __table_args__ = (UniqueConstraint("config_key", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    config_key: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[Any] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    rationale: Mapped[str] = mapped_column(Text)
    proposed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    proposed_at: Mapped[datetime] = mapped_column(TS)
    test_status: Mapped[str] = mapped_column(String(16))
    test_report: Mapped[Any] = mapped_column(JSONB, nullable=True)
    tested_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    approval_signature_id: Mapped[int | None] = mapped_column(ForeignKey("signatures.id"), nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
