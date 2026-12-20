"""Local, explainable duplicate-candidate ranking. No external model is involved.

Candidates are suggestions for human review. Confirmation records a decision; source linkage is a
separate human action. Nothing is merged, deleted or closed automatically.
"""
import re
import unicodedata

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .clock import utcnow
from .extraction.lexicon import MONTHS, concept_for
from .extraction.pseudonymise import TOKEN_PATTERNS
from .extraction.terminology import matches, negated
from .extraction.identity import demographic
from .models import DuplicateCandidate, ExtractionRun, IntakeItem

ALGORITHM_VERSION = "dup-rules-v3"
THRESHOLD = 0.5
WEIGHTS = {"patient_match": 0.45, "patient_conflict": -0.5, "reporter_match": 0.15, "product_match": 0.15,
           "product_conflict": -0.2, "event_overlap": 0.2, "event_date_match": 0.1, "event_date_conflict": -0.1}


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


MONTH_WORDS = {_fold(k): v for k, v in MONTHS.items()}
NUMERIC_ONSET = re.compile(r"\b(?:ab|seit|am)\s+(\d{1,2})\.(\d{1,2})\.(?:(\d{4})\b)?", re.I)


def _date_key(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    iso = re.fullmatch(r"\d{4}-(\d{2})-(\d{2})", text)
    numeric = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(?:\d{4})?", text)
    if iso or numeric:
        day, month = (int(iso[2]), int(iso[1])) if iso else (int(numeric[1]), int(numeric[2]))
        return (day, month) if 1 <= day <= 31 and 1 <= month <= 12 else None
    day = re.search(r"\b\d{1,2}\b", text)
    month = next((MONTH_WORDS[word] for word in re.findall(r"\b\w+\b", _fold(text)) if word in MONTH_WORDS), None)
    if day and month and 1 <= int(day[0]) <= 31:
        return int(day[0]), month
    return None


def features(suggestions: dict | None, narrative: str = "") -> dict:
    s = suggestions or {}
    val = lambda k: ((s.get(k) or {}).get("value") or None)
    events = set()
    for term in s.get("event_terms", []):
        value = term["value"]
        if narrative and not any(not negated(narrative, mention) for mention in matches(narrative, [value])):
            continue
        concept = concept_for(value)
        if concept:
            events.add(concept)
    patient, reporter = val("patient_token"), val("reporter_token")
    descriptor = demographic(narrative)
    date_text = val("event_date")
    if not patient and descriptor and not date_text:
        # Permit an explicit German-style onset date even when the main extractor does not parse it.
        dates = {match[0].split(maxsplit=1)[1] for match in NUMERIC_ONSET.finditer(narrative)}
        date_text = dates.pop() if len(dates) == 1 else None
    year = re.search(r"\b(?:19|20)\d{2}\b", date_text or "")
    return {
        "patient": patient if patient and TOKEN_PATTERNS["PATIENT"].fullmatch(patient) else None,
        "reporter": reporter if reporter and TOKEN_PATTERNS["REPORTER"].fullmatch(reporter) else None,
        "demographic": descriptor,
        "distinct_patient": bool(re.search(r"\b(?:different patient|another patient|anderer patient|andere patientin|autre patient|altro paziente|altra paziente|otro paciente|otra paciente)\b", _fold(narrative))),
        "followup": bool(re.search(r"\b(?:follow[- ]?up|nachtrag|suivi|aggiornamento|seguimiento|nachmeldung)\b", _fold(narrative))),
        "event_status": s.get("criteria", {}).get("adverse_event", {}).get("status"),
        "event_year": int(year[0]) if year else None,
        "product": (val("suspect_product") or "").lower() or None,
        "events": sorted(events),
        "event_date": _date_key(date_text),
    }


def score(a: dict, b: dict) -> tuple[float, list[str]]:
    if a.get("distinct_patient") or b.get("distinct_patient"):
        return -1.0, ["source explicitly describes a different patient"]
    # Known conflicting identity or full event years must never be overcome by weak signals.
    if a.get("event_year") and b.get("event_year") and a["event_year"] != b["event_year"]:
        return -1.0, ["different explicit event years"]
    shared = set(a["events"]) & set(b["events"])
    if not shared or a.get("event_status") == "absent" or b.get("event_status") == "absent":
        return 0.0, ["no shared affirmed event concept"]
    if (a["event_date"] and b["event_date"] and a["event_date"] != b["event_date"]
            and not (a.get("followup") or b.get("followup"))):
        return 0.0, ["different explicit onset dates without a follow-up statement"]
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
    if (_demographic_block(a, b) and shared and a["event_date"] and a["event_date"] == b["event_date"]
            and not (a.get("event_year") and b.get("event_year") and a["event_year"] != b["event_year"])):
        total += 0.10
        why.append("same explicit age and sex with matching product, event and date (+0.10)")
    return round(total, 3), why


def _suggestions(db: Session, item: IntakeItem) -> dict | None:
    if not item.latest_extraction_id:
        return None
    run = db.get(ExtractionRun, item.latest_extraction_id)
    return run.suggestions if run else None


def _demographic_block(a: dict, b: dict) -> bool:
    return bool(not a["patient"] and not b["patient"] and a.get("demographic")
                and a["demographic"] == b.get("demographic") and a["product"] and a["product"] == b["product"])


def blocked(a: dict, b: dict) -> bool:
    if a["patient"] and a["patient"] == b["patient"]:
        return True
    return _demographic_block(a, b) or bool(
        a["product"] and a["product"] == b["product"] and a["reporter"] and a["reporter"] == b["reporter"])


def generate_for(db: Session, item: IntakeItem) -> list[DuplicateCandidate]:
    mine = features(_suggestions(db, item), item.narrative)
    conds = []
    if item.match_patient:
        conds.append(IntakeItem.match_patient == item.match_patient)
    if item.match_product and item.match_reporter:
        conds.append(and_(IntakeItem.match_product == item.match_product,
                          IntakeItem.match_reporter == item.match_reporter))
    others = db.execute(
        select(IntakeItem).where(IntakeItem.id != item.id, or_(*conds)).order_by(IntakeItem.id.desc())
    ).scalars().all() if conds else []
    if not mine["patient"] and mine["demographic"] and mine["product"] and mine["event_date"] and mine["events"]:
        # Search the indexed product separately; no recency cap may hide an older matching source.
        weak = db.execute(select(IntakeItem).where(
            IntakeItem.id != item.id, IntakeItem.match_product == mine["product"], IntakeItem.match_patient.is_(None)
        ).order_by(IntakeItem.id.desc())).scalars()
        seen = {other.id for other in others}
        others.extend(other for other in weak if other.id not in seen
                      and demographic(other.narrative) == mine["demographic"])
    created = []
    for other in others:
        if item.case_id and other.case_id == item.case_id:
            continue
        s, why = score(mine, features(_suggestions(db, other), other.narrative))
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
