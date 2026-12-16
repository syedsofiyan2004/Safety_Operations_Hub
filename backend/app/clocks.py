"""Deterministic reporting-clock rules (pilot rule set, versioned through change control).

Day zero = the latest of the per-criterion earliest company receipt times, using only items whose
criterion a human verified as present. Safety receipt and import time are never used. Unknown or
offset-ambiguous receipt on a contributing item yields 'unknown_start' (urgent human review), never
an invented date. The 15-calendar-day rule is applied only to cases a medical reviewer assessed as
serious and unexpected; before assessment it is shown as a provisional, conservative exposure.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

CRITERIA = ("patient", "reporter", "suspect_product", "adverse_event")
KNOWN_RECEIPT = ("source_timestamp", "corrected")


@dataclass(frozen=True)
class ReceiptPoint:
    item_id: int
    item_ref: str
    status: str  # known | date_only | unknown
    instant: datetime | None
    local_date: date | None
    sort_key: datetime | None


def receipt_point(item, tz: ZoneInfo) -> ReceiptPoint:
    if item.receipt_status in KNOWN_RECEIPT and item.company_received_at is not None:
        local = item.company_received_at.astimezone(tz)
        return ReceiptPoint(item.id, item.item_ref, "known", item.company_received_at, local.date(),
                            item.company_received_at)
    if item.receipt_status == "date_only" and item.company_received_date is not None:
        # Conservative: the earliest possible instant on that calendar day.
        start = datetime.combine(item.company_received_date, time(0), tz).astimezone(timezone.utc)
        return ReceiptPoint(item.id, item.item_ref, "date_only", None, item.company_received_date, start)
    return ReceiptPoint(item.id, item.item_ref, "unknown", None, None, None)


def due_from(local_date: date, days: int, tz: ZoneInfo) -> tuple[date, datetime]:
    due_date = local_date + timedelta(days=days)
    # Pilot assumption: due at the end of the due calendar day in the pilot timezone.
    due_at = datetime.combine(due_date + timedelta(days=1), time(0), tz).astimezone(timezone.utc)
    return due_date, due_at


def assessment_triggers_rule(assessment: dict | None, rules: dict) -> bool | None:
    if not assessment:
        return None
    applies = rules["expedited_rule"]["applies_to"]
    return assessment["seriousness"] == applies["seriousness"] and assessment["expectedness"] == applies["expectedness"]


def _clock_from_point(point_desc: dict, local_date: date, instant, assessment, verified: bool, rules, tz) -> dict:
    days = rules["expedited_rule"]["calendar_days"]
    triggers = assessment_triggers_rule(assessment, rules)
    due_date, due_at = due_from(local_date, days, tz)
    if triggers is None:
        status = "provisional"
    elif triggers:
        status = "verified" if verified else "provisional"
    else:
        status = "no_pilot_rule"
        due_date, due_at = None, None
    return {
        "status": status,
        "day_zero_at": instant,
        "day_zero_local_date": local_date,
        "due_date": due_date,
        "due_at": due_at,
        "basis": point_desc,
    }


def compute_initial(data: dict, items: dict[int, object], assessment: dict | None, verified: bool,
                    rules: dict) -> dict:
    tz = ZoneInfo(rules["timezone"])
    per_criterion: dict[str, ReceiptPoint] = {}
    missing, unknown = [], []
    for crit in CRITERIA:
        contributors = [e["item_id"] for e in data.get("criteria", {}).get(crit, []) if e.get("status") == "present"]
        if not contributors:
            missing.append(crit)
            continue
        points = [receipt_point(items[i], tz) for i in contributors if i in items]
        unknown_points = [p for p in points if p.status == "unknown"]
        if unknown_points:
            unknown.append({"criterion": crit, "items": [p.item_ref for p in unknown_points]})
        known = [p for p in points if p.status != "unknown"]
        if known:
            per_criterion[crit] = min(known, key=lambda p: p.sort_key)
    basis = {
        "rule_version": rules["rule_version"],
        "criteria_first_receipt": {
            c: {"item_ref": p.item_ref, "receipt_kind": p.status,
                "instant": p.instant.isoformat() if p.instant else None,
                "local_date": p.local_date.isoformat() if p.local_date else None}
            for c, p in per_criterion.items()
        },
        "missing_criteria": missing,
        "unknown_receipt": unknown,
        "assumption": rules["expedited_rule"]["assumption_label"],
    }
    if missing:
        return {"status": "awaiting_criteria", "day_zero_at": None, "day_zero_local_date": None,
                "due_date": None, "due_at": None, "basis": basis}
    if unknown:
        return {"status": "unknown_start", "day_zero_at": None, "day_zero_local_date": None,
                "due_date": None, "due_at": None, "basis": basis}
    completing = max(per_criterion.values(), key=lambda p: p.sort_key)
    basis["completing_item"] = completing.item_ref
    return _clock_from_point(basis, completing.local_date, completing.instant, assessment, verified, rules, tz)


def compute_followup(item, assessment: dict | None, verified: bool, rules: dict) -> dict:
    tz = ZoneInfo(rules["timezone"])
    p = receipt_point(item, tz)
    basis = {
        "rule_version": rules["rule_version"],
        "followup_item": p.item_ref,
        "receipt_kind": p.status,
        "receipt_instant": p.instant.isoformat() if p.instant else None,
        "receipt_local_date": p.local_date.isoformat() if p.local_date else None,
        "assessment_context": assessment,
        "assumption": rules["expedited_rule"]["assumption_label"],
    }
    if p.status == "unknown":
        return {"status": "unknown_start", "day_zero_at": None, "day_zero_local_date": None,
                "due_date": None, "due_at": None, "basis": basis}
    return _clock_from_point(basis, p.local_date, p.instant, assessment, verified, rules, tz)


def triage_due(item, rules: dict) -> datetime | None:
    p = receipt_point(item, ZoneInfo(rules["timezone"]))
    if p.sort_key is None:
        return None
    return p.sort_key + timedelta(hours=rules["triage_target_hours"])
