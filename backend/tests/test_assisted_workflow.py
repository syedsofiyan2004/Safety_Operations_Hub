"""Receipt-evidence consistency, manual-versus-assisted timing, KPIs and evidence packs."""
import hashlib
import io
import json
import zipfile
from datetime import timedelta

from app import timings
from app.db import get_sessionmaker
from app.models import IntakeItem, TaskTiming
from conftest import PASSWORD, dev_items_by_source, full_criteria, run_worker_extraction
from test_workflow import create_email001_case, setup_dev

NARR = "Reporter R-SYN-{n} says patient P-SYN-{n} had a headache after taking Biologic-X."


def _row(source_id, n, company, safety, **extra):
    return json.dumps({"source_id": source_id, "channel": "email", "language": "en", "company_received_at": company,
                       "safety_received_at": safety,
                       "receipt_evidence": {"kind": "synthetic_source_metadata", "reference": f"{source_id}-receipt"},
                       "narrative": NARR.format(n=n), "synthetic": True} | extra)


def _upload(api, tmp_path, *rows):
    f = tmp_path / "rows.jsonl"
    f.write_text("\n".join(rows), encoding="utf-8")
    api.upload(f, "envelope_jsonl")
    run_worker_extraction()
    return dev_items_by_source(api)


def _create_case(api, item, n):
    detail = api.get(f"/api/intake/items/{item['id']}").json()["item"]
    r = api.post(f"/api/intake/items/{item['id']}/create-case", {
        "expected_version": detail["version"],
        "fields": {"patient_token": f"P-SYN-{n}", "reporter_token": f"R-SYN-{n}", "suspect_product": "Biologic-X",
                   "event_terms": ["headache"]},
        "criteria": full_criteria(detail["narrative"], f"P-SYN-{n}", f"R-SYN-{n}", "Biologic-X", "headache"),
        "reason": "All four criteria verified against the synthetic source"})
    assert r.status_code == 200, r.text
    return r.json()["case_id"]


