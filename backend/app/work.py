"""Prioritised at-risk work queue, operations counters and target measurements (all from live data)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clocks, config_control
from .alerts import PENDING_ITEM_STATES, ROLE_FOR_CASE
from .clock import utcnow
from .models import (
    Alert,
    Case,
    CaseRevision,
    DuplicateCandidate,
    Export,
    FollowupDecision,
    ImportAttempt,
    IntakeBatch,
    IntakeItem,
    IntakeQuarantine,
    ReportingClock,
    Signature,
    User,
)

RISK_RANK = {"unknown": 0, "overdue": 1, "due_24h": 2, "due_72h": 3, "on_track": 4, "awaiting_criteria": 5,
             "no_pilot_deadline": 6}


def risk_band(due: datetime | None, now: datetime, unknown: bool = False) -> str:
    if unknown:
        return "unknown"
    if due is None:
        return "no_pilot_deadline"
    if due <= now:
        return "overdue"
    if due - now <= timedelta(hours=24):
        return "due_24h"
    if due - now <= timedelta(hours=72):
        return "due_72h"
    return "on_track"


def _case_next_action(db: Session, case: Case, clk: ReportingClock | None) -> str:
    if clk is not None and clk.status == "unknown_start":
        return "Establish company receipt (day zero unknown)"
    if clk is not None and clk.status == "awaiting_criteria":
        return "Obtain missing minimum criteria"
    rev = db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id,
                                                CaseRevision.revision == case.current_revision)).scalar_one()
    pending_fu = [i for i in rev.data.get("followups", []) if not db.execute(
        select(FollowupDecision.id).where(FollowupDecision.case_id == case.id,
                                          FollowupDecision.intake_item_id == i)).first()]
    if pending_fu:
        return "Medical decision: does follow-up change seriousness?"
    if case.status == "open":
        return "Verify case revision (processor signature)"
    if case.status == "verified":
        return "Medical assessment (medical reviewer)"
    if case.status == "assessed":
        exp = db.execute(select(Export).where(Export.case_id == case.id, Export.case_revision == case.current_revision,
                                              Export.status == "validated")).scalars().first()
        return "Release export (supervisor signature)" if exp else "Generate reviewed export"
    if case.status == "released":
        exp = db.execute(select(Export).where(Export.case_id == case.id, Export.status == "released")
                         .order_by(Export.id.desc())).scalars().first()
        last = db.execute(select(ImportAttempt).where(ImportAttempt.export_id == exp.id)
                          .order_by(ImportAttempt.attempt_no.desc())).scalars().first() if exp else None
        if last is None:
            return "Submit to SafetyOne simulator"
        if last.status in ("rejected", "error"):
            return f"Simulated import {last.status}: correct and retry"
        return "Awaiting simulator response"
    return "Monitor"


def _case_action_role(case: Case, pending_fu: list) -> str:
    if pending_fu:
        return "medical_reviewer"
    return ROLE_FOR_CASE.get(case.status, "processor")


def queue(db: Session, now: datetime | None = None) -> list[dict]:
    now = now or utcnow()
    rules = config_control.active(db, "clock_rules").content
    users = {u.id: u.display_name for u in db.execute(select(User)).scalars()}
    rows: list[dict] = []
    for item in db.execute(select(IntakeItem).where(IntakeItem.status.in_(PENDING_ITEM_STATES))).scalars():
        due = clocks.triage_due(item, rules)
        rows.append({
            "kind": "intake", "id": item.id, "ref": item.item_ref, "source_id": item.source_id,
            "channel": item.channel, "language": item.language,
            "stage": item.screening_category or item.status, "status": item.status,
            "receipt": item.company_received_at or item.company_received_date, "receipt_status": item.receipt_status,
            "due_at": due, "due_kind": (f"internal triage target ({rules['triage_target_hours']}h from earliest "
                                        "documented company receipt)"),
            "risk": risk_band(due, now, unknown=due is None), "urgent": item.urgent,
            "next_action": "Verify receipt evidence and triage" if due is None else "Triage: verify criteria and disposition",
            "action_role": "processor",
            "assignee_id": item.assignee_id, "owner": users.get(item.assignee_id), "assigned_at": item.assigned_at,
        })
    for case in db.execute(select(Case)).scalars():
        clks = list(db.execute(select(ReportingClock).where(ReportingClock.case_id == case.id,
                                                            ReportingClock.superseded_at.is_(None),
                                                            ReportingClock.completed_at.is_(None))).scalars())
        rev = db.execute(select(CaseRevision).where(CaseRevision.case_id == case.id,
                                                    CaseRevision.revision == case.current_revision)).scalar_one()
        pending_fu = [i for i in rev.data.get("followups", []) if not db.execute(
            select(FollowupDecision.id).where(FollowupDecision.case_id == case.id,
                                              FollowupDecision.intake_item_id == i)).first()]
        # Fully closed cases with no remaining obligation leave the active queue.
        if case.status == "import_accepted" and not clks and not pending_fu:
            continue
        initial = next((c for c in clks if c.clock_type == "initial"), None)
        unknown = any(c.status == "unknown_start" for c in clks)
        dues = [c for c in clks if c.due_at is not None]
        lead = min(dues, key=lambda c: c.due_at) if dues else initial
        if unknown:
            risk = "unknown"
        elif lead is not None and lead.status == "awaiting_criteria":
            risk = "awaiting_criteria"
        else:
            risk = risk_band(lead.due_at if lead else None, now)
        rows.append({
            "kind": "case", "id": case.id, "ref": case.case_ref, "source_id": None, "channel": None,
            "language": None, "stage": case.status, "status": case.status,
            "receipt": initial.day_zero_at or initial.day_zero_local_date if initial else None,
            "receipt_status": initial.status if initial else None,
            "due_at": lead.due_at if lead else None,
            "due_kind": f"pilot rule, {lead.clock_type} clock ({lead.status})" if lead else "no clock",
            "risk": risk, "urgent": unknown or bool(pending_fu),
            "next_action": _case_next_action(db, case, initial),
            "action_role": _case_action_role(case, pending_fu),
            "assignee_id": case.assignee_id, "owner": users.get(case.assignee_id), "assigned_at": case.assigned_at,
        })
    for q in db.execute(select(IntakeQuarantine).where(
            IntakeQuarantine.status.in_(("open", "awaiting_reprocess")))).scalars():
        rows.append({"kind": "quarantine", "id": q.id, "ref": f"Q-{q.id}", "source_id": None, "channel": None,
                     "language": None, "stage": q.error_code, "status": q.status, "receipt": None,
                     "receipt_status": None, "due_at": None, "due_kind": "quarantined row", "risk": "unknown",
                     "urgent": True,
                     "next_action": ("Recover: correct the record or link it to an existing item"
                                     if q.status == "awaiting_reprocess"
                                     else "Signed disposition or recovery required"),
                     "action_role": "processor",
                     "assignee_id": q.assignee_id, "owner": users.get(q.assignee_id), "assigned_at": q.assigned_at})
    far = datetime.max.replace(tzinfo=now.tzinfo)
    rows.sort(key=lambda r: (RISK_RANK[r["risk"]], r["due_at"] or far, r["ref"]))
    return rows


def filter_queue(rows: list[dict], user: User, *, q: str | None = None, risk: str | None = None,
                 kind: str | None = None, assignee: str | None = None, role: str | None = None) -> list[dict]:
    def keep(r: dict) -> bool:
        if risk and r["risk"] not in risk.split(","):
            return False
        if kind and r["kind"] != kind:
            return False
        if role and r["action_role"] != role:
            return False
        if assignee == "me" and r["assignee_id"] != user.id:
            return False
        if assignee == "unassigned" and r["assignee_id"] is not None:
            return False
        if assignee and assignee.isdigit() and r["assignee_id"] != int(assignee):
            return False
        if q:
            hay = " ".join(str(r.get(k) or "") for k in ("ref", "source_id", "stage", "next_action", "owner",
                                                          "channel", "language")).lower()
            if q.strip().lower() not in hay:
                return False
        return True

    return [r for r in rows if keep(r)]


def overview(db: Session, now: datetime | None = None) -> dict:
    now = now or utcnow()
    q = queue(db, now)
    batches = db.execute(select(func.coalesce(func.sum(IntakeBatch.rows_received), 0),
                                func.coalesce(func.sum(IntakeBatch.accepted), 0),
                                func.coalesce(func.sum(IntakeBatch.exact_repeats), 0),
                                func.coalesce(func.sum(IntakeBatch.quarantined), 0),
                                func.count(IntakeBatch.id))).one()
    by_status = dict(db.execute(select(IntakeItem.status, func.count()).group_by(IntakeItem.status)).all())
    by_category = dict(db.execute(select(IntakeItem.screening_category, func.count())
                                  .where(IntakeItem.status.in_(PENDING_ITEM_STATES))
                                  .group_by(IntakeItem.screening_category)).all())
    stage = {}
    for r in q:
        stage[r["stage"]] = stage.get(r["stage"], 0) + 1
    active = db.execute(select(IntakeBatch.status, func.count(), func.coalesce(func.sum(
        IntakeBatch.rows_received - IntakeBatch.rows_processed), 0)).where(
        IntakeBatch.status.in_(("queued", "processing", "failed"))).group_by(IntakeBatch.status)).all()
    by_batch_status = {s: (n, pending) for s, n, pending in active}
    unreconciled = db.execute(select(func.count()).select_from(IntakeBatch).where(
        IntakeBatch.status == "completed", IntakeBatch.reconciled.is_(False))).scalar()
    recovered = db.execute(select(func.count()).select_from(IntakeItem).where(
        IntakeItem.recovered_from_quarantine_id.is_not(None))).scalar()
    return {
        "as_of": now,
        "counters": {
            "unassigned_at_risk": sum(1 for r in q if r["assignee_id"] is None
                                      and r["risk"] in ("overdue", "due_24h", "unknown")),
            "overdue": sum(1 for r in q if r["risk"] == "overdue"),
            "due_within_24h": sum(1 for r in q if r["risk"] == "due_24h"),
            "unknown_or_unverified_dates": sum(1 for r in q if r["risk"] == "unknown"),
            "uncertain_intake": sum(n for k, n in by_category.items()
                                    if k in ("uncertain", "incomplete", "no_signal_review", "potential_urgent_date")),
            "open_work_items": len(q),
            "open_alerts": db.execute(select(func.count()).select_from(Alert).where(Alert.status == "open")).scalar(),
            "open_duplicate_candidates": db.execute(select(func.count()).select_from(DuplicateCandidate)
                                                    .where(DuplicateCandidate.status.in_(("open", "deferred")))).scalar(),
        },
        "reconciliation": {
            "batches": batches[4], "source_rows_received": batches[0], "accepted_items": batches[1],
            "exact_source_repeats": batches[2], "quarantined": batches[3],
            "accounted_for": batches[1] + batches[2] + batches[3],
            "open_quarantine": db.execute(select(func.count()).select_from(IntakeQuarantine)
                                          .where(IntakeQuarantine.status.in_(("open", "awaiting_reprocess"))))
                                          .scalar(),
            "recovered_from_quarantine": recovered,
            "batches_in_progress": sum(by_batch_status.get(s, (0, 0))[0] for s in ("queued", "processing")),
            "rows_pending_import": sum(by_batch_status.get(s, (0, 0))[1] for s in ("queued", "processing", "failed")),
            "batches_failed": by_batch_status.get("failed", (0, 0))[0],
            "batches_unreconciled": unreconciled,
            "items_by_status": by_status,
            "auto_excluded": auto_excluded(db),
        },
        "pending_by_screening": by_category,
        "work_by_stage": stage,
    }


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))], 1)


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def handover_delay(db: Session) -> dict:
    """Company receipt to Safety handover, from source timestamps only (never imputed)."""
    hours, by_channel = [], {}
    no_safety_time = inconsistent = date_only = 0
    for item in db.execute(select(IntakeItem)).scalars():
        if item.receipt_status not in clocks.KNOWN_RECEIPT or item.company_received_at is None:
            date_only += item.receipt_status == "date_only"
            continue
        if item.safety_received_at is None:
            no_safety_time += 1
            continue
        h = (item.safety_received_at - item.company_received_at).total_seconds() / 3600
        if h < 0:
            inconsistent += 1
            continue
        hours.append(h)
        by_channel.setdefault(item.channel, []).append(h)
    return {
        "measured_items": len(hours), "median_hours": _pct(hours, 0.5), "p90_hours": _pct(hours, 0.9),
        "over_24h": sum(1 for h in hours if h > 24), "over_72h": sum(1 for h in hours if h > 72),
        "by_channel": {c: {"n": len(v), "median_hours": _pct(v, 0.5), "over_24h": sum(1 for h in v if h > 24)}
                       for c, v in sorted(by_channel.items())},
        "excluded_no_safety_timestamp": no_safety_time,
        "excluded_company_receipt_date_only": date_only,
        "inconsistent_handover_before_receipt": inconsistent,
        "definition": ("Safety handover time minus documented company receipt time, for items where both are "
                       "source timestamps. Inconsistent records (handover earlier) are counted, not measured."),
    }


def metrics(db: Session, now: datetime | None = None) -> dict:
    """Pilot measurements, defined as in docs/evaluation.md. Simulated handoffs are labelled as such."""
    from . import timings

    now = now or utcnow()
    rules = config_control.active(db, "clock_rules").content
    tz = ZoneInfo(rules["timezone"])
    triage = {"cases_with_day_zero": 0, "triaged_within_24h": 0, "triaged_late": 0,
              "excluded_day_zero_date_only": 0, "excluded_day_zero_unknown": 0, "awaiting_triage": 0}
    handoff = {"eligible_due_clocks": 0, "on_time_simulated": 0, "late_simulated": 0, "overdue_open": 0,
               "pending_not_due": 0, "label": "Simulated SafetyOne handoff only - not regulatory submission"}
    items_by_ref = {}
    for clk in db.execute(select(ReportingClock).where(ReportingClock.superseded_at.is_(None))).scalars():
        if clk.clock_type == "initial":
            if clk.status == "unknown_start":
                triage["excluded_day_zero_unknown"] += 1
            elif clk.day_zero_local_date is not None and clk.day_zero_at is None:
                triage["excluded_day_zero_date_only"] += 1
            elif clk.day_zero_at is not None:
                ref = clk.basis.get("completing_item")
                item = items_by_ref.get(ref) or db.execute(
                    select(IntakeItem).where(IntakeItem.item_ref == ref)).scalar_one_or_none()
                items_by_ref[ref] = item
                if item is None or item.triaged_at is None:
                    triage["awaiting_triage"] += 1
                else:
                    triage["cases_with_day_zero"] += 1
                    late = item.triaged_at - clk.day_zero_at > timedelta(hours=24)
                    triage["triaged_late" if late else "triaged_within_24h"] += 1
        if clk.status == "verified" and clk.due_at is not None:
            handoff["eligible_due_clocks"] += 1
            if clk.completed_at is not None:
                handoff["on_time_simulated" if clk.completed_at <= clk.due_at else "late_simulated"] += 1
            elif now > clk.due_at:
                handoff["overdue_open"] += 1
            else:
                handoff["pending_not_due"] += 1
    triage["rate_within_24h"] = _rate(triage["triaged_within_24h"], triage["cases_with_day_zero"])
    pending_late = 0
    for item in db.execute(select(IntakeItem).where(IntakeItem.status.in_(PENDING_ITEM_STATES))).scalars():
        due = clocks.triage_due(item, rules)
        if due is not None and now > due:
            pending_late += 1
    triage["pending_items_past_internal_target"] = pending_late
    # Item level: every dispositioned item against its own documented receipt instant.
    item_hours, item_date_only, item_unknown = [], 0, 0
    for item in db.execute(select(IntakeItem).where(IntakeItem.triaged_at.is_not(None))).scalars():
        p = clocks.receipt_point(item, tz)
        if p.status == "known":
            item_hours.append(max(0.0, (item.triaged_at - p.instant).total_seconds() / 3600))
        elif p.status == "date_only":
            item_date_only += 1
        else:
            item_unknown += 1
    within = sum(1 for h in item_hours if h <= 24)
    triage["items"] = {"measured": len(item_hours), "within_24h": within, "late": len(item_hours) - within,
                       "rate_within_24h": _rate(within, len(item_hours)),
                       "median_hours": _pct(item_hours, 0.5), "p90_hours": _pct(item_hours, 0.9),
                       "excluded_date_only": item_date_only, "excluded_unknown_receipt": item_unknown}
    triage["note"] = ("Case level: disposition time of the item that completed day zero minus day zero (cases whose "
                      "day zero is date-only or unknown are counted as excluded, not measured). Item level: each "
                      "dispositioned item against its earliest documented receipt instant.")
    dup = dict(db.execute(select(DuplicateCandidate.status, func.count()).group_by(DuplicateCandidate.status)).all())
    confirmed, rejected = dup.get("confirmed_same_case", 0), dup.get("rejected", 0)
    return {"as_of": now, "triage_24h": triage, "simulated_handoff": handoff,
            "handover_delay": handover_delay(db),
            "duplicate_candidates": dup,
            "duplicate_decisions": {
                "confirmed": confirmed, "rejected": rejected, "undecided": dup.get("open", 0) + dup.get("deferred", 0),
                "candidate_precision": _rate(confirmed, confirmed + rejected),
                "note": ("Share of human-decided candidates confirmed as the same case. Recall cannot be measured "
                         "on live data (unflagged duplicates are unknown); see the frozen held-out evaluation.")},
            "auto_excluded": auto_excluded(db),
            "processor_effort": timings.kpi(db)}


def auto_excluded(db: Session) -> int:
    """Items in 'excluded' state without a signed human exclusion; must be 0."""
    signed = select(Signature.record_id).where(Signature.record_type == "intake_item",
                                               Signature.meaning == "intake_exclusion")
    return db.execute(select(func.count()).select_from(IntakeItem).where(
        IntakeItem.status == "excluded", IntakeItem.id.not_in(signed))).scalar_one()
