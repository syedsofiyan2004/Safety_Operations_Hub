import itertools

from app import duplicates


def _pair(patient: str, reporter: str, product: str, events: bool, date: str):
    a = {"patient": "P-SYN-001", "reporter": "R-SYN-001", "product": "biologic-x", "events": ["rash"], "event_date": (1, 12)}
    b = dict(a)
    b["patient"] = {"match": "P-SYN-001", "conflict": "P-SYN-002", "missing": None}[patient]
    b["reporter"] = {"match": "R-SYN-001", "other": "R-SYN-009", "missing": None}[reporter]
    b["product"] = {"match": "biologic-x", "conflict": "biologic-y", "missing": None}[product]
    b["events"] = ["rash"] if events else ["nausea"]
    b["event_date"] = {"match": (1, 12), "conflict": (2, 12), "missing": None}[date]
    return a, b


def test_duplicate_blocking_is_lossless():
    """Every signal combination that can reach the candidate threshold is inside the indexed blocking."""
    reachable = 0
    for combo in itertools.product(("match", "conflict", "missing"), ("match", "other", "missing"),
                                   ("match", "conflict", "missing"), (True, False), ("match", "conflict", "missing")):
        a, b = _pair(*combo)
        for x, y in ((a, b), (b, a)):
            s, _ = duplicates.score(x, y)
            if s >= duplicates.THRESHOLD:
                reachable += 1
                assert duplicates.blocked(x, y), combo
    assert reachable > 0


def test_hard_negative_different_patient_never_candidate():
    a, b = _pair("conflict", "match", "match", True, "match")
    assert duplicates.score(a, b)[0] < duplicates.THRESHOLD


def test_descriptor_duplicate_requires_product_event_and_date_without_identity_conflict():
    a, b = _pair("missing", "missing", "match", True, "match")
    a["patient"] = None
    a["reporter"] = None
    a["demographic"] = duplicates.demographic("a 42-year-old woman")
    b["demographic"] = duplicates.demographic("une patiente de 42 ans")
    assert a["demographic"] == b["demographic"] == ("f", 42)
    assert duplicates.blocked(a, b)
    assert duplicates.score(a, b)[0] >= duplicates.THRESHOLD
    assert duplicates.score(a, dict(b, demographic=("m", 42)))[0] < duplicates.THRESHOLD
    assert duplicates.score(a, dict(b, event_date=(2, 12)))[0] < duplicates.THRESHOLD
    assert duplicates.score(a, dict(b, demographic=None))[0] < duplicates.THRESHOLD
    assert duplicates.demographic("a 42-year-old woman and a 71-year-old man") is None


def test_spanish_and_italian_demographics_are_explicit_and_consistent():
    assert duplicates.demographic("una paciente de 42 a\u00f1os") == ("f", 42)
    assert duplicates.demographic("un paciente de 42 a\u00f1os") == ("m", 42)
    assert duplicates.demographic("una paziente di 42 anni") == ("f", 42)
    assert duplicates.demographic("un paziente di 42 anni") == ("m", 42)


def test_denied_and_distinct_episodes_are_never_duplicate_signals():
    from app.extraction.rules import extract
    def f(text):
        return duplicates.features(extract(text, ['Biologic-X'], '').model_dump(), text)
    a = f('A nurse reports P-SYN-123 had rash after Biologic-X on 2026-11-01.')
    for text in (
        'A nurse reports P-SYN-123 denies rash after Biologic-X on 2026-11-01.',
        'A nurse reports P-SYN-123 had nausea after Biologic-X on 2026-11-01.',
        'A nurse reports P-SYN-123 had rash after Biologic-X on 2026-12-01.',
        'A nurse reports P-SYN-123 had rash after Biologic-X on 2025-11-01.',
    ):
        assert duplicates.score(a, f(text))[0] < duplicates.THRESHOLD
    b = f('Eine Apothekerin meldet P-SYN-123 unter Biologic-X am 2026-11-01: Hautausschlag ausdruecklich verneint.')
    assert not b['events']
    assert duplicates.score(a, b)[0] < duplicates.THRESHOLD


def test_explicit_different_patient_overrides_demographic_similarity():
    a = {"patient": None, "reporter": None, "product": "x", "events": ["rash"], "event_date": (1, 12), "demographic": ("f", 37)}
    b = dict(a, distinct_patient=True)
    assert duplicates.score(a, b)[0] < duplicates.THRESHOLD
