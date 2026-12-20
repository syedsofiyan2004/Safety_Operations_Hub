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
    monkeypatch.setattr(get_settings(), "extraction_mode", "external_dev")
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(handler))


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
    assert run["fallback_used"] is False and run["external_status"] == "succeeded"
    assert run["agreement"]["all_agree"] is True
    assert {c["source"] for c in run["suggestions"]["criteria"].values()} == {"model+rules"}


def _one_call012(api, tmp_path):
    f = tmp_path / "one.jsonl"
    f.write_text(DEV.read_text(encoding="utf-8").splitlines()[11], encoding="utf-8")  # CALL-012
    api.upload(f, "envelope_jsonl")
    run_worker_extraction()
    item = dev_items_by_source(api)["CALL-012"]
    return item, api.get(f"/api/intake/items/{item['id']}").json()["latest_extraction"]


@pytest.mark.parametrize("handler,expected", [
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("t")), "timeout"),
    (lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": "not json at all"}]}), "invalid_output"),
    (lambda r: _anthropic_reply(dict(GOOD, causality="related")), "invalid_output"),
    (lambda r: httpx.Response(500, json={}), "provider_error"),
])
def test_external_failures_fall_back_to_local_rules_and_stay_visible(login, monkeypatch, tmp_path, handler, expected):
    _external(monkeypatch, handler)
    item, run = _one_call012(login("proc.anna"), tmp_path)
    assert item["extraction_status"] == expected and item["status"] == "in_review"
    assert run["fallback_used"] is True and run["external_status"] == expected
    assert {c["source"] for c in run["suggestions"]["criteria"].values()} == {"rules_fallback"}
    # Local rules establish all four criteria for CALL-012, so the item is still triaged as potential.
    assert item["screening_category"] == "potential"
    assert any("local-rules fallback" in r for r in item["screening_reasons"])


def test_model_rules_disagreement_becomes_uncertain(login, monkeypatch, tmp_path):
    reply = json.loads(json.dumps(GOOD))
    reply["criteria"]["adverse_event"] = {"status": "absent", "evidence": ""}
    reply["event_terms"] = []
    _external(monkeypatch, lambda r: _anthropic_reply(reply))
    item, run = _one_call012(login("proc.anna"), tmp_path)
    assert run["fallback_used"] is False and run["agreement"]["all_agree"] is False
    assert run["agreement"]["adverse_event"] == {"model": "absent", "rules": "present"}
    ae = run["suggestions"]["criteria"]["adverse_event"]
    assert ae["status"] == "uncertain" and ae["source"] == "disagreement" and ae["evidence"]
    assert item["screening_category"] == "uncertain"
    assert run["suggestions"]["event_terms"]  # local-rules terms retained for the reviewer


