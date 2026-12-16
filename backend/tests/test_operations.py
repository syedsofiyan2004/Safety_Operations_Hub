"""Operational workflows: background import, malformed records, quarantine recovery, assignment, queues,
alert routing/escalation, independent clocks, export integrity and reliable simulator handoff.

All records are synthetic.
"""
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.db import get_sessionmaker
from app.gateway import service as gateway
from app.intake import service as intake
from app.models import Export, ImportAttempt, IntakeBatch, MedicalAssessment
from conftest import PASSWORD, full_criteria, run_import_worker, run_worker_extraction, simulator_transport
from test_alerts import evaluate
from test_workflow import DEV, case, create_email001_case, run_imports, setup_dev

UTC = timezone.utc


def _line(**kw) -> str:
    rec = {"source_id": "OPS-1", "channel": "email", "language": "en", "synthetic": True,
           "company_received_at": "2026-12-15T09:00:00+01:00", "narrative": "Synthetic patient P-SYN-90 rash"}
    rec.update(kw)
    return json.dumps(rec, ensure_ascii=False)


def _assessed(login, seriousness="serious", expectedness="unexpected"):
    proc, med, sup = login("proc.anna"), login("med.rhea"), login("sup.lena")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD}).status_code == 200
    body = {"expected_revision": 1, "seriousness": seriousness, "expectedness": expectedness, "causality": "related",
            "seriousness_criteria": ["hospitalisation"] if seriousness == "serious" else [],
            "rationale": "Synthetic initial assessment rationale", "password": PASSWORD}
    assert med.post(f"/api/cases/{cid}/medical-assessment", body).status_code == 200
    return proc, med, sup, items, cid


def _released_export(login):
    proc, med, sup, items, cid = _assessed(login)
    exp = proc.post(f"/api/cases/{cid}/exports", {"expected_revision": 1}).json()
    assert sup.post(f"/api/gateway/exports/{exp['id']}/release", {"password": PASSWORD}).status_code == 200
    return proc, med, sup, cid, exp


def _attempts(export_id):
    with get_sessionmaker()() as s:
        return [(a.attempt_no, a.status, a.auto_retry, a.not_before, a.payload_sha256)
                for a in s.query(ImportAttempt).filter_by(export_id=export_id).order_by(ImportAttempt.attempt_no)]


# --- Background batch import -------------------------------------------------------------------------------

def test_upload_is_queued_then_processed_in_chunks_with_progress(login):
    proc = login("proc.anna")
    r = proc.upload(DEV, "envelope_jsonl", process=False)
    assert r.status_code == 200
    b = r.json()
    total = b["rows_received"]
    assert b["status"] == "queued" and b["rows_processed"] == 0 and total > 10
    assert "source_bytes" not in b
    with get_sessionmaker()() as s:
        batch = s.get(IntakeBatch, b["id"])
        assert intake.process_chunk(s, batch, chunk_rows=5) == 5
        s.commit()
    mid = proc.get(f"/api/intake/batches/{b['id']}").json()["batch"]
    assert mid["status"] == "processing" and mid["rows_processed"] == 5 and mid["rows_remaining"] == total - 5
    assert 0 < mid["progress_pct"] < 100
    assert proc.get("/api/ops/overview").json()["reconciliation"]["batches_in_progress"] == 1
    run_import_worker(chunk_rows=4)
    done = proc.get(f"/api/intake/batches/{b['id']}").json()["batch"]
    assert done["status"] == "completed" and done["reconciled"] is True
    assert done["accepted"] + done["exact_repeats"] + done["quarantined"] == total
    assert int(proc.get("/api/intake/items", params={"batch_id": b["id"]}).headers["x-total-count"]) == done["accepted"]


