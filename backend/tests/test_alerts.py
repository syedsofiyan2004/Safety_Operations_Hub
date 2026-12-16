"""Alert generation, deduplication, acknowledgement and escalation using an explicit controlled clock."""
from datetime import datetime, timezone

from app import alerts
from app.db import get_sessionmaker
from conftest import PASSWORD
from test_workflow import create_email001_case, setup_dev

UTC = timezone.utc


def evaluate(clock, at):
    clock.at = at
    with get_sessionmaker()() as s:
        r = alerts.evaluate(s)
        s.commit()
    return r


def by_kind(api, case_id=None):
    out = {}
    for a in api.get("/api/alerts").json():
        if case_id is None or a["case_id"] == case_id:
            out.setdefault(a["kind"], []).append(a)
    return out


def test_prebreach_dedup_ack_escalation_and_overdue(login, clock):
    proc, sup = login("proc.anna"), login("sup.lena")
    clock.at = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)  # scenario time: EMAIL-001 already received (1 Dec)
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    # Provisional due: 16 Dec end of day Zurich = 16 Dec 23:00 UTC.
    evaluate(clock, datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    assert "prebreach_72h" not in by_kind(proc, cid)
    evaluate(clock, datetime(2026, 12, 14, 0, 0, tzinfo=UTC))  # < 72h before due
    k = by_kind(proc, cid)
    assert len(k["prebreach_72h"]) == 1 and k["prebreach_72h"][0]["responsible_role"] == "processor"
    r = evaluate(clock, datetime(2026, 12, 14, 0, 5, tzinfo=UTC))
    assert len(by_kind(proc, cid)["prebreach_72h"]) == 1  # deduplicated
    a72 = by_kind(proc, cid)["prebreach_72h"][0]
    assert proc.post(f"/api/alerts/{a72['id']}/ack", {"note": "Working on verification now"}).status_code == 200
    evaluate(clock, datetime(2026, 12, 16, 0, 0, tzinfo=UTC))  # < 24h
    k = by_kind(proc, cid)
    a24 = k["prebreach_24h"][0]
    assert a24["escalated_at"] is None
    evaluate(clock, datetime(2026, 12, 16, 4, 30, tzinfo=UTC))  # unacknowledged > 4h
    a24 = by_kind(proc, cid)["prebreach_24h"][0]
    assert a24["escalated_at"] is not None and a24["responsible_role"] == "supervisor"
    assert "not acknowledged" in a24["escalation_reason"]
    assert proc.post(f"/api/alerts/{a24['id']}/ack", {"note": "processor tries"}).status_code == 403
    assert sup.post(f"/api/alerts/{a24['id']}/ack", {"note": "Supervisor reassigning to second processor"}).status_code == 200
    evaluate(clock, datetime(2026, 12, 16, 12, 0, tzinfo=UTC))  # within 12h of due
    a72 = next(a for a in by_kind(proc, cid)["prebreach_72h"])
    assert a72["escalated_at"] is not None and "within 12h" in a72["escalation_reason"]
    evaluate(clock, datetime(2026, 12, 16, 23, 30, tzinfo=UTC))
    assert proc.get("/api/alerts").status_code == 401  # 8h session expired on the controlled clock
    proc = login("proc.anna")
    overdue = by_kind(proc, cid)["overdue"]
    assert len(overdue) == 1 and overdue[0]["severity"] == "critical"
    q = proc.get("/api/ops/queue").json()
    assert q[0]["risk"] in ("unknown", "overdue")


def test_unknown_receipt_and_triage_alerts_then_resolution(login, clock):
    proc = login("proc.anna")
    items = setup_dev(proc)
    evaluate(clock, datetime(2026, 12, 16, 10, 0, tzinfo=UTC))
    k = by_kind(proc)
    unknown = [a for a in k["unknown_receipt"] if a["intake_item_id"] == items["SOC-009"]["id"]]
    assert unknown and unknown[0]["severity"] == "critical"
    assert any(a["intake_item_id"] == items["SALES-005"]["id"] for a in k["triage_overdue"])
    # Correct the receipt with evidence -> unknown alert resolves on next evaluation.
    it = proc.get(f"/api/intake/items/{items['SOC-009']['id']}").json()["item"]
    proc.post(f"/api/intake/items/{it['id']}/correct-receipt", {
        "expected_version": it["version"], "company_received_at": "2026-12-16T08:55:00+01:00",
        "evidence_reference": "Vendor delivery log SYN-DELIVERY-0009", "reason": "Vendor confirmed delivery time"})
    evaluate(clock, datetime(2026, 12, 16, 10, 5, tzinfo=UTC))
    a = next(a for a in proc.get("/api/alerts").json() if a["id"] == unknown[0]["id"])
    assert a["status"] == "resolved"


def test_failed_import_alerts_and_stays_outstanding(login, clock):
    from conftest import simulator_transport
    from test_workflow import run_imports

    proc, med, sup = login("proc.anna"), login("med.rhea"), login("sup.lena")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD})
    med.post(f"/api/cases/{cid}/medical-assessment", {
        "expected_revision": 1, "seriousness": "serious", "seriousness_criteria": ["hospitalisation"],
        "expectedness": "unexpected", "causality": "related", "rationale": "Synthetic assessment", "password": PASSWORD})
    exp = proc.post(f"/api/cases/{cid}/exports", {"expected_revision": 1}).json()
    sup.post(f"/api/gateway/exports/{exp['id']}/release", {"password": PASSWORD})
    transport, sim = simulator_transport()
    sim.put("/control", json={"mode": "error_next"})
    proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    run_imports(transport)
    evaluate(clock, datetime(2026, 12, 16, 10, 0, tzinfo=UTC))
    assert by_kind(proc, cid)["import_failed"][0]["status"] == "open"
    proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    run_imports(transport)
    evaluate(clock, datetime(2026, 12, 16, 10, 1, tzinfo=UTC))
    assert by_kind(proc, cid)["import_failed"][0]["status"] == "resolved"
