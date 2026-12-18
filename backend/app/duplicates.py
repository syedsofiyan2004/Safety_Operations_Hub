"""Local, explainable duplicate-candidate ranking. No external model is involved.

Candidates are suggestions for human review. Confirming a candidate links source records to a case;
nothing is merged, deleted or closed automatically, and clocks are never reset by a link.
"""
import re
import unicodedata

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .clock import utcnow
from .extraction.lexicon import MONTHS, concept_for
from .extraction.pseudonymise import TOKEN_PATTERNS
from .models import DuplicateCandidate, ExtractionRun, IntakeItem

ALGORITHM_VERSION = "dup-rules-v2"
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


# Explicit adjacent age/sex phrases in the pilot languages. A match is a weak signal,
# and ambiguous reports with multiple descriptors stay out of this candidate path.
DEMOGRAPHICS = (
    ("f", re.compile(r"\b(?:(\d{1,3})[- ]year[- ]old woman|(\d{1,3})[- ]j[äa]hrige Patientin|"
                     r"(?:une|una) (?:patiente?|paciente|paziente) (?:de|di) (\d{1,3}) (?:ans|anni|a[ñn]os))\b", re.I)),
    ("m", re.compile(r"\b(?:(\d{1,3})[- ]year[- ]old man|(\d{1,3})[- ]j[äa]hriger Patient|"
                     r"un (?:patient|paciente|paziente) (?:de|di) (\d{1,3}) (?:ans|anni|a[ñn]os))\b", re.I)),
)


def demographic(narrative: str) -> tuple[str, int] | None:
    matches = {(sex, int(next(g for g in match.groups() if g is not None)))
               for sex, pattern in DEMOGRAPHICS for match in pattern.finditer(narrative)}
    if len(matches) != 1:
        return None
    sex, age = matches.pop()
    return (sex, age) if age <= 120 else None


def features(suggestions: dict | None, narrative: str = "") -> dict:
    s = suggestions or {}
    val = lambda k: ((s.get(k) or {}).get("value") or None)
    events = {concept_for(t["value"]) for t in s.get("event_terms", [])} - {None}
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
        "event_year": int(year[0]) if year else None,
        "product": (val("suspect_product") or "").lower() or None,
        "events": sorted(events),
        "event_date": _date_key(date_text),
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
        select(IntakeItem).where(IntakeItem.id != item.id, or_(*conds)).order_by(IntakeItem.id.desc()).limit(2000)
    ).scalars().all() if conds else []
    if not mine["patient"] and mine["demographic"] and mine["product"] and mine["event_date"] and mine["events"]:
        # Search the indexed product separately so weaker candidates cannot crowd out token matches.
        weak = db.execute(select(IntakeItem).where(
            IntakeItem.id != item.id, IntakeItem.match_product == mine["product"], IntakeItem.match_patient.is_(None)
        ).order_by(IntakeItem.id.desc()).limit(2000)).scalars()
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