def test_failed_batch_alerts_supervisor_and_retry_resumes_without_duplicates(login, clock, monkeypatch):
    proc, sup = login("proc.anna"), login("sup.lena")
    b = proc.upload(DEV, "envelope_jsonl", process=False).json()
    with get_sessionmaker()() as s:
        intake.process_chunk(s, s.get(IntakeBatch, b["id"]), chunk_rows=5)
        s.commit()
    real = intake._ingest_rows

    def boom(*a, **kw):
        raise RuntimeError("simulated worker fault")

    monkeypatch.setattr(intake, "_ingest_rows", boom)
    run_import_worker()
    failed = proc.get(f"/api/intake/batches/{b['id']}").json()["batch"]
    assert failed["status"] == "failed" and failed["rows_processed"] == 5 and "Retry resumes" in failed["error_detail"]
    evaluate(clock, clock.at)
    alerts = [a for a in sup.get("/api/alerts").json() if a["kind"] == "intake_batch_failed"]
    assert len(alerts) == 1 and alerts[0]["responsible_role"] == "supervisor" and alerts[0]["severity"] == "critical"
    assert proc.post(f"/api/intake/batches/{b['id']}/retry", {"reason": "short"}).status_code == 422
    assert login("audit.ida").post(f"/api/intake/batches/{b['id']}/retry",
                                   {"reason": "Worker fault fixed; resume import"}).status_code == 403
    monkeypatch.setattr(intake, "_ingest_rows", real)
    assert proc.post(f"/api/intake/batches/{b['id']}/retry",
                     {"reason": "Worker fault fixed; resume import"}).json()["status"] == "queued"
    run_import_worker()
    done = proc.get(f"/api/intake/batches/{b['id']}").json()
    assert done["batch"]["status"] == "completed" and done["batch"]["reconciled"] is True
    rows = [i["row_number"] for i in done["items"]] + [r["row_number"] for r in done["repeats"]] + \
           [q["row_number"] for q in done["quarantine"]]
    assert len(rows) == len(set(rows)) == b["rows_received"]
    evaluate(clock, clock.at + timedelta(minutes=1))
    assert all(a["status"] == "resolved" for a in sup.get("/api/alerts").json() if a["kind"] == "intake_batch_failed")


# --- Malformed intake records ------------------------------------------------------------------------------

def test_malformed_jsonl_records_are_quarantined_and_batch_continues(login, tmp_path):
    proc = login("proc.anna")
    lines = [
        _line(source_id="OPS-OK"),
        _line(source_id="OPS-LANG", language=5),
        _line(source_id="OPS-NARR", narrative={"text": "not a string"}),
        _line(source_id="X" * 200),
        _line(source_id="OPS-NUL", narrative="null byte \u0000 inside"),
        '{"source_id":"OPS-SUR","channel":"email","language":"en","synthetic":true,"narrative":"bad \\ud800 text"}',
        "[" * 20000,
        _line(source_id=True),
        _line(source_id="OPS-EVID", receipt_evidence="not-an-object"),
        _line(source_id="OPS-RAWNUL") + "\x00",
    ]
    f = tmp_path / "malformed.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    b = proc.upload(f, "envelope_jsonl").json()
    assert b["status"] == "completed" and b["reconciled"] is True
    assert b["rows_received"] == 10 and b["accepted"] == 1 and b["quarantined"] == 9
    codes = {q["error_code"] for q in proc.get("/api/intake/quarantine", params={"page_size": 50}).json()}
    assert {"invalid_field_type", "source_id_too_long", "binary_or_null_bytes", "invalid_unicode",
            "malformed_json"} <= codes
    q = proc.get("/api/intake/quarantine", params={"q": "OPS-RAWNUL"}).json()
    assert len(q) == 1 and "\\x00" in q[0]["raw_record"] and q[0]["raw_sha256"]


def test_malformed_csv_rows_are_quarantined(login, tmp_path):
    proc = login("proc.anna")
    header = "crm_record_id,created_at,forwarded_to_safety_at,language,request_text,synthetic\n"
    body = (header
            + "CRM-OK-1,2026-12-14T09:15:00+01:00,2026-12-15T10:00:00+01:00,de,Patient P-SYN-9 rash,true\n"
            + "CRM-EXTRA,2026-12-14T09:15:00+01:00,2026-12-15T10:00:00+01:00,de,text,true,unexpected\n"
            + "CRM-SHORT,2026-12-14T09:15:00+01:00\n"
            + 'CRM-HUGE,2026-12-14T09:15:00+01:00,2026-12-15T10:00:00+01:00,de,"' + "A" * 140000 + '",true\n')
    f = tmp_path / "malformed.csv"
    f.write_text(body, encoding="utf-8")
    b = proc.upload(f, "crm_csv").json()
    assert b["reconciled"] is True and b["accepted"] == 1 and b["quarantined"] == 3
    codes = sorted(q["error_code"] for q in proc.get("/api/intake/quarantine").json())
    assert codes == ["extra_columns", "malformed_csv", "missing_fields"]


