"""Manual-versus-assisted triage timing study (processor effort KPI).

A processor starts a timed session on one extracted intake item. The server assigns the arm: 'manual'
(AI/local-rules suggestions and screening category hidden from that user for that item) or 'assisted'
(suggestions shown), balancing each user's arms with a random tie-break so that neither the user nor the
item choice decides the arm. The session completes automatically when the same user dispositions the
item (case created, linked or excluded); wall time is measured on the server from start to disposition.
The client may report foreground (active) time once, capped at wall time. Nothing is estimated or
back-filled: the KPI reports only completed sessions and says when the sample is too small.
"""
import random
import secrets
import statistics
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .clock import utcnow
from .models import AuditEvent, IntakeItem, TaskTiming, User

TASK = "intake_triage"
MODES = ("manual", "assisted")
MIN_PER_ARM = 10
TARGET = 0.40
TIMEABLE_STATES = ("in_review", "info_requested")


def _running(db: Session, user: User) -> TaskTiming | None:
    return db.execute(select(TaskTiming).where(TaskTiming.user_id == user.id, TaskTiming.status == "running")
                      .order_by(TaskTiming.id.desc())).scalars().first()


def manual_item_ids(db: Session, user: User) -> set[int]:
    return set(db.execute(select(TaskTiming.intake_item_id).where(
        TaskTiming.user_id == user.id, TaskTiming.status == "running", TaskTiming.mode == "manual")).scalars())


def _assign(db: Session, user: User) -> tuple[str, str]:
    counts = dict(db.execute(select(TaskTiming.mode, func.count()).where(
        TaskTiming.user_id == user.id, TaskTiming.status.in_(("running", "completed")))
        .group_by(TaskTiming.mode)).all())
    m, a = counts.get("manual", 0), counts.get("assisted", 0)
    if m != a:
        return ("manual" if m < a else "assisted"), f"balanced (manual {m}, assisted {a})"
    return secrets.choice(MODES), f"random tie-break (manual {m}, assisted {a})"


def start(db: Session, user: User, item_id: int) -> TaskTiming:
    if _running(db, user) is not None:
        raise HTTPException(409, "Finish or abandon your running timed task first")
    item = db.get(IntakeItem, item_id, with_for_update=True)
    if item is None:
        raise HTTPException(404, "Item not found")
    if item.status not in TIMEABLE_STATES or item.latest_extraction_id is None:
        raise HTTPException(409, "Only extracted items open for triage can be timed")
    prior = db.execute(select(TaskTiming.id).where(TaskTiming.intake_item_id == item.id,
                                                   TaskTiming.status.in_(("running", "completed")))).first()
    if prior is not None:
        raise HTTPException(409, "This item already has a timed session; pick an unseen item")
    mode, basis = _assign(db, user)
    t = TaskTiming(user_id=user.id, intake_item_id=item.id, task_type=TASK, mode=mode, assignment_basis=basis,
                   extraction_run_id=item.latest_extraction_id, status="running", started_at=utcnow())
    db.add(t)
    db.flush()
    audit.record(db, user, "task_timing_started", "task_timing", t.id, entity_ref=item.item_ref,
                 after={"mode": mode, "assignment_basis": basis, "item_id": item.id})
    return t


def start_next(db: Session, user: User) -> TaskTiming:
    """Server picks the oldest untimed, extracted item open for triage (mine or unassigned), so neither the
    item nor the arm is chosen after the processor has seen its suggestions."""
    timed = select(TaskTiming.intake_item_id).where(TaskTiming.status.in_(("running", "completed")))
    item = db.execute(select(IntakeItem).where(
        IntakeItem.status.in_(TIMEABLE_STATES), IntakeItem.case_id.is_(None),
        IntakeItem.latest_extraction_id.is_not(None), IntakeItem.id.not_in(timed),
        (IntakeItem.assignee_id.is_(None)) | (IntakeItem.assignee_id == user.id))
        .order_by(IntakeItem.ingested_at, IntakeItem.id).limit(1)).scalar_one_or_none()
    if item is None:
        raise HTTPException(404, "No untimed item is open for triage")
    return start(db, user, item.id)


def _corrections(db: Session, user: User, item: IntakeItem, since: datetime) -> dict | None:
    events = db.execute(select(AuditEvent).where(AuditEvent.actor_id == user.id, AuditEvent.occurred_at >= since,
                                                 AuditEvent.action.in_(("case_created", "case_source_linked")))
                        .order_by(AuditEvent.id.desc())).scalars()
    for e in events:
        comp = (e.after or {}).get("suggestion_comparison")
        if comp and comp.get("extraction_run") == item.latest_extraction_id:
            return {"accepted": comp.get("accepted", []), "changed": comp.get("changed", [])}
    return None


