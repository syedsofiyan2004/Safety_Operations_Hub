from datetime import date

from app.db import get_sessionmaker
from app.gateway import service as gateway
from conftest import FIXTURES, PASSWORD, dev_items_by_source, full_criteria, run_worker_extraction, simulator_transport

DEV = FIXTURES / "synthetic/development/inputs/intake-development.jsonl"


def setup_dev(api):
    api.upload(DEV, "envelope_jsonl")
    run_worker_extraction()
    return dev_items_by_source(api)


def create_email001_case(api, items):
    it = items["EMAIL-001"]
    body = {
        "expected_version": it["version"],
        "fields": {"patient_token": "P-SYN-001", "reporter_token": "R-SYN-001", "suspect_product": "Biologic-X",
                   "event_terms": ["Hautausschlag"], "event_date_text": "30. November"},
        "criteria": full_criteria(api.get(f"/api/intake/items/{it['id']}").json()["item"]["narrative"],
                                  "P-SYN-001", "R-SYN-001", "Biologic-X", "Hautausschlag"),
        "reason": "All four criteria verified against original German email",
    }
    r = api.post(f"/api/intake/items/{it['id']}/create-case", body)
    assert r.status_code == 200, r.text
    return r.json()["case_id"]


def case(api, cid):
    return api.get(f"/api/cases/{cid}").json()


def run_imports(transport):
    with get_sessionmaker()() as s:
        n = gateway.process_queued(s, transport=transport)
        s.commit()
    return n


def test_full_case_workflow_to_simulated_ack_with_rejection_and_retry(login):
    proc, med, sup = login("proc.anna"), login("med.rhea"), login("sup.lena")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    c = case(proc, cid)
    clk = c["clocks"][0]
    assert clk["status"] == "provisional" and clk["day_zero_local_date"] == "2026-12-01"
    assert clk["due_date"] == "2026-12-16"  # conservative exposure before assessment

    # Cross-channel, cross-language duplicate source linked; both sources retained; clock not reset.
    call2 = proc.get("/api/intake/items").json()
    call2 = next(i for i in call2 if i["source_id"] == "CALL-002")
    narrative = proc.get(f"/api/intake/items/{call2['id']}").json()["item"]["narrative"]
    r = proc.post(f"/api/intake/items/{call2['id']}/link", {
        "expected_version": call2["version"], "case_id": cid, "expected_case_revision": 1,
        "link_type": "duplicate_source",
        "criteria": full_criteria(narrative, "P-SYN-001", "R-SYN-002", "Biologic-X", "éruption cutanée"),
        "reason": "Same patient/product/event reported by call centre"})
    assert r.status_code == 200, r.text
    c = case(proc, cid)
    assert len(c["sources"]) == 2 and c["case"]["current_revision"] == 2
    assert c["clocks"][0]["day_zero_local_date"] == "2026-12-01"

    # Verification: wrong password rejected; correct password signs revision 2.
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 2, "password": "wrong"}).status_code == 403
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 2, "password": PASSWORD}).status_code == 200

    # Processor and supervisor cannot record medical assessment.
    assessment = {"expected_revision": 2, "seriousness": "serious", "seriousness_criteria": ["other_medically_important"],
                  "expectedness": "unexpected", "causality": "related",
                  "rationale": "Synthetic test rationale for reviewer decision", "password": PASSWORD}
    assert proc.post(f"/api/cases/{cid}/medical-assessment", assessment).status_code == 403
    assert sup.post(f"/api/cases/{cid}/medical-assessment", assessment).status_code == 403
    r = med.post(f"/api/cases/{cid}/medical-assessment", assessment)
    assert r.status_code == 200 and r.json()["status"] == "assessed"
    c = case(proc, cid)
    clk = c["clocks"][0]
    assert clk["status"] == "verified" and clk["due_date"] == "2026-12-16"

    # Export, release (supervisor only), submit, simulated rejection then retry to ACK.
    exp = proc.post(f"/api/cases/{cid}/exports", {"expected_revision": 2}).json()
    assert exp["validation_status"] == "valid_demo_contract", exp["validation_errors"]
    assert proc.post(f"/api/gateway/exports/{exp['id']}/release", {"password": PASSWORD}).status_code == 403
    assert sup.post(f"/api/gateway/exports/{exp['id']}/release", {"password": PASSWORD}).status_code == 200
    transport, sim = simulator_transport()
    sim.put("/control", json={"mode": "reject_next"})
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 409  # one in progress
    run_imports(transport)
    c = case(proc, cid)
    assert c["exports"][0]["attempts"][0]["status"] == "rejected"
    assert c["case"]["status"] == "released" and c["clocks"][0]["completed_at"] is None
    queue = proc.get("/api/ops/queue").json()
    assert any(q["ref"] == c["case"]["case_ref"] and "retry" in q["next_action"] for q in queue)
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 200
    run_imports(transport)
    c = case(proc, cid)
    atts = c["exports"][0]["attempts"]
    assert [a["status"] for a in atts] == ["rejected", "accepted"] and atts[1]["simulated"] is True
    assert atts[1]["simulator_ack_id"].startswith("SIM-ACK-")
    assert c["case"]["status"] == "import_accepted"
    assert c["clocks"][0]["completion_basis"] == "simulated_import_ack"
    assert proc.post(f"/api/gateway/exports/{exp['id']}/submit").status_code == 409