# --- Quarantine recovery -----------------------------------------------------------------------------------

def test_quarantine_recovery_with_corrected_record_and_existing_item(login, clock, tmp_path):
    proc = login("proc.anna")
    f = tmp_path / "recover.jsonl"
    f.write_text("\n".join([_line(source_id="OPS-A"), _line(source_id="OPS-B", language=7),
                            _line(source_id="OPS-A", narrative="Synthetic conflicting content")]) + "\n",
                 encoding="utf-8")
    assert proc.upload(f, "envelope_jsonl").json()["quarantined"] == 2
    qs = {q["error_code"]: q for q in proc.get("/api/intake/quarantine").json()}
    bad, conflict = qs["invalid_field_type"], qs["conflicting_source_id"]
    evaluate(clock, clock.at)
    assert any(a["kind"] == "quarantine_open" for a in proc.get("/api/alerts", params={"status": "open"}).json())

    record = {"source_id": "OPS-B", "channel": "email", "language": "en", "synthetic": True,
              "company_received_at": "2026-12-15T09:00:00+01:00", "narrative": "Synthetic patient P-SYN-91 rash"}
    url = f"/api/intake/quarantine/{bad['id']}/recover"
    base = {"mode": "corrected_record", "reason": "Vendor confirmed language code is English", "record": record}
    assert proc.post(url, base | {"password": PASSWORD}).status_code == 422  # receipt needs evidence reference
    assert proc.post(url, base | {"password": "wrong", "evidence_reference": "Vendor ticket SYN-77"}).status_code == 403
    clash = proc.post(url, base | {"password": PASSWORD, "evidence_reference": "Vendor ticket SYN-77",
                                   "record": record | {"source_id": "OPS-A"}})
    assert clash.status_code == 409
    bad_fix = proc.post(url, base | {"password": PASSWORD, "evidence_reference": "Vendor ticket SYN-77",
                                     "record": record | {"language": "xx"}})
    assert bad_fix.status_code == 422 and "unsupported_language" in bad_fix.text
    r = proc.post(url, base | {"password": PASSWORD, "evidence_reference": "Vendor ticket SYN-77"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "reprocessed" and r.json()["recovered_item_id"]
    assert proc.post(url, base | {"password": PASSWORD, "evidence_reference": "x-ref"}).status_code == 409
    item = proc.get(f"/api/intake/items/{r.json()['recovered_item_id']}").json()
    assert item["item"]["source_id"] == "OPS-B" and item["item"]["status"] == "awaiting_screening"
    assert item["recovered_from"]["id"] == bad["id"]
    assert item["item"]["receipt_evidence"]["kind"] == "quarantine_recovery"
    assert run_worker_extraction() >= 1

    original = next(i for i in proc.get("/api/intake/items", params={"q": "OPS-A"}).json() if i["source_id"] == "OPS-A")
    r = proc.post(f"/api/intake/quarantine/{conflict['id']}/recover", {
        "mode": "existing_item", "item_ref": original["item_ref"], "password": PASSWORD,
        "reason": "Resent copy of the same report; original already in intake"})
    assert r.status_code == 200 and r.json()["recovered_item_id"] == original["id"]
    rows = proc.get("/api/intake/quarantine").json()
    assert all(q["status"] == "reprocessed" for q in rows)
    assert {q["recovered_item_ref"] for q in rows} >= {original["item_ref"]}
    evaluate(clock, clock.at + timedelta(minutes=1))
    assert not [a for a in proc.get("/api/alerts", params={"status": "open"}).json() if a["kind"] == "quarantine_open"]
    assert proc.get("/api/ops/overview").json()["reconciliation"]["recovered_from_quarantine"] == 1


# --- Assignment, search and pagination ---------------------------------------------------------------------

def test_assignment_rules_and_my_work_queue(login):
    anna, ben, sup, med = login("proc.anna"), login("proc.ben"), login("sup.lena"), login("med.rhea")
    items = setup_dev(anna)
    it = items["SALES-005"]
    claim = {"kind": "intake", "id": it["id"], "assignee_id": anna.user["id"]}
    assert anna.post("/api/work/assign", claim).status_code == 200
    assert anna.post("/api/work/assign", claim).status_code == 409  # no change
    assert ben.post("/api/work/assign", claim | {"assignee_id": ben.user["id"]}).status_code == 403
    assert med.post("/api/work/assign", claim | {"assignee_id": med.user["id"]}).status_code == 422  # not eligible
    assert sup.post("/api/work/assign", claim | {"assignee_id": ben.user["id"]}).status_code == 422  # reason
    assert sup.post("/api/work/assign", claim | {"assignee_id": med.user["id"], "reason": "cover"}).status_code == 422
    r = sup.post("/api/work/assign", claim | {"assignee_id": ben.user["id"], "reason": "Anna on leave today"})
    assert r.status_code == 200 and r.json()["assignee"] == "Ben Processor" or r.json()["assignee_id"] == ben.user["id"]
    mine = ben.get("/api/ops/queue", params={"assignee": "me"}).json()
    assert [q["id"] for q in mine] == [it["id"]] and mine[0]["owner"]
    assert ben.post("/api/work/assign", claim | {"assignee_id": None}).status_code == 200
    unassigned = ben.get("/api/ops/queue", params={"assignee": "unassigned", "kind": "intake"}).json()
    assert it["id"] in [q["id"] for q in unassigned]
    audit = sup.get("/api/audit", params={"entity_type": "intake_item", "entity_id": it["id"]})
    if audit.status_code == 200:
        assert sum(1 for e in audit.json() if e.get("action") == "work_assigned") >= 3
    cid = create_email001_case(anna, items)
    assert case(anna, cid)["case"]["assignee"] == "Anna Processor" or case(anna, cid)["case"]["assignee_id"] == anna.user["id"]
    assert med.post("/api/work/assign", {"kind": "case", "id": cid, "assignee_id": med.user["id"]}).status_code == 403
    assert sup.post("/api/work/assign", {"kind": "case", "id": cid, "assignee_id": med.user["id"],
                                         "reason": "Medical review needed"}).status_code == 200
    assert anna.post("/api/work/assign", {"kind": "intake", "id": items["EMAIL-001"]["id"],
                                          "assignee_id": anna.user["id"]}).status_code == 409  # linked, not open


def test_search_filters_and_pagination(login):
    proc = login("proc.anna")
    setup_dev(proc)
    page1 = proc.get("/api/intake/items", params={"page_size": 5})
    assert page1.status_code == 200 and len(page1.json()) == 5 and page1.headers["x-total-count"] == "12"
    page3 = proc.get("/api/intake/items", params={"page_size": 5, "page": 3}).json()
    assert len(page3) == 2
    ids = {i["id"] for i in page1.json()} | {i["id"] for i in page3}
    assert len(ids) == 7
    assert [i["source_id"] for i in proc.get("/api/intake/items", params={"q": "email-001"}).json()] == ["EMAIL-001"]
    assert proc.get("/api/intake/items", params={"q": "%"}).headers["x-total-count"] == "0"  # wildcard escaped
    assert all(i["channel"] == "email" for i in proc.get("/api/intake/items", params={"channel": "email"}).json())
    assert proc.get("/api/intake/items", params={"assignee": "bogus"}).status_code == 422
    q = proc.get("/api/ops/queue", params={"page_size": 3})
    assert len(q.json()) == 3 and int(q.headers["x-total-count"]) >= 3
    assert all(r["kind"] == "intake" for r in proc.get("/api/ops/queue", params={"kind": "intake"}).json())
    found = proc.get("/api/ops/queue", params={"q": "CALL-002"}).json()
    assert [r["source_id"] for r in found] == ["CALL-002"]
    items = {i["source_id"]: i for i in proc.get("/api/intake/items").json()}
    create_email001_case(proc, items)
    cases = proc.get("/api/cases", params={"q": "Biologic-X"})
    assert cases.headers["x-total-count"] == "1" and cases.json()[0]["assignee"]
    assert proc.get("/api/cases", params={"q": "no-such-product"}).json() == []
    assert proc.get("/api/cases", params={"status": "open", "assignee": "me"}).headers["x-total-count"] == "1"


# --- Alerts: routing to owners and supervisor escalation ---------------------------------------------------

def test_alerts_follow_owner_and_unowned_work_escalates(login, clock):
    anna, sup = login("proc.anna"), login("sup.lena")
    items = setup_dev(anna)
    cid = create_email001_case(anna, items)  # creator owns the case; provisional due 16 Dec 23:00 UTC
    evaluate(clock, datetime(2026, 12, 16, 10, 0, tzinfo=UTC))
    a24 = next(a for a in anna.get("/api/alerts").json() if a["case_id"] == cid and a["kind"] == "prebreach_24h")
    assert a24["assignee_id"] == anna.user["id"] and a24["escalated_at"] is None
    summary = anna.get("/api/alerts/summary").json()
    assert summary["open_for_me"] >= 1
    mine = anna.get("/api/alerts", params={"mine": "true", "status": "open"}).json()
    assert a24["id"] in [a["id"] for a in mine]
    # Owner releases the case: unowned work within 24h of due escalates to a supervisor.
    assert anna.post("/api/work/assign", {"kind": "case", "id": cid, "assignee_id": None}).status_code == 200
    evaluate(clock, datetime(2026, 12, 16, 10, 5, tzinfo=UTC))
    a24 = next(a for a in sup.get("/api/alerts").json() if a["id"] == a24["id"])
    assert a24["assignee_id"] is None and a24["escalated_at"] is not None
    assert "no named owner" in a24["escalation_reason"] and a24["responsible_role"] == "supervisor"
    assert sup.get("/api/alerts/summary").json()["escalated_open"] >= 1
    assert a24["id"] in [a["id"] for a in sup.get("/api/alerts", params={"escalated": "true"}).json()]
    assert anna.post(f"/api/alerts/{a24['id']}/ack", {"note": "Seen by processor"}).status_code == 403


# --- Independent reporting clocks --------------------------------------------------------------------------

def _link_call7_followup(proc, med, cid, expected_revision=1):
    c7 = next(i for i in proc.get("/api/intake/items").json() if i["source_id"] == "CALL-007")
    n7 = proc.get(f"/api/intake/items/{c7['id']}").json()["item"]["narrative"]
    assert proc.post(f"/api/intake/items/{c7['id']}/link", {
        "expected_version": c7["version"], "case_id": cid, "expected_case_revision": expected_revision,
        "link_type": "followup", "criteria": full_criteria(n7, "P-SYN-001", "R-SYN-001", "Biologic-X", "hospitalisation"),
        "reason": "Caller reports hospitalisation linked to the rash"}).status_code == 200
    return c7


def _reassess(proc, med, cid, rev, seriousness, expectedness="unexpected"):
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": rev, "password": PASSWORD}).status_code == 200
    r = med.post(f"/api/cases/{cid}/medical-assessment", {
        "expected_revision": rev, "seriousness": seriousness, "expectedness": expectedness, "causality": "related",
        "seriousness_criteria": ["hospitalisation"] if seriousness == "serious" else [],
        "rationale": "Synthetic reassessment after follow-up", "password": PASSWORD})
    assert r.status_code == 200, r.text


def test_followup_reassessment_does_not_hide_initial_obligation(login):
    proc, med, sup, items, cid = _assessed(login, "serious")
    initial = case(proc, cid)["clocks"][0]
    assert initial["status"] == "verified" and initial["due_date"] == "2026-12-16"
    c7 = _link_call7_followup(proc, med, cid)
    mid = {k["clock_type"]: k for k in case(proc, cid)["clocks"]}["initial"]
    assert mid["status"] == "verified"  # linking a follow-up does not make the initial clock provisional
    _reassess(proc, med, cid, 2, "non_serious")
    assert med.post(f"/api/cases/{cid}/followup-decision", {
        "expected_revision": 2, "intake_item_id": c7["id"], "changes_seriousness": False,
        "rationale": "Follow-up does not change the initial seriousness", "password": PASSWORD}).status_code == 200
    clocks = {k["clock_type"]: k for k in case(proc, cid)["clocks"]}
    assert clocks["initial"]["status"] == "verified" and clocks["initial"]["due_date"] == "2026-12-16"
    assert clocks["initial"]["basis"]["assessment_source"] == "initial_segment"
    assert clocks["initial"]["basis"]["assessment_revision"] == 1
    assert "followup" not in clocks


def test_serious_followup_does_not_create_false_initial_overdue(login, clock):
    proc, med, sup, items, cid = _assessed(login, "non_serious")
    assert case(proc, cid)["clocks"][0]["status"] == "no_pilot_rule"
    c7 = _link_call7_followup(proc, med, cid)
    assert case(proc, cid)["clocks"][0]["status"] == "no_pilot_rule"  # not reverted to provisional by the link
    assert med.post(f"/api/cases/{cid}/followup-decision", {
        "expected_revision": 2, "intake_item_id": c7["id"], "changes_seriousness": True,
        "rationale": "Hospitalisation reported: seriousness changes", "password": PASSWORD}).status_code == 200
    _reassess(proc, med, cid, 2, "serious")
    clocks = {k["clock_type"]: k for k in case(proc, cid)["clocks"]}
    assert clocks["initial"]["status"] == "no_pilot_rule" and clocks["initial"]["due_date"] is None
    fu = clocks["followup"]
    assert fu["status"] == "verified" and fu["day_zero_local_date"] == "2026-12-15"
    assert date.fromisoformat(fu["due_date"]) == date(2026, 12, 30)
    assert fu["basis"]["assessment_source"] == "followup_segment" and fu["basis"]["assessment_revision"] == 2
    evaluate(clock, datetime(2026, 12, 17, 9, 0, tzinfo=UTC))
    fresh = login("proc.anna")  # the earlier session idles out across the simulated day
    assert not [a for a in fresh.get("/api/alerts").json() if a["case_id"] == cid and a["kind"] == "overdue"]


# --- Export signature integrity -----------------------------------------------------------------------------

def test_release_signature_must_belong_to_export_and_match_decision(login):
    proc, med, sup, cid, exp = _released_export(login)
    with get_sessionmaker()() as s:
        e = s.get(Export, exp["id"])
        good_sig = e.release_signature_id
        e.release_signature_id = s.query(MedicalAssessment).filter_by(case_id=cid).one().signature_id
        s.commit()
    r = proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    assert r.status_code == 409 and "Release signature" in r.text
    with get_sessionmaker()() as s:
        e = s.get(Export, exp["id"])
        e.release_signature_id = good_sig
        assert gateway.release_signature_valid(s, e)
        e.export_ref = "EXP-TAMPERED"  # decision payload no longer matches the export
        assert not gateway.release_signature_valid(s, e)
        s.rollback()


def test_tampered_export_xml_or_clock_coverage_is_never_transmitted(login):
    proc, med, sup, cid, exp = _released_export(login)
    with get_sessionmaker()() as s:
        e = s.get(Export, exp["id"])
        original_xml, original_sha = e.xml, e.sha256
        e.xml = e.xml.replace("SOH-", "SOH-9")
        e.sha256 = gateway.xml_contract.sha256(e.xml.encode("utf-8"))
        s.commit()
    r = proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    assert r.status_code == 409 and "does not match the current case" in r.text
    with get_sessionmaker()() as s:
        e = s.get(Export, exp["id"])
        e.xml, e.sha256 = original_xml, original_sha
        e.covered_clocks = []
        s.commit()
    r = proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    assert r.status_code == 409 and "reporting clocks changed" in r.text


# --- Reliable simulator handoff -----------------------------------------------------------------------------

def test_simulator_verifies_payload_hash_and_replays_idempotently(login):
    proc, med, sup, cid, exp = _released_export(login)
    with get_sessionmaker()() as s:
        xml = s.get(Export, exp["id"]).xml.encode("utf-8")
    _, sim = simulator_transport()
    digest = gateway.xml_contract.sha256(xml)
    bad = sim.post("/imports", content=xml, headers={"idempotency-key": "k-1", "x-payload-sha256": "0" * 64})
    assert bad.status_code == 422 and "SIM-INT-001" in bad.json()["errors"][0]
    first = sim.post("/imports", content=xml, headers={"idempotency-key": "k-2", "x-payload-sha256": digest})
    again = sim.post("/imports", content=xml, headers={"idempotency-key": "k-2", "x-payload-sha256": digest})
    assert first.json()["status"] == "accepted" and first.json()["payload_sha256"] == digest
    assert again.json()["replayed"] is True and again.json()["ack_id"] == first.json()["ack_id"]
    log = sim.get("/imports").json()["imports"]
    assert sum(1 for i in log if i["status"] == "accepted") == 1


def test_interrupted_send_is_resent_with_same_key_and_imported_once(login, clock):
    proc, med, sup, cid, exp = _released_export(login)
    transport, sim = simulator_transport()
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200
    with get_sessionmaker()() as s:
        claimed, _ = gateway._claim(s, 10)
        s.commit()
    att_id, xml, key, sha = claimed[0]
    status, body = gateway._send(xml, key, sha, transport)  # simulator accepts; worker "crashes" before recording
    assert status == "accepted"
    assert _attempts(exp["id"])[0][1] == "sending"
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 409  # in flight
    assert run_imports(transport) == 0  # not stale yet
    clock.advance(minutes=5)
    assert run_imports(transport) == 1
    att = _attempts(exp["id"])
    assert len(att) == 1 and att[0][1] == "accepted" and att[0][4] == sha
    c = case(proc, cid)
    assert c["case"]["status"] == "import_accepted"
    assert c["exports"][0]["attempts"][0]["simulator_ack_id"] == body["ack_id"]
    assert c["exports"][0]["attempts"][0]["simulator_response"]["replayed"] is True
    assert sum(1 for i in sim.get("/imports").json()["imports"] if i["status"] == "accepted") == 1


def test_simulator_outage_schedules_bounded_automatic_retries(login, clock):
    proc, med, sup, cid, exp = _released_export(login)
    transport, sim = simulator_transport()
    sim.put("/control", json={"mode": "error_next"})
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200
    run_imports(transport)
    att = _attempts(exp["id"])
    assert [a[1] for a in att] == ["error", "queued"] and att[1][2] is True
    assert att[1][3] == clock.at + timedelta(minutes=1)
    assert run_imports(transport) == 0  # backoff respected
    evaluate(clock, clock.at)
    failed = [a for a in proc.get("/api/alerts").json() if a["kind"] == "import_failed" and a["case_id"] == cid]
    assert failed and failed[0]["status"] == "open" and "automatic retry" in failed[0]["message"]
    clock.advance(minutes=2)
    run_imports(transport)
    assert [a[1] for a in _attempts(exp["id"])] == ["error", "accepted"]
    assert case(proc, cid)["case"]["status"] == "import_accepted"


def test_unconfirmed_ack_is_not_trusted_and_retries_are_capped(login, clock):
    proc, med, sup, cid, exp = _released_export(login)

    def no_echo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "accepted", "ack_id": "SIM-ACK-FAKE", "simulated": True})

    transport = httpx.MockTransport(no_echo)
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200
    for _ in range(6):
        run_imports(transport)
        clock.advance(minutes=20)
    att = _attempts(exp["id"])
    assert all(a[1] == "error" for a in att)
    assert len(att) == 4 and sum(1 for a in att if a[2]) == 3  # one manual + three automatic, then stop
    c = case(proc, cid)
    assert c["case"]["status"] == "released"
    assert c["exports"][0]["attempts"][0]["simulator_response"]["error"] == "ack_payload_hash_mismatch"
    assert all(k["completed_at"] is None for k in c["clocks"])
    # A manual retry is still possible after automatic retries are exhausted.
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200


def test_manual_submit_brings_scheduled_retry_forward(login, clock):
    proc, med, sup, cid, exp = _released_export(login)
    transport, sim = simulator_transport()
    sim.put("/control", json={"mode": "error_next"})
    proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    run_imports(transport)
    r = proc.post(f"/api/gateway/exports/{exp['id']}/submit")
    assert r.status_code == 200 and r.json()["attempt_no"] == 2
    assert run_imports(transport) == 1
    assert [a[1] for a in _attempts(exp["id"])] == ["error", "accepted"]


@pytest.mark.parametrize("path", ["/api/work/assign"])
def test_assignment_requires_csrf_and_auth(login, path):
    proc = login("proc.anna")
    r = proc.client.post(path, json={"kind": "intake", "id": 1, "assignee_id": None})
    assert r.status_code in (401, 403)
