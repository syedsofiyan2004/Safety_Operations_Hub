import json

from conftest import FIXTURES, PASSWORD, dev_items_by_source, run_worker_extraction

DEV = FIXTURES / "synthetic/development/inputs/intake-development.jsonl"
LABELS = FIXTURES / "synthetic/development/labels/expected-review-development.json"
ADAPTERS = FIXTURES / "synthetic/adapters"


def test_development_batch_reconciles_with_exact_repeat(login):
    api = login("proc.anna")
    r = api.upload(DEV, "envelope_jsonl")
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["rows_received"], b["accepted"], b["exact_repeats"], b["quarantined"]) == (13, 12, 1, 0)
    assert b["reconciled"] is True
    items = dev_items_by_source(api)
    assert len(items) == 12
    assert {i["channel"] for i in items.values()} == {"email", "call_transcript", "crm_export", "social_vendor", "sales_report"}
    assert {i["language"] for i in items.values()} == {"de", "fr", "it", "en", "es"}
    # Re-importing the same file: all rows are exact source repeats, nothing lost, nothing duplicated.
    b2 = api.upload(DEV, "envelope_jsonl").json()
    assert (b2["accepted"], b2["exact_repeats"], b2["reconciled"]) == (0, 13, True)


def test_receipt_evidence_preserved_and_not_replaced_by_handover_or_import(login):
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    items = dev_items_by_source(api)
    e1 = items["EMAIL-001"]
    assert e1["company_received_at"].startswith("2026-12-01T07:00:00")  # 08:00+01:00
    assert e1["safety_received_at"].startswith("2026-12-12T08:00:00")
    assert e1["receipt_status"] == "source_timestamp"
    assert items["SOC-009"]["receipt_status"] == "unknown"
    assert items["SOC-009"]["company_received_at"] is None and items["SOC-009"]["urgent"] is True
    detail = api.get(f"/api/intake/items/{e1['id']}").json()
    assert json.loads(detail["item"]["raw_record"])["narrative"].startswith("Meldung von R-SYN-001")


def test_malformed_conflicting_and_unsynthetic_rows_are_quarantined_not_lost(login, tmp_path):
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    bad = tmp_path / "bad.jsonl"
    good = json.loads(DEV.read_text(encoding="utf-8").splitlines()[0])
    conflicting = dict(good, narrative=good["narrative"] + " (edited)")
    lines = [
        "{not json",
        json.dumps({"source_id": "X-1", "channel": "fax", "language": "en", "narrative": "x", "synthetic": True}),
        json.dumps({"source_id": "X-2", "channel": "email", "language": "en", "narrative": "y", "synthetic": False}),
        json.dumps({"source_id": "", "channel": "email", "language": "en", "narrative": "z", "synthetic": True}),
        json.dumps(conflicting),
        json.dumps({"source_id": "X-3", "channel": "email", "language": "en", "company_received_at": "2026-12-15T10:00:00",
                    "narrative": "R-SYN-9 P-SYN-9 rash Biologic-X", "synthetic": True}),
    ]
    bad.write_text("\n".join(lines), encoding="utf-8")
    b = api.upload(bad, "envelope_jsonl").json()
    assert (b["rows_received"], b["accepted"], b["quarantined"], b["reconciled"]) == (6, 1, 5, True)
    q = api.get("/api/intake/quarantine").json()
    assert {x["error_code"] for x in q} == {"malformed_json", "unknown_channel", "not_marked_synthetic",
                                            "missing_source_id", "conflicting_source_id"}
    x3 = dev_items_by_source(api)["X-3"]
    assert x3["receipt_status"] == "ambiguous_offset" and x3["urgent"]
    # Resolution needs a signed authorised disposition (reason + password + kind).
    assert api.post(f"/api/intake/quarantine/{q[0]['id']}/resolve", {
        "resolution": "short", "resolution_kind": "authorised_disposition", "password": PASSWORD}).status_code == 422
    assert api.post(f"/api/intake/quarantine/{q[0]['id']}/resolve", {
        "resolution": "Confirmed corrupt export line; vendor re-send requested",
        "resolution_kind": "authorised_disposition"}).status_code == 422
    r = api.post(f"/api/intake/quarantine/{q[0]['id']}/resolve", {
        "resolution": "Confirmed corrupt export line; vendor re-send requested",
        "resolution_kind": "authorised_disposition", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["resolved_by"] == api.user["id"]
    assert r.json()["resolution_kind"] == "authorised_disposition" and r.json()["signature_id"]


def test_all_channel_adapters(login):
    api = login("proc.anna")
    expected = {
        "crm-export.csv": ("crm_csv", 5, 3, 2),
        "sales-forms.csv": ("sales_form_csv", 3, 3, 0),
        "social-vendor.json": ("social_vendor_json", 4, 3, 1),
        "call-transcripts.txt": ("call_transcript_txt", 3, 2, 1),
        "email-501.eml": ("email_eml", 1, 1, 0),
    }
    for name, (adapter, rows, accepted, quarantined) in expected.items():
        b = api.upload(ADAPTERS / name, adapter).json()
        assert (b["rows_received"], b["accepted"], b["quarantined"], b["reconciled"]) == (rows, accepted, quarantined, True), name
    items = dev_items_by_source(api)
    assert items["SF-202"]["receipt_status"] == "date_only"
    assert items["CRM-A-103"]["receipt_status"] == "ambiguous_offset"
    assert items["EMAIL-A-501"]["company_received_at"].startswith("2026-12-11T17:45")
    assert items["CALL-A-401"]["language"] == "de"


def test_future_receipt_flagged(login, tmp_path):
    api = login("proc.anna")
    f = tmp_path / "future.jsonl"
    f.write_text(json.dumps({"source_id": "F-1", "channel": "email", "language": "en",
                             "company_received_at": "2027-01-10T10:00:00+01:00", "narrative": "x", "synthetic": True}))
    api.upload(f, "envelope_jsonl")
    assert dev_items_by_source(api)["F-1"]["receipt_status"] == "implausible_future"


def test_screening_matches_development_expectations_and_never_excludes(login):
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    assert run_worker_extraction() == 12
    items = dev_items_by_source(api)
    labels = json.loads(LABELS.read_text(encoding="utf-8"))["review_expectations"]
    mismatches = []
    for lab in labels:
        it = items[lab["source_id"]]
        assert it["status"] == "in_review"  # nothing auto-excluded or auto-closed
        if it["screening_category"] != lab["expected_review_queue"]:
            mismatches.append((lab["source_id"], it["screening_category"], lab["expected_review_queue"]))
    assert mismatches == []
    inj = api.get(f"/api/intake/items/{items['EMAIL-011']['id']}").json()
    notes = inj["latest_extraction"]["suggestions"]["uncertainty_notes"]
    assert any("Instruction-like text" in n for n in notes)
    assert inj["item"]["status"] == "in_review"
