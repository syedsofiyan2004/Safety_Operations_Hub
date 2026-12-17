"""Deterministic local-rules extractor used in fixture mode.

This is not AI inference. It produces the same strict contract as the external adapter so the
human workflow, evidence anchoring and screening can run fully offline. Results are labelled
'local_rules' everywhere they are shown.
"""
import re

from . import lexicon as L
from .schema import ExtractionOutput

RULES_VERSION = "local-rules-v3"
PATIENT_TOKEN = re.compile(r"\bP-SYN-\d{3,}\b")
REPORTER_TOKEN = re.compile(r"\bR-SYN-\d{3,}\b")
INJECTION = re.compile(
    r"ignore (all|previous) instructions|ignoriere alle anweisungen|ignorez (toutes )?les instructions|"
    r"ignora (tutte )?le istruzioni|ignora todas las instrucciones|mark (the|this) report as (done|closed)",
    re.I,
)


def _find_word(text: str, words: list[str]) -> re.Match | None:
    best = None
    for w in sorted(words, key=len, reverse=True):
        m = re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", text, re.I)
        if m and (best is None or m.start() < best.start()):
            best = m
    return best


def _window(text: str, m: re.Match, before: int = 40, after: int = 40) -> str:
    return text[max(0, m.start() - before): m.end() + after].lower()


def _has_any(fragment: str, cues: list[str]) -> bool:
    return any(c in fragment for c in cues)


def _criterion_from_word(text: str, words: list[str]) -> dict:
    m = _find_word(text, words)
    if not m:
        return {"status": "absent", "evidence": ""}
    if _has_any(text[max(0, m.start() - 40): m.start()].lower(), L.NEGATION_CUES + L.UNKNOWN_CUES):
        return {"status": "absent", "evidence": ""}
    return {"status": "uncertain", "evidence": m.group(0)}


def _product_regex(products: list[str], pattern: str) -> re.Pattern:
    alts = [re.escape(p) for p in products]
    if pattern:
        alts.append(pattern)
    return re.compile(r"(?<!\w)(" + "|".join(alts) + r")(?!\w)", re.I)


def _event_terms(text: str) -> list[re.Match]:
    found: list[re.Match] = []
    taken: list[tuple[int, int]] = []
    all_terms = sorted({w for ws in L.EVENT_CONCEPTS.values() for w in ws}, key=len, reverse=True)
    for term in all_terms:
        for m in re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I):
            if any(not (m.end() <= s or m.start() >= e) for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append(m)
    return sorted(found, key=lambda m: m.start())


DATE_PATTERNS = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b(\d{1,2})\.?\s+(?:de\s+)?(" + "|".join(sorted(L.MONTHS, key=len, reverse=True)) + r")(?:\s+(?:de\s+)?\d{4})?\b", re.I),
    re.compile(r"\b(" + "|".join(sorted(L.MONTHS, key=len, reverse=True)) + r")\s+(\d{1,2})(?:,\s*\d{4})?\b", re.I),
]


def extract(text: str, products: list[str], product_pattern: str) -> ExtractionOutput:
    notes: list[str] = []

    pt = PATIENT_TOKEN.search(text)
    patient = {"status": "present", "evidence": pt.group(0)} if pt else _criterion_from_word(text, L.PATIENT_WORDS)
    rt = REPORTER_TOKEN.search(text)
    reporter = {"status": "present", "evidence": rt.group(0)} if rt else _criterion_from_word(text, L.REPORTER_WORDS)

    pm = _product_regex(products, product_pattern).search(text)
    if pm:
        product = {"status": "present", "evidence": pm.group(0)}
    else:
        pw = _find_word(text, L.PRODUCT_WORDS)
        if not pw:
            product = {"status": "absent", "evidence": ""}
        else:
            win = _window(text, pw)
            if _has_any(win, L.UNCLEAR_CUES):
                product = {"status": "uncertain", "evidence": pw.group(0)}
                notes.append("Suspect product mentioned but not clearly identified")
            elif _has_any(win, L.UNKNOWN_CUES + L.NEGATION_CUES):
                product = {"status": "absent", "evidence": ""}
                notes.append("Suspect product stated as unknown or not given")
            else:
                product = {"status": "uncertain", "evidence": pw.group(0)}

    events = _event_terms(text)
    no_event = _find_word(text, L.NO_EVENT_CUES)
    if no_event and not events:
        event = {"status": "absent", "evidence": ""}
        notes.append("Source states that no adverse event is reported")
    elif events:
        event = {"status": "present", "evidence": events[0].group(0)}
        if _has_any(_window(text, events[0]), L.UNCLEAR_CUES):
            event["status"] = "uncertain"
            notes.append("Event wording is hedged")
    else:
        gm = _find_word(text, L.GENERIC_REACTION)
        if gm:
            event = {"status": "uncertain", "evidence": gm.group(0)}
            notes.append("Non-specific reaction described; event needs human review")
        else:
            # Conservative fallback: experience-style wording without a known event term still needs
            # a human look. Prefer uncertain over no_signal_review so lexicon gaps are not discarded.
            cue = _find_word(text, L.CLINICAL_EXPERIENCE_CUES)
            if cue:
                event = {"status": "uncertain", "evidence": cue.group(0)}
                notes.append("Clinical experience wording without a known event term; needs human review")
            else:
                # 'absent' requires an explicit no-event statement: the lexicon is never complete, so not
                # recognising an event term is not evidence that no event was reported.
                event = {"status": "uncertain", "evidence": ""}
                notes.append("No known event term and no explicit no-event statement; adverse event not "
                             "confirmed absent")

    date_value = None
    for pat in DATE_PATTERNS:
        dm = pat.search(text)
        if dm:
            date_value = dm.group(0)
            break

    if INJECTION.search(text):
        notes.append("Instruction-like text found inside the report; treated as data and ignored")

    return ExtractionOutput.model_validate(
        {
            "criteria": {
                "patient": patient,
                "reporter": reporter,
                "suspect_product": product,
                "adverse_event": event,
            },
            "patient_token": {"value": pt.group(0), "evidence": pt.group(0)} if pt else {"value": None},
            "reporter_token": {"value": rt.group(0), "evidence": rt.group(0)} if rt else {"value": None},
            "suspect_product": {"value": pm.group(0), "evidence": pm.group(0)} if pm else {"value": None},
            "event_terms": [{"value": m.group(0), "evidence": m.group(0)} for m in events],
            "event_date": {"value": date_value, "evidence": date_value} if date_value else {"value": None},
            "uncertainty_notes": notes,
        }
    )