def test_openai_compatible_adapter_and_missing_key_fallback(monkeypatch):
    from app.extraction import service

    sent = []

    def handler(request):
        sent.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(GOOD)}}]})

    monkeypatch.setattr(get_settings(), "extraction_mode", "external_dev")
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(handler))
    text = "Caller R-SYN-012 reports P-SYN-012 experienced headache after taking Biologic-Z."
    cfg = {"external_provider": "openai_compatible", "external_model": "m", "external_base_url": "https://llm.example.eu/v1",
           "prompt_version": provider.PROMPT_VERSION, "known_products": ["Biologic-Z"], "product_pattern": ""}
    job = service.Job(1, "IN-1", text, None, 1, cfg, True)
    monkeypatch.delenv("SOH_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    missing = service.compute(job)
    assert missing.status == "not_configured" and missing.fallback_used and not sent
    assert missing.outbound_chars is None  # nothing left the process
    monkeypatch.setenv("SOH_LLM_API_KEY", "test-key-not-real")
    out = service.compute(job)
    url, auth, body = sent[0]
    assert url == "https://llm.example.eu/v1/chat/completions" and auth == "Bearer test-key-not-real"
    assert body["response_format"] == {"type": "json_object"} and body["temperature"] == 0
    assert "P-SYN-012" not in json.dumps(body)
    assert out.status == "succeeded" and out.suggestions["patient_token"]["value"] == "P-SYN-012"


def test_slow_provider_does_not_delay_alerts(login, monkeypatch):
    import threading
    import time

    from app import worker

    entered, release, calls = threading.Event(), threading.Event(), []

    def handler(request):
        calls.append(1)
        if len(calls) == 2:  # second item: provider hangs after the first item's outcome is recorded
            entered.set()
            release.wait(30)
        return _anthropic_reply(GOOD)

    _external(monkeypatch, handler)
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    t = threading.Thread(target=run_worker_extraction)
    t.start()
    try:
        assert entered.wait(30)
        started = time.monotonic()
        created = worker.evaluate_alerts()
        elapsed = time.monotonic() - started
    finally:
        release.set()
        t.join(60)
    assert created > 0 and elapsed < 5  # triage alerts written while the provider call was still in flight
    kinds = {a["kind"] for a in api.get("/api/alerts").json()}
    assert "triage_overdue" in kinds or "unknown_receipt" in kinds


def test_policy_block_makes_no_external_call(login, monkeypatch, tmp_path):
    calls = []
    _external(monkeypatch, lambda r: calls.append(r) or _anthropic_reply(GOOD))
    api = login("proc.anna")
    api.upload(FIXTURES / "synthetic/adapters/social-vendor.json", "social_vendor_json")
    run_worker_extraction()
    item = dev_items_by_source(api)["SOC-A-303"]  # contains an email address
    assert item["extraction_status"] == "policy_blocked" and item["status"] == "in_review"
    run = api.get(f"/api/intake/items/{item['id']}").json()["latest_extraction"]
    assert run["fallback_used"] is True and run["outbound_chars"] is None
    assert len(calls) == 2  # the two other posts only


def test_approved_mode_fails_closed_when_provider_unverified(login, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(lambda r: calls.append(r)))
    monkeypatch.setattr(get_settings(), "extraction_mode", "approved")
    api = login("proc.anna")
    api.upload(DEV, "envelope_jsonl")
    run_worker_extraction()
    items = dev_items_by_source(api).values()
    assert all(i["extraction_status"] == "policy_blocked" and i["status"] == "in_review" for i in items)
    assert not calls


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


def test_bedrock_adapter_and_cloud_policy(monkeypatch):
    from app import config_control
    from app.extraction import service

    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"stopReason": "end_turn", "usage": {"inputTokens": 5, "outputTokens": 7},
                                        "output": {"message": {"content": [{"text": json.dumps(GOOD)}]}}})

    monkeypatch.setenv("BEDROCK_API_KEY", "test-bearer")
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    monkeypatch.setenv("SOH_BEDROCK_REGION", "us-east-1")
    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(respond))
    cfg = config_control.defaults("amazon.nova-lite-v1:0", "bedrock")["extraction"]
    job = service.Job(1, "IN-1", "R-SYN-012 reports P-SYN-012 had headache after taking Biologic-Z.", None, 1, cfg, True)
    settings = get_settings()
    monkeypatch.setattr(settings, "extraction_mode", "local_ollama")
    assert service.compute(job).error_code == "local_mode_blocks_cloud"
    monkeypatch.setattr(settings, "extraction_mode", "approved")
    assert service.compute(job).error_code == "bedrock_development_only"
    monkeypatch.setattr(settings, "extraction_mode", "external_dev")
    assert service.compute(job).error_code == "bedrock_development_only"
    assert not requests
    job.synthetic = True
    assert service.compute(job).external_status == "succeeded"
    request = requests[0]
    assert request.url.host == "bedrock-runtime.us-east-1.amazonaws.com"
    assert request.headers["authorization"] == "Bearer test-bearer"
    assert b"P-SYN-012" not in request.content
    assert provider.call_provider("bedrock", "test", cfg["external_model"], "https://example.org", 1).status == "not_configured"
    assert len(requests) == 1


