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