def test_material_change_invalidates_signatures_and_requires_reverification(login):
    proc, med = login("proc.anna"), login("med.rhea")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD})
    assert case(proc, cid)["case"]["status"] == "verified"
    fields = {"patient_token": "P-SYN-001", "reporter_token": "R-SYN-001", "suspect_product": "Biologic-X",
              "event_terms": ["Hautausschlag"], "event_date_text": None}
    r = proc.post(f"/api/cases/{cid}/revise", {"expected_revision": 1, "fields": fields,
                                               "reason": "Event date removed pending confirmation"})
    assert r.status_code == 200 and r.json()["status"] == "open"
    c = case(proc, cid)
    sig = next(s for s in c["signatures"] if s["meaning"] == "case_verification")
    assert sig["record_revision"] == 1 and sig["applies_to_current_revision"] is False
    # Medical reviewer cannot assess an unverified revision.
    r = med.post(f"/api/cases/{cid}/medical-assessment", {
        "expected_revision": 2, "seriousness": "non_serious", "expectedness": "expected", "causality": "unassessable",
        "rationale": "Synthetic rationale text here", "password": PASSWORD})
    assert r.status_code == 409
    # Stale revision is refused (optimistic concurrency).
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD}).status_code == 409


def test_fabricated_identifiers_and_unanchored_evidence_rejected(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    it = items["EMAIL-001"]
    narrative = proc.get(f"/api/intake/items/{it['id']}").json()["item"]["narrative"]
    base = {"expected_version": it["version"],
            "fields": {"patient_token": "P-SYN-999", "reporter_token": "R-SYN-001", "suspect_product": "Biologic-X",
                       "event_terms": ["Hautausschlag"]},
            "criteria": full_criteria(narrative, "P-SYN-001", "R-SYN-001", "Biologic-X", "Hautausschlag"),
            "reason": "Attempt with an invented patient token"}
    assert proc.post(f"/api/intake/items/{it['id']}/create-case", base).status_code == 422
    base["fields"]["patient_token"] = "P-SYN-001"
    base["fields"]["event_date_text"] = "2026-11-30"
    assert proc.post(f"/api/intake/items/{it['id']}/create-case", base).status_code == 422
    base["fields"]["event_date_text"] = None
    base["criteria"]["adverse_event"]["evidence"] = "anaphylaxis"
    assert proc.post(f"/api/intake/items/{it['id']}/create-case", base).status_code == 422


def test_split_criteria_day_zero_and_followup_clock(login):
    proc, med = login("proc.anna"), login("med.rhea")
    items = setup_dev(proc)
    s5 = items["SALES-005"]
    n5 = proc.get(f"/api/intake/items/{s5['id']}").json()["item"]["narrative"]
    crit5 = full_criteria(n5, "P-SYN-005", "R-SYN-005", "suspect product", "nausea")
    crit5["suspect_product"] = {"status": "absent", "evidence": ""}
    r = proc.post(f"/api/intake/items/{s5['id']}/create-case", {
        "expected_version": s5["version"],
        "fields": {"patient_token": "P-SYN-005", "reporter_token": "R-SYN-005", "event_terms": ["nausea"]},
        "criteria": crit5, "reason": "Incomplete: product unknown, awaiting follow-up"})
    cid = r.json()["case_id"]
    c = case(proc, cid)
    assert c["clocks"][0]["status"] == "awaiting_criteria"
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD}).status_code == 409
    e6 = items["EMAIL-006"]
    n6 = proc.get(f"/api/intake/items/{e6['id']}").json()["item"]["narrative"]
    r = proc.post(f"/api/intake/items/{e6['id']}/link", {
        "expected_version": e6["version"], "case_id": cid, "expected_case_revision": 1,
        "link_type": "additional_information",
        "criteria": full_criteria(n6, "P-SYN-005", "R-SYN-005", "Biologic-Y", "nausea"),
        "reason": "Follow-up email supplies the suspect product"})
    assert r.status_code == 200, r.text
    c = case(proc, cid)
    assert c["clocks"][0]["day_zero_local_date"] == "2026-12-13"
    assert len(c["clock_history"]) == 1  # earlier 'awaiting_criteria' row retained

    # Follow-up changing seriousness gets its own clock; initial preserved.
    cid1 = create_email001_case(proc, items)
    proc.post(f"/api/cases/{cid1}/verify", {"expected_revision": 1, "password": PASSWORD})
    med.post(f"/api/cases/{cid1}/medical-assessment", {
        "expected_revision": 1, "seriousness": "non_serious", "expectedness": "unexpected", "causality": "related",
        "rationale": "Synthetic initial assessment", "password": PASSWORD})
    assert case(proc, cid1)["clocks"][0]["status"] == "no_pilot_rule"
    c7 = next(i for i in proc.get("/api/intake/items").json() if i["source_id"] == "CALL-007")
    n7 = proc.get(f"/api/intake/items/{c7['id']}").json()["item"]["narrative"]
    r = proc.post(f"/api/intake/items/{c7['id']}/link", {
        "expected_version": c7["version"], "case_id": cid1, "expected_case_revision": 1, "link_type": "followup",
        "criteria": full_criteria(n7, "P-SYN-001", "R-SYN-001", "Biologic-X", "hospitalisation"),
        "reason": "Caller reports hospitalisation linked to the rash"})
    assert r.status_code == 200
    assert proc.post(f"/api/cases/{cid1}/followup-decision", {
        "expected_revision": 2, "intake_item_id": c7["id"], "changes_seriousness": True,
        "rationale": "Processor attempt", "password": PASSWORD}).status_code == 403
    r = med.post(f"/api/cases/{cid1}/followup-decision", {
        "expected_revision": 2, "intake_item_id": c7["id"], "changes_seriousness": True,
        "rationale": "Hospitalisation reported: seriousness changes", "password": PASSWORD})
    assert r.status_code == 200, r.text
    c = case(proc, cid1)
    by_type = {k["clock_type"]: k for k in c["clocks"]}
    assert by_type["initial"]["day_zero_local_date"] == "2026-12-01"
    assert by_type["followup"]["day_zero_local_date"] == "2026-12-15"
    assert by_type["followup"]["status"] == "provisional"
    assert date.fromisoformat(by_type["followup"]["due_date"]) == date(2026, 12, 30)