def test_safety_handover_earlier_than_receipt_is_conservative_and_blocks_export(login, tmp_path):
    proc = login("proc.anna")
    items = _upload(proc, tmp_path, _row("HAND-1", 101, "2026-12-10T09:00:00+01:00", "2026-12-08T09:00:00+01:00"))
    it = items["HAND-1"]
    assert it["urgent"] is True
    assert any("later than Safety handover" in r for r in it["screening_reasons"])
    q = next(r for r in proc.get("/api/ops/queue").json() if r["ref"] == it["item_ref"])
    assert q["due_at"].startswith("2026-12-09T08:00")  # 24h from the earlier Safety handover, not the receipt
    cid = _create_case(proc, it, 101)
    c = proc.get(f"/api/cases/{cid}").json()
    clk = c["clocks"][0]
    assert clk["day_zero_local_date"] == "2026-12-08"
    assert {v["receipt_source"] for v in clk["basis"]["criteria_first_receipt"].values()} == {"safety_handover_earlier"}
    assert any("later than the Safety handover" in b for b in c["export_blockers"])

    detail = proc.get(f"/api/intake/items/{it['id']}").json()["item"]
    body = {"expected_version": detail["version"], "evidence_reference": "Mailbox header",
            "reason": "Receipt evidence re-checked against the mailbox"}
    late = proc.post(f"/api/intake/items/{it['id']}/correct-receipt", body | {"company_received_at": "2026-12-09T09:00:00+01:00"})
    assert late.status_code == 422  # a company receipt cannot postdate the Safety handover
    ok = proc.post(f"/api/intake/items/{it['id']}/correct-receipt", body | {"company_received_at": "2026-12-07T16:00:00+01:00"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["urgent"] is False
    assert not any("Safety handover" in r for r in ok.json()["screening_reasons"])
    c = proc.get(f"/api/cases/{cid}").json()
    assert c["clocks"][0]["day_zero_local_date"] == "2026-12-07"
    assert not any("Safety handover" in b for b in c["export_blockers"])


def test_unresolved_receipts_block_export_and_correction_rescreens(login, tmp_path):
    proc = login("proc.anna")
    items = _upload(proc, tmp_path,
                    _row("FUT-1", 102, "2027-03-01T09:00:00+01:00", "2026-12-15T09:00:00+01:00"),
                    _row("UNK-1", 103, None, "2026-12-15T09:00:00+01:00"))
    fut = items["FUT-1"]
    assert fut["receipt_status"] == "implausible_future" and fut["screening_category"] == "potential_urgent_date"
    cid = _create_case(proc, fut, 102)
    blockers = proc.get(f"/api/cases/{cid}").json()["export_blockers"]
    assert any("implausible_future" in b for b in blockers)

    unk = items["UNK-1"]
    assert unk["urgent"] is True and any("company receipt unknown" in r for r in unk["screening_reasons"])
    d = proc.get(f"/api/intake/items/{unk['id']}").json()["item"]
    r = proc.post(f"/api/intake/items/{unk['id']}/correct-receipt", {
        "expected_version": d["version"], "company_received_at": "2026-12-15T08:00:00+01:00",
        "evidence_reference": "Call log", "reason": "Receipt time recovered from the call log"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["urgent"] is False and after["screening_category"] == "potential"
    assert not any("company receipt unknown" in x for x in after["screening_reasons"])


def test_non_timestamp_safety_receipt_is_preserved_and_flagged(login, tmp_path):
    proc = login("proc.anna")
    items = _upload(proc, tmp_path, _row("SDATE-1", 104, "2026-12-14T09:00:00+01:00", "2026-12-15"))
    d = proc.get(f"/api/intake/items/{items['SDATE-1']['id']}").json()["item"]
    assert d["original_safety_received_raw"] == "2026-12-15" and d["safety_receipt_status"] == "date_only"
    assert d["safety_received_at"] is None
    assert any("handover delay cannot be measured" in r for r in d["screening_reasons"])


def test_timing_study_assigns_arms_masks_manual_and_completes_on_disposition(login, clock, monkeypatch):
    proc = login("proc.anna")
    items = setup_dev(proc)
    monkeypatch.setattr(timings.secrets, "choice", lambda seq: "manual")
    it = items["EMAIL-001"]
    t = proc.post(f"/api/intake/items/{it['id']}/timing/start")
    assert t.status_code == 200 and t.json()["mode"] == "manual" and "random" in t.json()["assignment_basis"]
    d = proc.get(f"/api/intake/items/{it['id']}").json()
    assert d["manual_timing"] is True and d["latest_extraction"]["suggestions"] is None
    assert d["item"]["screening_category"].startswith("hidden")
    listed = next(i for i in proc.get("/api/intake/items").json() if i["id"] == it["id"])
    assert listed["screening_category"].startswith("hidden")
    assert next(r for r in proc.get("/api/ops/queue").json() if r["id"] == it["id"] and r["kind"] == "intake")["stage"].startswith("hidden")
    # Another user still sees the suggestions; a second concurrent session is refused.
    assert login("proc.ben").get(f"/api/intake/items/{it['id']}").json()["latest_extraction"]["suggestions"]
    assert proc.post(f"/api/intake/items/{items['CALL-002']['id']}/timing/start").status_code == 409

    clock.at = clock.at + timedelta(seconds=95)
    create_email001_case(proc, dev_items_by_source(proc))
    assert proc.get("/api/intake/timing/current").json() is None
    with get_sessionmaker()() as s:
        done = s.get(TaskTiming, t.json()["id"])
        assert done.status == "completed" and done.wall_ms == 95000 and done.outcome == "case_created"
        assert done.corrections is not None
    assert proc.post(f"/api/intake/timings/{t.json()['id']}/active", {"active_ms": 500000}).json()["active_ms"] == 95000
    assert proc.post(f"/api/intake/timings/{t.json()['id']}/active", {"active_ms": 1}).status_code == 409
    # Arms are balanced per user: the next session (server-picked, untimed item) is assisted and shows suggestions.
    t2 = proc.post("/api/intake/timing/next").json()
    assert t2["mode"] == "assisted" and t2["intake_item_id"] != it["id"]
    assert proc.get(f"/api/intake/items/{t2['intake_item_id']}").json()["latest_extraction"]["suggestions"]
    assert proc.post(f"/api/intake/items/{it['id']}/timing/start").status_code == 409  # already timed / dispositioned
    assert proc.post(f"/api/intake/timings/{t2['id']}/abandon", {"reason": "interrupted by phone call"}).status_code == 200
    kpi = proc.get("/api/ops/metrics").json()["processor_effort"]
    assert kpi["status"] == "insufficient_sample" and kpi["effort_reduction"] is None
    assert kpi["arms"]["manual"]["completed"] == 1 and kpi["abandoned"] == 1


def test_effort_kpi_computation_on_complete_samples(login, clock):
    proc = login("proc.anna")
    items = setup_dev(proc)
    item_id = items["EMAIL-001"]["id"]
    with get_sessionmaker()() as s:
        uid = proc.user["id"]
        for i in range(10):
            for mode, secs in (("manual", 100 + i), ("assisted", 50 + i)):
                s.add(TaskTiming(user_id=uid, intake_item_id=item_id, task_type=timings.TASK, mode=mode,
                                 assignment_basis="test", status="completed", started_at=clock.at,
                                 completed_at=clock.at, wall_ms=secs * 1000))
        s.commit()
        kpi = timings.kpi(s)
    assert kpi["status"] == "measured" and kpi["basis"] == "server wall time"
    assert kpi["effort_reduction"] == round((104.5 - 54.5) / 104.5, 3)
    lo, hi = kpi["effort_reduction_ci95"]
    assert 0.4 < lo <= kpi["effort_reduction"] <= hi and kpi["target_met"] is True


def test_metrics_report_measured_handover_triage_exclusion_and_duplicates(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    m = proc.get("/api/ops/metrics").json()
    hd = m["handover_delay"]
    assert hd["measured_items"] >= 1 and hd["over_72h"] >= 1  # EMAIL-001: 11 days to Safety
    assert hd["by_channel"]["email"]["n"] >= 1
    assert m["auto_excluded"] == 0
    crm8 = items["CRM-008"]
    proc.post(f"/api/intake/items/{crm8['id']}/exclude", {"expected_version": crm8["version"],
                                                          "reason": "Service-hours enquiry; no adverse event",
                                                          "password": PASSWORD})
    cand = proc.get("/api/duplicates").json()["candidates"][0]
    proc.post(f"/api/duplicates/{cand['id']}/decide", {"decision": "confirmed_same_case",
                                                       "reason": "Same patient, product, event and date"})
    create_email001_case(proc, dev_items_by_source(proc))
    m = proc.get("/api/ops/metrics").json()
    assert m["auto_excluded"] == 0 and proc.get("/api/ops/overview").json()["reconciliation"]["auto_excluded"] == 0
    assert m["duplicate_decisions"]["confirmed"] == 1 and m["duplicate_decisions"]["candidate_precision"] == 1.0
    t = m["triage_24h"]
    assert t["items"]["measured"] >= 2 and t["items"]["late"] >= 1  # EMAIL-001 received 1 Dec, triaged 16 Dec
    assert t["cases_with_day_zero"] == 1 and t["triaged_late"] == 1


def _zip(resp):
    z = zipfile.ZipFile(io.BytesIO(resp.content))
    manifest = json.loads(z.read("MANIFEST.json"))
    for f in manifest["files"]:
        assert hashlib.sha256(z.read(f["path"])).hexdigest() == f["sha256"], f["path"]
    assert hashlib.sha256(resp.content).hexdigest() == resp.headers["x-content-sha256"]
    return z, manifest


def test_case_and_inspection_evidence_packs_are_hashed_and_audited(login):
    proc, auditor = login("proc.anna"), login("audit.ida")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    r = proc.post(f"/api/cases/{cid}/evidence-pack")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z, manifest = _zip(r)
    names = set(z.namelist())
    assert manifest["scope"] == "case" and "SYNTHETIC DATA ONLY" in manifest["label"]
    for required in ("SUMMARY.json", "revisions.json", "clocks.json", "signatures.json", "audit_events.json",
                     "audit_chain_verification.json", "duplicate_decisions.json"):
        assert required in names, required
    assert any(n.endswith("/extraction_runs.json") for n in names)
    summary = json.loads(z.read("SUMMARY.json"))
    assert summary["sources"][0]["source_id"] == "EMAIL-001" and summary["simulated_import_accepted"] is False
    assert json.loads(z.read("audit_chain_verification.json"))["valid"] is True

    assert proc.post("/api/inspection-pack").status_code == 403
    r = auditor.post("/api/inspection-pack")
    assert r.status_code == 200
    z, manifest = _zip(r)
    for required in ("kpi_metrics.json", "reconciliation.json", "signature_register.csv", "clock_register.csv",
                     "configuration_history.json", "exclusions.csv", "quarantine.csv", "alerts.csv",
                     "task_timings.csv", "audit_chain_verification.json"):
        assert required in z.namelist(), required
    events = auditor.get("/api/audit", params={"action": "evidence_pack_generated"}).json()
    assert {e["after"]["zip_sha256"] for e in events} >= {r.headers["x-content-sha256"]}
