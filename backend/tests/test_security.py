import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import audit
from app.db import get_engine
from app.main import app
from conftest import FIXTURES, PASSWORD, dev_items_by_source, full_criteria, run_worker_extraction
from test_workflow import create_email001_case, setup_dev

DEV = FIXTURES / "synthetic/development/inputs/intake-development.jsonl"


def test_unauthenticated_and_csrf(login):
    anon = TestClient(app)
    assert anon.get("/api/ops/queue").status_code == 401
    api = login("proc.anna")
    r = api.client.post("/api/intake/quarantine/1/resolve", json={"resolution": "x" * 20})  # no CSRF header
    assert r.status_code == 403


@pytest.mark.parametrize("username,method,path,body", [
    ("audit.ida", "upload", None, None),
    ("admin.omar", "post", "/api/cases/1/medical-assessment",
     {"expected_revision": 1, "seriousness": "serious", "seriousness_criteria": ["death"], "expectedness": "unexpected",
      "causality": "related", "rationale": "admin should not do this", "password": PASSWORD}),
    ("proc.anna", "post", "/api/config/revisions/1/approve", {"password": PASSWORD, "reason": "processor approving"}),
    ("med.rhea", "post", "/api/intake/items/1/exclude", {"expected_version": 1, "reason": "x" * 20, "password": PASSWORD}),
    ("audit.ida", "post", "/api/alerts/1/ack", {"note": "auditor ack"}),
    ("proc.anna", "put", "/api/gateway/simulator/control", {"mode": "reject_next"}),
    ("med.rhea", "post", "/api/gateway/exports/1/release", {"password": PASSWORD}),
    ("proc.anna", "get", "/api/audit", None),
])
def test_server_side_rbac_denials_are_audited(login, username, method, path, body):
    api = login(username)
    if method == "upload":
        r = api.upload(DEV, "envelope_jsonl")
    elif method == "get":
        r = api.get(path)
    elif method == "put":
        r = api.put(path, body)
    else:
        r = api.post(path, body)
    assert r.status_code == 403, r.text
    events = login("audit.ida").get("/api/audit?action=access_denied").json()
    assert any(e["actor_username"] == username for e in events)


def test_runtime_role_cannot_update_or_delete_audit_or_signatures(login):
    api = login("proc.anna")
    setup_dev(api)
    for stmt in ("UPDATE audit_events SET reason='tampered'", "DELETE FROM audit_events",
                 "UPDATE signatures SET meaning='x'", "DELETE FROM case_revisions", "TRUNCATE audit_events"):
        with get_engine().connect() as c:
            with pytest.raises(Exception) as exc:
                c.execute(text(stmt))
                c.commit()
            assert "permission denied" in str(exc.value).lower() or "append-only" in str(exc.value).lower()


def test_owner_is_also_blocked_by_append_only_trigger():
    from conftest import _owner

    with _owner.connect() as c:
        c.execute(text("INSERT INTO audit_events (occurred_at, actor_username, actor_role, action, entity_type, prev_hash, hash) "
                       "VALUES (now(), 'x', 'x', 'x', 'x', 'x', 'x')"))
        with pytest.raises(Exception) as exc:
            c.execute(text("UPDATE audit_events SET reason = 'tampered'"))
        assert "append-only" in str(exc.value)


def test_audit_is_atomic_with_business_change(login, monkeypatch):
    api = login("proc.anna")
    items = setup_dev(api)

    real = audit.record

    def failing(db, actor, action, *a, **k):
        if action == "case_created":
            raise RuntimeError("simulated audit failure")
        return real(db, actor, action, *a, **k)

    monkeypatch.setattr(audit, "record", failing)
    import app.cases as cases_mod
    monkeypatch.setattr(cases_mod.audit, "record", failing)
    it = items["EMAIL-001"]
    narrative = api.get(f"/api/intake/items/{it['id']}").json()["item"]["narrative"]
    r = api.post(f"/api/intake/items/{it['id']}/create-case", {
        "expected_version": it["version"],
        "fields": {"patient_token": "P-SYN-001", "reporter_token": "R-SYN-001", "suspect_product": "Biologic-X",
                   "event_terms": ["Hautausschlag"]},
        "criteria": full_criteria(narrative, "P-SYN-001", "R-SYN-001", "Biologic-X", "Hautausschlag"),
        "reason": "Should roll back entirely"})
    assert r.status_code == 500
    assert api.get("/api/cases").json() == []
    assert dev_items_by_source(api)["EMAIL-001"]["status"] == "in_review"


