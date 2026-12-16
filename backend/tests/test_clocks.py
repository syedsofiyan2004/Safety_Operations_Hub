"""Clock rule tests on the pure engine: delayed/out-of-order inputs, calendar boundaries, corrections."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from app import clocks, config_control

RULES = config_control.defaults("m")["clock_rules"]
SU = {"seriousness": "serious", "expectedness": "unexpected"}
UTC = timezone.utc


def item(i, at=None, d=None, status="source_timestamp"):
    return SimpleNamespace(id=i, item_ref=f"IN-{i}", receipt_status=status, company_received_at=at,
                           company_received_date=d)


def crit(mapping):
    return {"criteria": {c: [{"item_id": i, "status": "present"} for i in ids] for c, ids in mapping.items()}}


ALL = clocks.CRITERIA


def test_all_criteria_in_late_handover_uses_company_receipt_not_safety_receipt():
    # EMAIL-001: company 1 Dec 08:00 CET, Safety 12 Dec. Safety time is not an input at all.
    e1 = item(1, datetime(2026, 12, 1, 7, 0, tzinfo=UTC))
    r = clocks.compute_initial(crit({c: [1] for c in ALL}), {1: e1}, SU, True, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 1)
    assert r["due_date"] == date(2026, 12, 16) and r["status"] == "verified"


def test_missing_criterion_received_later_completes_day_zero():
    # SALES-005 (10 Dec, no product) + EMAIL-006 (13 Dec, product) -> day zero 13 Dec.
    s5 = item(5, datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    e6 = item(6, datetime(2026, 12, 13, 10, 0, tzinfo=UTC))
    data = crit({"patient": [5, 6], "reporter": [5, 6], "adverse_event": [5, 6], "suspect_product": [6]})
    r = clocks.compute_initial(data, {5: s5, 6: e6}, None, False, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 13)
    assert r["basis"]["completing_item"] == "IN-6" and r["status"] == "provisional"


def test_out_of_order_ingestion_gives_same_day_zero():
    s5 = item(50, datetime(2026, 12, 10, 12, 0, tzinfo=UTC))  # higher id = ingested later
    e6 = item(6, datetime(2026, 12, 13, 10, 0, tzinfo=UTC))
    data = crit({"patient": [6, 50], "reporter": [50], "adverse_event": [50], "suspect_product": [6]})
    r = clocks.compute_initial(data, {50: s5, 6: e6}, None, False, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 13)


def test_missing_criterion_means_no_day_zero_yet():
    s5 = item(5, datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    r = clocks.compute_initial(crit({"patient": [5], "reporter": [5], "adverse_event": [5]}), {5: s5}, None, False, RULES)
    assert r["status"] == "awaiting_criteria" and r["due_at"] is None
    assert r["basis"]["missing_criteria"] == ["suspect_product"]


def test_unknown_or_ambiguous_receipt_never_invents_date():
    for status in ("unknown", "ambiguous_offset", "unparseable", "implausible_future"):
        r = clocks.compute_initial(crit({c: [9] for c in ALL}), {9: item(9, status=status)}, SU, True, RULES)
        assert r["status"] == "unknown_start" and r["day_zero_local_date"] is None and r["due_at"] is None


def test_unknown_receipt_on_any_contributor_blocks_date_even_if_another_is_known():
    known = item(1, datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    unknown = item(2, status="unknown")
    r = clocks.compute_initial(crit({c: [1, 2] for c in ALL}), {1: known, 2: unknown}, None, False, RULES)
    assert r["status"] == "unknown_start"


def test_date_only_receipt_uses_calendar_date_conservatively():
    r = clocks.compute_initial(crit({c: [3] for c in ALL}), {3: item(3, d=date(2026, 12, 12), status="date_only")},
                               SU, True, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 12) and r["due_date"] == date(2026, 12, 27)


def test_calendar_boundaries_utc_midnight_dst_and_year_end():
    # 23:30 UTC on 31 Dec is 00:30 on 1 Jan in Zurich.
    r = clocks.compute_initial(crit({c: [1] for c in ALL}), {1: item(1, datetime(2026, 12, 31, 23, 30, tzinfo=UTC))},
                               SU, True, RULES)
    assert r["day_zero_local_date"] == date(2027, 1, 1) and r["due_date"] == date(2027, 1, 16)
    # Due at end of local due day: 17 Jan 00:00 CET = 16 Jan 23:00 UTC.
    assert r["due_at"] == datetime(2027, 1, 16, 23, 0, tzinfo=UTC)
    # Day zero 20 Mar; due 4 Apr is after the DST switch (CEST, UTC+2): due_at = 4 Apr 22:00 UTC.
    r = clocks.compute_initial(crit({c: [1] for c in ALL}), {1: item(1, datetime(2027, 3, 20, 10, 0, tzinfo=UTC))},
                               SU, True, RULES)
    assert r["due_date"] == date(2027, 4, 4) and r["due_at"] == datetime(2027, 4, 4, 22, 0, tzinfo=UTC)


def test_duplicate_receipt_never_moves_day_zero_later_but_earlier_evidence_counts():
    first = item(1, datetime(2026, 12, 1, 7, 0, tzinfo=UTC))
    later_dup = item(2, datetime(2026, 12, 2, 9, 0, tzinfo=UTC))
    earlier_dup = item(3, datetime(2026, 11, 29, 9, 0, tzinfo=UTC))
    r = clocks.compute_initial(crit({c: [1, 2] for c in ALL}), {1: first, 2: later_dup}, None, False, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 1)
    r = clocks.compute_initial(crit({c: [1, 3] for c in ALL}), {1: first, 3: earlier_dup}, None, False, RULES)
    assert r["day_zero_local_date"] == date(2026, 11, 29)


def test_rule_applies_only_to_serious_unexpected():
    e1 = item(1, datetime(2026, 12, 1, 7, 0, tzinfo=UTC))
    for a in ({"seriousness": "non_serious", "expectedness": "unexpected"},
              {"seriousness": "serious", "expectedness": "expected"}):
        r = clocks.compute_initial(crit({c: [1] for c in ALL}), {1: e1}, a, True, RULES)
        assert r["status"] == "no_pilot_rule" and r["due_at"] is None and r["day_zero_local_date"] == date(2026, 12, 1)


def test_followup_clock_uses_followup_receipt():
    fu = item(7, datetime(2026, 12, 15, 13, 30, tzinfo=UTC))
    r = clocks.compute_followup(fu, SU, True, RULES)
    assert r["day_zero_local_date"] == date(2026, 12, 15) and r["due_date"] == date(2026, 12, 30)
    assert clocks.compute_followup(item(8, status="unknown"), SU, True, RULES)["status"] == "unknown_start"
