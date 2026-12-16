"""Local, explainable duplicate-candidate ranking. No external model is involved.

Candidates are suggestions for human review. Confirming a candidate links source records to a case;
nothing is merged, deleted or closed automatically, and clocks are never reset by a link.
"""
import re

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .clock import utcnow
from .extraction.lexicon import MONTHS, concept_for
from .models import DuplicateCandidate, ExtractionRun, IntakeItem

ALGORITHM_VERSION = "dup-rules-v1"
THRESHOLD = 0.5
WEIGHTS = {"patient_match": 0.45, "patient_conflict": -0.5, "reporter_match": 0.15, "product_match": 0.15,
           "product_conflict": -0.2, "event_overlap": 0.2, "event_date_match": 0.1, "event_date_conflict": -0.1}


def _date_key(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return int(m.group(3)), int(m.group(2))
    day = re.search(r"\d{1,2}", text)
    month = next((v for k, v in MONTHS.items() if k in text.lower()), None)
    if day and month:
        return int(day.group(0)), month
    return None


def features(suggestions: dict | None) -> dict:
    s = suggestions or {}
    val = lambda k: ((s.get(k) or {}).get("value") or None)
    events = {concept_for(t["value"]) for t in s.get("event_terms", [])} - {None}
    return {
        "patient": val("patient_token"),
        "reporter": val("reporter_token"),
        "product": (val("suspect_product") or "").lower() or None,
        "events": sorted(events),
        "event_date": _date_key(val("event_date")),
    }


def score(a: dict, b: dict) -> tuple[float, list[str]]:
    total, why = 0.0, []

    def add(key: str, text: str):
        nonlocal total
        total += WEIGHTS[key]
        why.append(f"{text} ({WEIGHTS[key]:+.2f})")

    if a["patient"] and b["patient"]:
        add("patient_match", "same patient token") if a["patient"] == b["patient"] else add("patient_conflict", "different patient tokens")
    if a["reporter"] and b["reporter"] and a["reporter"] == b["reporter"]:
        add("reporter_match", "same reporter token")
    if a["product"] and b["product"]:
        add("product_match", "same suspect product") if a["product"] == b["product"] else add("product_conflict", "different products")
    shared = set(a["events"]) & set(b["events"])
    if shared:
        add("event_overlap", "shared event concept: " + ", ".join(sorted(shared)))
    if a["event_date"] and b["event_date"]:
        add("event_date_match", "same event day/month") if a["event_date"] == b["event_date"] else add("event_date_conflict", "different event dates")
    return round(total, 3), why


def _suggestions(db: Session, item: IntakeItem) -> dict | None:
    if not item.latest_extraction_id:
        return None
    run = db.get(ExtractionRun, item.latest_extraction_id)
    return run.suggestions if run else None


def blocked(a: dict, b: dict) -> bool:
    # Lossless at THRESHOLD for WEIGHTS: without a shared patient token the best reachable score needs
    # both product and reporter to match (enforced by test_duplicate_blocking_is_lossless).
    if a["patient"] and a["patient"] == b["patient"]:
        return True
    return bool(a["product"] and a["product"] == b["product"] and a["reporter"] and a["reporter"] == b["reporter"])


def generate_for(db: Session, item: IntakeItem) -> list[DuplicateCandidate]:
    mine = features(_suggestions(db, item))
    conds = []
    if item.match_patient:
        conds.append(IntakeItem.match_patient == item.match_patient)
    if item.match_product and item.match_reporter:
        conds.append(and_(IntakeItem.match_product == item.match_product,
                          IntakeItem.match_reporter == item.match_reporter))
    if not conds:
        return []
    others = db.execute(
        select(IntakeItem).where(IntakeItem.id != item.id, or_(*conds)).order_by(IntakeItem.id.desc()).limit(2000)
    ).scalars().all()
    created = []
    for other in others:
        if item.case_id and other.case_id == item.case_id:
            continue
        s, why = score(mine, features(_suggestions(db, other)))
        if s < THRESHOLD:
            continue
        left, right = sorted((item.id, other.id))
        exists = db.execute(select(DuplicateCandidate).where(
            DuplicateCandidate.left_item_id == left, DuplicateCandidate.right_item_id == right)).scalar_one_or_none()
        if exists:
            continue
        cand = DuplicateCandidate(left_item_id=left, right_item_id=right, score=s, features={"signals": why},
                                  algorithm_version=ALGORITHM_VERSION, status="open", created_at=utcnow())
        db.add(cand)
        created.append(cand)
    db.flush()
    return created
