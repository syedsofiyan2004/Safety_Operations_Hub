import json
import logging

import httpx
import pytest

from app.config import get_settings
from app.extraction import provider
from app.extraction.pseudonymise import project, restore
from app.extraction.schema import ExtractionOutput, anchor_output
from conftest import FIXTURES, dev_items_by_source, run_worker_extraction

DEV = FIXTURES / "synthetic/development/inputs/intake-development.jsonl"
GOOD = {
    "criteria": {"patient": {"status": "present", "evidence": "[PATIENT_1]"},
                 "reporter": {"status": "present", "evidence": "[REPORTER_1]"},
                 "suspect_product": {"status": "present", "evidence": "Biologic-Z"},
                 "adverse_event": {"status": "present", "evidence": "headache"}},
    "patient_token": {"value": "[PATIENT_1]", "evidence": "[PATIENT_1]"},
    "reporter_token": {"value": "[REPORTER_1]", "evidence": "[REPORTER_1]"},
    "suspect_product": {"value": "Biologic-Z", "evidence": "Biologic-Z"},
    "event_terms": [{"value": "headache", "evidence": "headache"}],
    "event_date": {"value": None, "evidence": ""},
    "uncertainty_notes": [],
}


def test_pseudonymisation_replaces_tokens_and_blocks_direct_identifiers():
    p = project("Caller R-SYN-012 reports P-SYN-012 experienced headache after Biologic-Z.")
    assert p.allowed and "P-SYN-012" not in p.text and "[PATIENT_1]" in p.text
    assert restore(p.text, p.mapping).startswith("Caller R-SYN-012")
    for text in ("Contact anna@example.org", "Call +41 79 123 45 67", "Herr Muster meldet", "born 1980",
                 "Name: X", "ID 12345678"):
        assert not project(text).allowed, text
    assert project("Event on 2026-11-30 after Biologic-X").allowed


def test_schema_rejects_ai_clinical_decisions():
    bad = dict(GOOD, seriousness="serious")
    with pytest.raises(Exception):
        ExtractionOutput.model_validate(bad)


def test_fabricated_evidence_is_downgraded_or_rejected():
    text = "Caller R-SYN-012 reports P-SYN-012 experienced headache after taking Biologic-Z."
    payload = json.loads(json.dumps(GOOD).replace("[PATIENT_1]", "P-SYN-012").replace("[REPORTER_1]", "R-SYN-012"))
    payload["criteria"]["adverse_event"]["evidence"] = "severe anaphylaxis"
    payload["event_date"] = {"value": "2026-11-30", "evidence": "on 30 November"}
    out, problems = anchor_output(ExtractionOutput.model_validate(payload), text)
    assert out["criteria"]["adverse_event"]["status"] == "uncertain"
    assert out["event_date"] is None
    assert len(problems) == 2


def _external(monkeypatch, handler):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    s = get_settings()
    monkeypatch.setattr(s, "extraction_mode", "external_dev")
    transport = httpx.MockTransport(handler)
    real = provider.call_anthropic
    monkeypatch.setattr(provider, "call_anthropic",
                        lambda text, model, base, timeout: real(text, model, base, timeout, transport=transport))


def _anthropic_reply(payload) -> httpx.Response:
    return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps(payload)}]})


def test_external_dev_success_uses_pseudonymised_payload(login, monkeypatch, tmp_path):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return _anthropic_reply(GOOD)

    _external(monkeypatch, handler)
    api = login("proc.anna")
    f = tmp_path / "one.jsonl"
    f.write_text(DEV.read_text(encoding="utf-8").splitlines()[11], encoding="utf-8")  # CALL-012
    api.upload(f, "envelope_jsonl")
    run_worker_extraction()
    item = dev_items_by_source(api)["CALL-012"]
    detail = api.get(f"/api/intake/items/{item['id']}").json()
    run = detail["latest_extraction"]
    assert run["status"] == "succeeded" and run["development_only"] is True
    assert run["suggestions"]["patient_token"]["value"] == "P-SYN-012"
    body = sent[0]["messages"][0]["content"]
    assert "P-SYN-012" not in body and "R-SYN-012" not in body and "[PATIENT_1]" in body
    assert item["screening_category"] == "potential"


@pytest.mark.parametrize("handler,expected", [
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("t")), "timeout"),
    (lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": "not json at all"}]}), "invalid_output"),
    (lambda r: _anthropic_reply(dict(GOOD, causality="related")), "invalid_output"),
    (lambda r: httpx.Response(500, json={}), "provider_error"),
])
def test_external_failures_keep_item_visible_as_uncertain(login, monkeypatch, tmp_path, handler, expected):
    _external(monkeypatch, handler)
    api = login("proc.anna")
    f = tmp_path / "one.jsonl"
    f.write_text(DEV.read_text(encoding="utf-8").splitlines()[11], encoding="utf-8")
    api.upload(f, "envelope_jsonl")
    run_worker_extraction()
    item = dev_items_by_source(api)["CALL-012"]
    assert item["extraction_status"] == expected
    assert item["status"] == "in_review" and item["screening_category"] == "uncertain"


def test_policy_block_makes_no_external_call(login, monkeypatch, tmp_path):
    calls = []
    _external(monkeypatch, lambda r: calls.append(r) or _anthropic_reply(GOOD))
    api = login("proc.anna")
    api.upload(FIXTURES / "synthetic/adapters/social-vendor.json", "social_vendor_json")
    run_worker_extraction()
    item = dev_items_by_source(api)["SOC-A-303"]  # contains an email address
    assert item["extraction_status"] == "policy_blocked"
    assert item["screening_category"] == "uncertain" and item["status"] == "in_review"
    assert len(calls) == 2  # the two other posts only


def test_approved_mode_fails_closed_when_provider_unverified(login, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "extraction_mode", "approved")
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    run_worker_extraction()
    items = dev_items_by_source(api).values()
    assert all(i["extraction_status"] == "policy_blocked" and i["status"] == "in_review" for i in items)


def test_fixture_mode_makes_no_network_calls_and_logs_no_narrative(login, monkeypatch, caplog):
    def boom(*a, **k):
        raise AssertionError("network call attempted in fixture mode")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)
    caplog.set_level(logging.DEBUG)
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    assert run_worker_extraction() == 12
    logs = caplog.text
    for line in DEV.read_text(encoding="utf-8").splitlines():
        narrative = json.loads(line)["narrative"]
        assert narrative[:30] not in logs