def on_disposition(db: Session, user: User, item: IntakeItem) -> None:
    """Called inside the disposition transaction; completes this user's running session on this item."""
    t = db.execute(select(TaskTiming).where(TaskTiming.user_id == user.id, TaskTiming.intake_item_id == item.id,
                                            TaskTiming.status == "running").with_for_update()).scalars().first()
    if t is None:
        return
    now = utcnow()
    t.status, t.completed_at = "completed", now
    t.wall_ms = max(0, int((now - t.started_at).total_seconds() * 1000))
    t.outcome = item.disposition
    t.corrections = _corrections(db, user, item, t.started_at)
    audit.record(db, user, "task_timing_completed", "task_timing", t.id, entity_ref=item.item_ref,
                 after={"mode": t.mode, "wall_ms": t.wall_ms, "outcome": t.outcome, "corrections": t.corrections})


def report_active(db: Session, user: User, timing_id: int, active_ms: int) -> TaskTiming:
    t = db.get(TaskTiming, timing_id, with_for_update=True)
    if t is None or t.user_id != user.id:
        raise HTTPException(404, "Timed task not found")
    if t.status != "completed" or t.active_ms is not None:
        raise HTTPException(409, "Active time can be reported once, after the task is completed")
    t.active_ms = max(0, min(int(active_ms), t.wall_ms or 0))
    audit.record(db, user, "task_timing_active_reported", "task_timing", t.id, after={"active_ms": t.active_ms})
    return t


def abandon(db: Session, user: User, timing_id: int, reason: str) -> TaskTiming:
    t = db.get(TaskTiming, timing_id, with_for_update=True)
    if t is None or t.user_id != user.id:
        raise HTTPException(404, "Timed task not found")
    if t.status != "running":
        raise HTTPException(409, f"Timed task is {t.status}")
    t.status, t.completed_at, t.note = "abandoned", utcnow(), reason[:500]
    audit.record(db, user, "task_timing_abandoned", "task_timing", t.id, reason=reason)
    return t


def current(db: Session, user: User) -> TaskTiming | None:
    return _running(db, user)


def _bootstrap_reduction(manual: list[int], assisted: list[int], n: int = 2000) -> tuple[float, float]:
    rng = random.Random(20261216)  # fixed seed: the reported interval is reproducible from the stored sessions
    out = []
    for _ in range(n):
        m = statistics.median(rng.choices(manual, k=len(manual)))
        a = statistics.median(rng.choices(assisted, k=len(assisted)))
        if m > 0:
            out.append((m - a) / m)
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1]


def kpi(db: Session) -> dict:
    rows = db.execute(select(TaskTiming).where(TaskTiming.task_type == TASK)).scalars().all()
    done = [t for t in rows if t.status == "completed" and t.wall_ms is not None]
    arms: dict = {}
    for mode in MODES:
        walls = [t.wall_ms for t in done if t.mode == mode]
        actives = [t.active_ms for t in done if t.mode == mode and t.active_ms is not None]
        changed = [len((t.corrections or {}).get("changed", [])) for t in done
                   if t.mode == mode and t.corrections is not None]
        arms[mode] = {"completed": len(walls),
                      "median_wall_seconds": round(statistics.median(walls) / 1000, 1) if walls else None,
                      "median_active_seconds": round(statistics.median(actives) / 1000, 1) if actives else None,
                      "sessions_with_criteria_changed": sum(1 for c in changed if c),
                      "sessions_compared": len(changed)}
    out = {"task": TASK, "arms": arms,
           "running": sum(1 for t in rows if t.status == "running"),
           "abandoned": sum(1 for t in rows if t.status == "abandoned"),
           "participants": len({t.user_id for t in done}),
           "minimum_per_arm": MIN_PER_ARM,
           "definition": ("Effort reduction = (median manual wall time - median assisted wall time) / median manual "
                          "wall time, from server-measured start-to-disposition times of completed sessions; "
                          "95% bootstrap interval on the medians. Arms assigned by the server.")}
    def series(mode: str, active: bool) -> list[int]:
        return [t.active_ms if active else t.wall_ms for t in done
                if t.mode == mode and (not active or t.active_ms is not None)]

    use_active = all(len(series(mode, True)) >= MIN_PER_ARM for mode in MODES)
    m, a = series("manual", use_active), series("assisted", use_active)
    out["basis"] = "active (foreground) time" if use_active else "server wall time"
    if len(m) < MIN_PER_ARM or len(a) < MIN_PER_ARM:
        out |= {"status": "insufficient_sample", "effort_reduction": None, "target_met": None,
                "note": f"Needs at least {MIN_PER_ARM} completed sessions per arm (have manual {len(m)}, "
                        f"assisted {len(a)}). No value is reported until then; the 40% target stays unverified."}
        return out
    med_m, med_a = statistics.median(m), statistics.median(a)
    reduction = (med_m - med_a) / med_m if med_m else None
    lo, hi = _bootstrap_reduction(m, a)
    out |= {"status": "measured",
            "effort_reduction": round(reduction, 3) if reduction is not None else None,
            "effort_reduction_ci95": [round(lo, 3), round(hi, 3)],
            "target_met": bool(reduction is not None and reduction >= TARGET and lo >= TARGET),
            "note": f"Client target: {TARGET:.0%} reduction. 'target_met' requires the lower 95% bound to reach it. "
                    "Pilot users and synthetic items only; not a production baseline."}
    return out