def test_concurrent_conflicting_actions_one_wins(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    fields = {"patient_token": "P-SYN-001", "reporter_token": "R-SYN-001", "suspect_product": "Biologic-X",
              "event_terms": ["Hautausschlag"]}
    results = []
    a, b = login("proc.anna"), login("proc.ben")

    def revise(api, note):
        results.append(api.post(f"/api/cases/{cid}/revise", {
            "expected_revision": 1, "fields": dict(fields, processor_note=note), "reason": f"Concurrent edit {note}"}).status_code)

    threads = [threading.Thread(target=revise, args=(a, "A")), threading.Thread(target=revise, args=(b, "B"))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 409]
    assert proc.get(f"/api/cases/{cid}").json()["case"]["current_revision"] == 2


def test_config_change_control_independent_approval(login):
    sup, sup2, admin = login("sup.lena"), login("sup.marco"), login("admin.omar")
    cfg = sup.get("/api/config").json()["clock_rules"][0]
    new = dict(cfg["content"], triage_target_hours=12, rule_version="pilot-clock-v2")
    r = sup.post("/api/config/clock_rules/propose", {"content": new, "rationale": "Tighten internal triage target"})
    rid = r.json()["id"]
    assert sup2.post(f"/api/config/revisions/{rid}/approve", {"password": PASSWORD, "reason": "Approving untested"}).status_code == 409
    assert sup.post(f"/api/config/revisions/{rid}/test").json()["test_status"] == "passed"
    assert sup.post(f"/api/config/revisions/{rid}/approve", {"password": PASSWORD, "reason": "Self approval attempt"}).status_code == 403
    assert admin.post(f"/api/config/revisions/{rid}/activate").status_code == 409  # not approved yet
    assert sup2.post(f"/api/config/revisions/{rid}/approve", {"password": PASSWORD, "reason": "Independent review done"}).status_code == 200
    assert admin.post(f"/api/config/revisions/{rid}/activate").status_code == 200
    cfgs = sup.get("/api/config").json()["clock_rules"]
    assert [(c["version"], c["status"]) for c in cfgs] == [(2, "active"), (1, "superseded")]
    # Rollback is a new controlled proposal.
    r = sup.post(f"/api/config/revisions/{cfgs[1]['id']}/rollback", {"rationale": "Return to baseline"})
    assert r.json()["version"] == 3 and r.json()["status"] == "proposed"
    # Schema-invalid proposal rejected (cannot widen the rule to every case).
    bad = dict(new, expedited_rule=dict(new["expedited_rule"], applies_to={"seriousness": "any", "expectedness": "any"}))
    assert sup.post("/api/config/clock_rules/propose", {"content": bad, "rationale": "Apply to everything"}).status_code == 422


def test_failing_config_cannot_be_approved(login):
    sup, sup2 = login("sup.lena"), login("sup.marco")
    cfg = sup.get("/api/config").json()["alert_policy"][0]["content"]
    r = sup.post("/api/config/alert_policy/propose", {"content": dict(cfg, prebreach_hours=[24, 72]),
                                                      "rationale": "Wrong order on purpose"})
    rid = r.json()["id"]
    assert sup.post(f"/api/config/revisions/{rid}/test").json()["test_status"] == "failed"
    assert sup2.post(f"/api/config/revisions/{rid}/approve", {"password": PASSWORD, "reason": "Trying anyway"}).status_code == 409


def test_extraction_runs_record_exact_config_version(login):
    api = login("proc.anna")
    items = setup_dev(api)
    run = api.get(f"/api/intake/items/{items['CALL-012']['id']}").json()["latest_extraction"]
    active = api.get("/api/config").json()["extraction"][0]
    assert run["config_revision_id"] == active["id"] and run["mode"] == "local_rules"


def test_reauthentication_lockout(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    cid = create_email001_case(proc, items)
    for _ in range(5):
        assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": "nope"}).status_code == 403
    assert proc.post(f"/api/cases/{cid}/verify", {"expected_revision": 1, "password": PASSWORD}).status_code == 423
    admin = login("admin.omar")
    users = admin.get("/api/users").json()
    anna = next(u for u in users if u["username"] == "proc.anna")
    assert anna["locked"] is True
    assert admin.post(f"/api/users/{anna['id']}/unlock", {"reason": "Identity confirmed by phone"}).status_code == 200


def test_audit_chain_verifies_and_records_who_what_when(login):
    proc = login("proc.anna")
    items = setup_dev(proc)
    create_email001_case(proc, items)
    auditor = login("audit.ida")
    v = auditor.get("/api/audit/verify").json()
    assert v["valid"] is True and v["events_checked"] > 10
    ev = auditor.get("/api/audit?action=case_created").json()[0]
    assert ev["actor_username"] == "proc.anna" and ev["revision"] == 1 and ev["reason"]