def test_ollama_checks_local_metadata_before_sending_text(monkeypatch):
    requests = []
    metadata = {"remote_model": "remote"}
    def respond(request):
        requests.append(request)
        if request.url.path == "/api/show":
            return httpx.Response(200, json=metadata)
        return httpx.Response(200, json={"done": True, "done_reason": "stop",
                                        "message": {"content": json.dumps(GOOD)}})

    monkeypatch.setattr(provider, "_transport", httpx.MockTransport(respond))
    endpoint = "http://host.docker.internal:11434"
    assert provider.call_provider("ollama", "test", "qwen:cloud", endpoint, 1).status == "not_configured"
    assert provider.call_provider("ollama", "test", "qwen:3b", endpoint, 1).error_code == "ollama_model_not_local"
    assert [r.url.path for r in requests] == ["/api/show"]
    metadata.clear()
    metadata.update({"model_info": {"general.architecture": "qwen2"}, "details": {"quantization_level": "Q4_K_M"}})
    assert provider.call_provider("ollama", "test", "qwen:3b", endpoint, 1).status == "succeeded"
    assert json.loads(requests[-1].content)["format"]["properties"]["criteria"]
    assert "authorization" not in requests[-1].headers


def test_value_must_be_inside_its_own_quote():
    output = ExtractionOutput.model_validate(GOOD | {"event_date": {"value": "1 December", "evidence": "headache"}})
    suggestions, problems = anchor_output(output, "headache on 1 December")
    assert suggestions["event_date"] is None
    assert any(problem.startswith("event_date:") for problem in problems)


@pytest.mark.parametrize(("name", "model"), [
    ("bedrock", "us.amazon.nova-lite-v1:0"),
    ("ollama", "qwen2.5:3b-instruct-q4_K_M"),
])
def test_provider_and_model_selection_through_change_control(login, name, model):
    from conftest import PASSWORD

    proposer, approver = login("sup.lena"), login("sup.marco")
    current = proposer.get("/api/config").json()["extraction"][0]["content"]
    revision = dict(current, external_provider=name, external_model=model, external_base_url="")
    bad_revision = dict(revision, external_base_url="https://example.org")
    assert proposer.post("/api/config/extraction/propose", {
        "content": bad_revision, "rationale": "Test rejection of an overriding endpoint",
    }).status_code == 422
    proposed = proposer.post("/api/config/extraction/propose", {
        "content": revision, "rationale": "Switch the synthetic extraction adapter",
    })
    assert proposed.status_code == 200
    path = f"/api/config/revisions/{proposed.json()['id']}"
    assert proposer.post(path + "/test").json()["test_status"] == "passed"
    assert approver.post(path + "/approve", {
        "password": PASSWORD, "reason": "Independent review of synthetic adapter settings",
    }).status_code == 200
    assert proposer.post(path + "/activate").json()["status"] == "active"
    assert proposer.get("/api/config").json()["extraction"][0]["content"] == revision


@pytest.mark.parametrize("mode,name,verified,effective", [
    ("fixture", "bedrock", False, "local"),
    ("local_ollama", "bedrock", False, "local"),
    ("external_dev", "ollama", False, "local"),
    ("approved", "bedrock", True, "local"),
    ("approved", "anthropic", False, "local"),
    ("external_dev", "bedrock", False, "bedrock"),
    ("local_ollama", "ollama", False, "ollama"),
])
def test_effective_model_reports_policy_permitted_provider(monkeypatch, mode, name, verified, effective):
    from app.extraction import service, rules
    settings = get_settings()
    monkeypatch.setattr(settings, "extraction_mode", mode)
    monkeypatch.setattr(settings, "llm_provider_verified_for_client", verified)
    monkeypatch.setenv("SOH_BEDROCK_REGION", "us-east-1")
    cfg = {"external_provider": name, "external_model": "configured-model", "local_rules_version": "stale-metadata"}
    result = service.mode_description(cfg)
    assert result["provider"] == effective
    assert result["model"] == (rules.RULES_VERSION if effective == "local" else "configured-model")
    assert result["local_rules_version"] == rules.RULES_VERSION
    assert result["configured_model"] == "configured-model"
