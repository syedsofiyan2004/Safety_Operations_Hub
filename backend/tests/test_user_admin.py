import pytest
from fastapi.testclient import TestClient

from app.main import app
from conftest import PASSWORD
from test_workflow import create_email001_case, setup_dev


def create_body(**changes):
    return {"username": "pilot.new.user@pharmacovigilance.com", "display_name": "Synthetic New User", "role": "processor",
            "password": "Synthetic-Account-Password-01", "admin_password": PASSWORD,
            "reason": "Synthetic test account provisioning", **changes}


def edit_body(**changes):
    return {"display_name": "Synthetic New User", "role": "auditor", "active": True,
            "admin_password": PASSWORD, "reason": "Synthetic test change to assigned role", **changes}


@pytest.mark.parametrize("username", ["proc.anna", "med.rhea", "sup.lena", "audit.ida"])
def test_user_directory_and_writes_are_admin_only(login, username):
    api = login(username)
    assert api.get("/api/users").status_code == 403
    assert api.post("/api/users", create_body()).status_code == 403
    assert api.put("/api/users/1", edit_body()).status_code == 403
    assert api.post("/api/users/1/reset-password", {
        "password": "Synthetic-Reset-Password", "admin_password": PASSWORD,
        "reason": "Test unauthorized password reset"}).status_code == 403
    assert api.post("/api/users/1/unlock", {"reason": "Test unauthorized unlock"}).status_code == 403


def test_account_lifecycle_revokes_sessions_and_audits_without_secrets(login):
    admin = login("admin.omar")
    initial = admin.get("/api/users").json()
    body = create_body()
    bad = admin.post("/api/users", create_body(username="INVALID", password="DoNotEcho-Password"))
    assert bad.status_code == 422 and "DoNotEcho-Password" not in bad.text
    assert admin.post("/api/users", create_body(admin_password="incorrect")).status_code == 403
    assert len(admin.get("/api/users").json()) == len(initial)
    created = admin.post("/api/users", body)
    assert created.status_code == 200, created.text
    user = created.json()
    assert user["role"] == "processor" and user["active"] and not user["locked"]
    assert "password" not in created.text
    uid = user["id"]
    assert admin.post("/api/users", body).status_code == 409
    new = TestClient(app)
    res = new.post("/api/auth/login", json={"username": body["username"], "password": body["password"]})
    assert res.status_code == 200 and res.json()["user"]["role"] == "processor"
    assert new.get("/api/users").status_code == 403
    result = admin.put(f"/api/users/{uid}", edit_body())
    assert result.status_code == 200 and result.json()["role"] == "auditor"
    assert new.get("/api/auth/me").status_code == 401
    assert new.post("/api/auth/login", json={"username": body["username"], "password": body["password"]}).status_code == 200
    assert new.get("/api/audit").status_code == 200
    assert new.get("/api/users").status_code == 403
    reset_password = "Synthetic-Account-Password-02"
    r = admin.post(f"/api/users/{uid}/reset-password", {"password": reset_password,
        "admin_password": PASSWORD, "reason": "Synthetic reset after identity confirmation"})
    assert r.status_code == 200 and reset_password not in r.text
    assert new.get("/api/auth/me").status_code == 401
    assert new.post("/api/auth/login", json={"username": body["username"], "password": body["password"]}).status_code == 401
    assert new.post("/api/auth/login", json={"username": body["username"], "password": reset_password}).status_code == 200
    assert admin.put(f"/api/users/{uid}", edit_body(active=False)).status_code == 200
    assert new.get("/api/auth/me").status_code == 401
    assert new.post("/api/auth/login", json={"username": body["username"], "password": reset_password}).status_code == 423
    assert admin.put(f"/api/users/{uid}", edit_body(active=True)).status_code == 200
    assert new.post("/api/auth/login", json={"username": body["username"], "password": reset_password}).status_code == 200
    events = admin.get(f"/api/audit?entity_type=user&entity_id={uid}").json()
    for action in ("user_created", "user_updated", "user_password_reset"):
        assert any(e["action"] == action and e["actor_username"] == "admin.omar" and e["reason"] for e in events)
    assert all(secret not in str(events) for secret in (body["password"], reset_password, PASSWORD))
    assert admin.get("/api/audit/verify").json()["valid"]


def test_admin_cannot_remove_own_access_or_strand_open_work(login):
    admin = login("admin.omar")
    users = admin.get("/api/users").json()
    myself = next(u for u in users if u["username"] == "admin.omar")
    assert admin.put(f"/api/users/{myself['id']}", edit_body(role="auditor")).status_code == 409
    assert admin.put(f"/api/users/{myself['id']}", edit_body(role="admin", active=False)).status_code == 409
    proc = login("proc.anna")
    case_id = create_email001_case(proc, setup_dev(proc))
    anna = next(u for u in users if u["username"] == "proc.anna")
    r = admin.put(f"/api/users/{anna['id']}", edit_body(role="auditor"))
    assert r.status_code == 409 and "reassign" in r.text
    assert proc.get(f"/api/cases/{case_id}").json()["case"]["assignee_id"] == anna["id"]


def test_rename_preserves_identity_and_revokes_old_login(login):
    admin = login("admin.omar")
    original = next(u for u in admin.get("/api/users").json() if u["username"] == "admin.omar")
    new_login = "admin.lukas@pharmacovigilance.com"
    result = admin.put(f"/api/users/{original['id']}", edit_body(username=new_login,
                       display_name="Dr. Lukas Brenner", role="admin"))
    assert result.status_code == 200, result.text
    assert result.json()["id"] == original["id"]
    assert result.json()["username"] == new_login
    assert admin.get("/api/auth/me").status_code == 401
    assert admin.client.post("/api/auth/login", json={"username": "admin.omar", "password": PASSWORD}).status_code == 401
    assert admin.client.post("/api/auth/login", json={"username": new_login, "password": PASSWORD}).status_code == 200
    events = admin.get("/api/audit?action=user_updated").json()
    assert events[0]["actor_username"] == "admin.omar"
    assert events[0]["before"]["username"] == "admin.omar" and events[0]["after"]["username"] == new_login