def test_exclusion_requires_reason_and_signature_and_is_reviewable(login):
    proc, sup = login("proc.anna"), login("sup.lena")
    items = setup_dev(proc)
    crm8 = items["CRM-008"]
    url = f"/api/intake/items/{crm8['id']}/exclude"
    assert proc.post(url, {"expected_version": crm8["version"], "reason": "no", "password": PASSWORD}).status_code == 422
    assert proc.post(url, {"expected_version": crm8["version"], "reason": "Service-hours enquiry; no AE",
                           "password": "bad"}).status_code == 403
    r = proc.post(url, {"expected_version": crm8["version"], "reason": "Service-hours enquiry; no adverse event",
                        "password": PASSWORD})
    assert r.status_code == 200 and r.json()["status"] == "excluded"
    d = proc.get(f"/api/intake/items/{crm8['id']}").json()
    assert d["signatures"][0]["meaning"] == "intake_exclusion"
    assert d["item"]["disposition_reason"].startswith("Service-hours")
    assert proc.post(f"/api/intake/items/{crm8['id']}/reopen",
                     {"expected_version": d["item"]["version"], "reason": "QA review of exclusion"}).status_code == 403
    assert sup.post(f"/api/intake/items/{crm8['id']}/reopen",
                    {"expected_version": d["item"]["version"], "reason": "QA review of exclusion"}).status_code == 200


def test_receipt_correction_is_audited_and_creates_new_case_revision(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD})
    it = proc.get(f"/api/intake/items/{items['EMAIL-001']['id']}").json()["item"]
    r = proc.post(f"/api/intake/items/{it['id']}/correct-receipt", {
        "expected_version": it["version"], "company_received_at": "2026-11-30T17:10:00+01:00",
        "evidence_reference": "Original mailbox header in forwarded chain",
        "reason": "Earlier receipt found in the original email chain"})
    assert r.status_code == 200, r.text
    c = case(proc, cid)
    assert c["case"]["current_revision"] == 2 and c["case"]["status"] == "open"
    assert c["clocks"][0]["day_zero_local_date"] == "2026-11-30"
    d = proc.get(f"/api/intake/items/{it['id']}").json()
    assert d["receipt_corrections"][0]["previous_status"] == "source_timestamp"
    assert d["item"]["original_company_received_raw"] == "2026-12-01T08:00:00+01:00"


def test_duplicate_candidates_explainable_and_human_decided(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    data = proc.get("/api/duplicates").json()
    pairs = {frozenset((c["left"]["source_id"], c["right"]["source_id"])): c for c in data["candidates"]}
    assert frozenset(("EMAIL-001", "CALL-002")) in pairs
    assert frozenset(("EMAIL-001", "SALES-010")) not in pairs
    assert frozenset(("EMAIL-001", "CRM-003")) not in pairs
    cand = pairs[frozenset(("EMAIL-001", "CALL-002"))]
    assert any("same patient token" in s for s in cand["features"]["signals"])
    r = proc.post(f"/api/duplicates/{cand['id']}/decide", {"decision": "confirmed_same_case",
                                                           "reason": "Same patient, product, event and date"})
    assert r.status_code == 200
    after = dev_items_by_source(proc)
    assert after["EMAIL-001"]["status"] == "in_review" and after["CALL-002"]["status"] == "in_review"  # no auto-merge
