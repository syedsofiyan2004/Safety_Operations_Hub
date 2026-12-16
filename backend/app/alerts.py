"""Proactive, deduplicated alerts with acknowledgement and supervisor escalation.

Evaluation is idempotent: each condition has a stable alert key, so repeated evaluation never creates
duplicates. Alerts resolve automatically (audited) when their condition clears; acknowledgement does
not resolve an alert, it only stops escalation for missed acknowledgement.
"""
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from . import audit, clocks, config_control
from .clock import utcnow
from .models import (
    Alert,
    Case,
    CaseRevision,
    Export,
    FollowupDecision,
    ImportAttempt,
    IntakeBatch,
    IntakeItem,
    IntakeQuarantine,
    ReportingClock,
    User,
)

PENDING_ITEM_STATES = ("awaiting_screening", "in_review", "info_requested")
UNOWNED_ESCALATION_HOURS = 24
BATCH_STALL_MINUTES = 30
ROLE_FOR_CASE = {"open": "processor", "verified": "medical_reviewer", "assessed": "supervisor",
                 "released": "processor", "import_accepted": "processor"}


class _Evaluator:
    def __init__(self, db: Session, now: datetime):
        self.db = db
        self.now = now
        self.policy = config_control.active(db, "alert_policy").content
        self.rules = config_control.active(db, "clock_rules").content
        self.existing = {a.alert_key: a for a in db.execute(select(Alert)).scalars()}
        self.active_keys: set[str] = set()
        self.created = 0
        self.escalated = 0

    def ensure(self, key, kind, severity, message, role, *, case_id=None, item_id=None, due_at=None,
               assignee_id=None) -> Alert:
        self.active_keys.add(key)
        a = self.existing.get(key)
        if a is not None and a.assignee_id != assignee_id:
            a.assignee_id = assignee_id  # alerts follow the current owner of the work
        if a is None:
            a = Alert(alert_key=key, kind=kind, severity=severity, case_id=case_id, intake_item_id=item_id,
                      message=message, due_at=due_at, generated_at=self.now, responsible_role=role, status="open",
                      assignee_id=assignee_id)
            self.db.add(a)
            self.db.flush()
            self.existing[key] = a
            self.created += 1
            audit.record(self.db, None, "alert_generated", "alert", a.id, entity_ref=key,
                         after={"kind": kind, "severity": severity, "role": role, "due_at": due_at},
                         system_actor="alert-engine")
            return a
        if a.status == "resolved":
            # Condition recurred after clearing — reopen rather than staying invisible.
            a.status = "open"
            a.resolved_at = None
            a.acknowledged_by = None
            a.acknowledged_at = None
            a.ack_note = None
            a.escalated_at = None
            a.escalation_reason = None
            a.generated_at = self.now
            a.message = message
            a.severity = severity
            a.due_at = due_at
            a.responsible_role = role
            a.case_id = case_id
            a.intake_item_id = item_id
            self.created += 1
            audit.record(self.db, None, "alert_reopened", "alert", a.id, entity_ref=key,
                         after={"kind": kind, "severity": severity, "role": role, "due_at": due_at},
                         system_actor="alert-engine")
        else:
            # Keep message/due current while the condition remains active.
            a.message = message
            if due_at is not None:
                a.due_at = due_at
        return a

    def maybe_escalate(self, a: Alert, due_at: datetime | None, *, owned: bool | None = None) -> None:
        if a.escalated_at is not None or a.status == "resolved":
            return
        reason = None
        if due_at is not None and self.now >= due_at - timedelta(hours=self.policy["escalate_before_due_hours"]):
            reason = f"within {self.policy['escalate_before_due_hours']}h of due time"
        elif owned is False and due_at is not None and self.now >= due_at - timedelta(hours=UNOWNED_ESCALATION_HOURS):
            reason = f"no named owner within {UNOWNED_ESCALATION_HOURS}h of due time"
        elif a.status == "open" and self.now - a.generated_at >= timedelta(
                hours=self.policy["escalate_unacknowledged_after_hours"]):
            reason = f"not acknowledged within {self.policy['escalate_unacknowledged_after_hours']}h"
        if reason:
            a.escalated_at = self.now
            a.escalation_reason = reason
            a.responsible_role = "supervisor"
            if a.status == "acknowledged":
                a.status = "open"  # escalated alerts need supervisor acknowledgement
            self.escalated += 1
            audit.record(self.db, None, "alert_escalated", "alert", a.id, entity_ref=a.alert_key, reason=reason,
                         system_actor="alert-engine")

    def clocks(self) -> None:
        rows = self.db.execute(select(ReportingClock, Case).join(Case, Case.id == ReportingClock.case_id).where(
            ReportingClock.superseded_at.is_(None), ReportingClock.completed_at.is_(None))).all()
        for clk, case in rows:
            base = f"clock:{case.id}:{clk.clock_type}:{clk.source_intake_item_id or 0}"
            role = ROLE_FOR_CASE.get(case.status, "processor")
            label = f"{case.case_ref} {clk.clock_type} clock"
            owner = case.assignee_id
            if clk.status == "unknown_start":
                a = self.ensure(f"{base}:unknown", "unknown_day_zero", "critical",
                                f"{label}: company receipt unknown/ambiguous - establish day zero now", "processor",
                                case_id=case.id, assignee_id=owner)
                self.maybe_escalate(a, None)
                continue
            if clk.status not in ("provisional", "verified") or clk.due_at is None:
                continue
            tag = f"{base}:{clk.due_date.isoformat()}"
            for h in sorted(self.policy["prebreach_hours"], reverse=True):
                if self.now >= clk.due_at - timedelta(hours=h):
                    a = self.ensure(f"{tag}:pre{h}", f"prebreach_{h}h", "high" if h <= 24 else "warning",
                                    f"{label} ({clk.status}) due {clk.due_date.isoformat()} - within {h}h", role,
                                    case_id=case.id, due_at=clk.due_at, assignee_id=owner)
                    self.maybe_escalate(a, clk.due_at, owned=owner is not None)
            if self.now >= clk.due_at:
                a = self.ensure(f"{tag}:overdue", "overdue", "critical",
                                f"{label} ({clk.status}) OVERDUE since {clk.due_date.isoformat()}", "supervisor",
                                case_id=case.id, due_at=clk.due_at, assignee_id=owner)
                self.maybe_escalate(a, clk.due_at)

    def intake(self) -> None:
        items = self.db.execute(select(IntakeItem).where(IntakeItem.status.in_(PENDING_ITEM_STATES))).scalars()
        for item in items:
            due = clocks.triage_due(item, self.rules)
            owner = item.assignee_id
            if due is None:
                a = self.ensure(f"intake:{item.id}:unknown_receipt", "unknown_receipt", "critical",
                                f"{item.item_ref} ({item.source_id}): company receipt {item.receipt_status} - verify urgently",
                                "processor", item_id=item.id, assignee_id=owner)
                self.maybe_escalate(a, None)
                continue
            if self.now >= due - timedelta(hours=self.policy["triage_prebreach_hours"]):
                a = self.ensure(f"intake:{item.id}:triage_pre", "triage_prebreach", "high",
                                f"{item.item_ref}: internal triage target {self.rules['triage_target_hours']}h from company receipt approaching",
                                "processor", item_id=item.id, due_at=due, assignee_id=owner)
                self.maybe_escalate(a, due, owned=owner is not None)
            if self.now >= due:
                a = self.ensure(f"intake:{item.id}:triage_overdue", "triage_overdue", "critical",
                                f"{item.item_ref}: internal triage target exceeded", "supervisor", item_id=item.id,
                                due_at=due, assignee_id=owner)
                self.maybe_escalate(a, due)

    def imports(self) -> None:
        exports = self.db.execute(select(Export).where(Export.status == "released")).scalars()
        for exp in exports:
            atts = self.db.execute(select(ImportAttempt).where(ImportAttempt.export_id == exp.id)
                                   .order_by(ImportAttempt.attempt_no)).scalars().all()
            if not atts or any(a.status == "accepted" for a in atts):
                continue
            last = atts[-1]
            done = [x for x in atts if x.status in ("rejected", "error", "cancelled")]
            owner = self.db.get(Case, exp.case_id).assignee_id
            failed = done[-1] if done and done[-1].status != "cancelled" else None
            if failed is not None and (last is failed or last.auto_retry):
                retry = (f"; automatic retry {last.attempt_no} scheduled {last.not_before:%H:%M} UTC"
                         if last is not failed and last.not_before else "")
                a = self.ensure(f"import:{exp.id}:failed", "import_failed", "high",
                                f"{exp.export_ref} simulated import attempt {failed.attempt_no} {failed.status}"
                                f" - case remains outstanding{retry}",
                                "processor", case_id=exp.case_id, assignee_id=owner,
                                due_at=(failed.completed_at or failed.requested_at) + timedelta(
                                    hours=self.policy.get("import_retry_target_hours", 4)))
                self.maybe_escalate(a, a.due_at)
            elif last.status in ("queued", "sending"):
                waiting_since = last.not_before or last.requested_at
                if self.now - waiting_since < timedelta(minutes=10):
                    continue
                a = self.ensure(f"import:{exp.id}:queued", "import_queued", "warning",
                                f"{exp.export_ref} simulated import attempt {last.attempt_no} still {last.status}"
                                + (" (automatic retry)" if last.auto_retry else ""),
                                "processor", case_id=exp.case_id, assignee_id=owner)
                self.maybe_escalate(a, None)

    def batches(self) -> None:
        for b in self.db.execute(select(IntakeBatch).where(or_(
                IntakeBatch.status.in_(("queued", "processing", "failed")),
                and_(IntakeBatch.status == "completed", IntakeBatch.reconciled.is_(False))))).scalars():
            if b.status == "failed":
                a = self.ensure(f"batch:{b.id}:failed", "intake_batch_failed", "critical",
                                f"Batch {b.batch_ref} ({b.filename}) stopped after {b.rows_processed}/{b.rows_received} "
                                "rows - retry the import; remaining rows are not yet in intake", "supervisor")
                self.maybe_escalate(a, None)
            elif b.status == "completed":
                a = self.ensure(f"batch:{b.id}:unreconciled", "intake_batch_unreconciled", "critical",
                                f"Batch {b.batch_ref} does not reconcile: {b.rows_received} received vs "
                                f"{b.accepted + b.exact_repeats + b.quarantined} accounted for", "supervisor")
                self.maybe_escalate(a, None)
            elif self.now - b.uploaded_at >= timedelta(minutes=BATCH_STALL_MINUTES):
                a = self.ensure(f"batch:{b.id}:stalled", "intake_batch_stalled", "high",
                                f"Batch {b.batch_ref} still {b.status} after {BATCH_STALL_MINUTES} min "
                                f"({b.rows_processed}/{b.rows_received} rows)", "supervisor")
                self.maybe_escalate(a, None)

    def incomplete_cases(self) -> None:
        """Cases with unfinished safety obligations stay visible even after a prior simulated ACK."""
        for case in self.db.execute(select(Case)).scalars():
            incomplete = list(self.db.execute(select(ReportingClock).where(
                ReportingClock.case_id == case.id, ReportingClock.superseded_at.is_(None),
                ReportingClock.completed_at.is_(None))).scalars())
            crev = self.db.execute(select(CaseRevision).where(
                CaseRevision.case_id == case.id,
                CaseRevision.revision == case.current_revision)).scalar_one_or_none()
            pending_fu = []
            if crev is not None:
                pending_fu = [i for i in crev.data.get("followups", []) if not self.db.execute(
                    select(FollowupDecision.id).where(FollowupDecision.case_id == case.id,
                                                      FollowupDecision.intake_item_id == i)).first()]
            # Normal open/verified cases are already on the work queue via clocks/intake alerts.
            # Flag cases that look "done" or export-ready while obligations remain.
            stuck = bool(pending_fu) or (case.status == "import_accepted" and bool(incomplete))
            if not stuck:
                continue
            a = self.ensure(
                f"case:{case.id}:incomplete", "incomplete_case", "high",
                f"{case.case_ref}: active safety obligation remains "
                f"({len(incomplete)} open clock(s), {len(pending_fu)} pending follow-up decision(s))",
                "medical_reviewer" if pending_fu else ROLE_FOR_CASE.get(case.status, "processor"), case_id=case.id,
                assignee_id=case.assignee_id)
            due_clocks = [c for c in incomplete if c.due_at is not None]
            lead = min(due_clocks, key=lambda c: c.due_at) if due_clocks else None
            self.maybe_escalate(a, lead.due_at if lead else None)

    def quarantine(self) -> None:
        for q in self.db.execute(select(IntakeQuarantine).where(
                IntakeQuarantine.status.in_(("open", "awaiting_reprocess")))).scalars():
            a = self.ensure(f"quarantine:{q.id}", "quarantine_open", "high",
                            f"Quarantined row {q.row_number} in batch {q.batch_id}: {q.error_code} "
                            f"({q.status}) - signed disposition or recovery required",
                            "processor", assignee_id=q.assignee_id)
            self.maybe_escalate(a, None)

    def resolve_cleared(self) -> int:
        n = 0
        for key, a in self.existing.items():
            if a.status != "resolved" and key not in self.active_keys:
                a.status = "resolved"
                a.resolved_at = self.now
                n += 1
                audit.record(self.db, None, "alert_resolved", "alert", a.id, entity_ref=key,
                             reason="condition cleared", system_actor="alert-engine")
        return n


def evaluate(db: Session, now: datetime | None = None) -> dict:
    ev = _Evaluator(db, now or utcnow())
    ev.clocks()
    ev.intake()
    ev.imports()
    ev.incomplete_cases()
    ev.quarantine()
    ev.batches()
    resolved = ev.resolve_cleared()
    return {"evaluated_at": ev.now, "created": ev.created, "escalated": ev.escalated, "resolved": resolved}


def acknowledge(db: Session, user: User, alert_id: int, note: str) -> Alert:
    a = db.get(Alert, alert_id, with_for_update=True)
    if a is None:
        raise HTTPException(404, "Alert not found")
    if a.status != "open":
        raise HTTPException(409, f"Alert is {a.status}")
    if a.responsible_role == "supervisor" and user.role != "supervisor":
        raise HTTPException(403, "Escalated or overdue alerts must be acknowledged by a supervisor")
    if len(note.strip()) < 5:
        raise HTTPException(422, "An acknowledgement note is required")
    a.status = "acknowledged"
    a.acknowledged_by = user.id
    a.acknowledged_at = utcnow()
    a.ack_note = note
    audit.record(db, user, "alert_acknowledged", "alert", a.id, entity_ref=a.alert_key, reason=note)
    return a
