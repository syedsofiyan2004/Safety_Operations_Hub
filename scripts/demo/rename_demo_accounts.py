"""Rename seeded synthetic accounts in one explicitly chosen demo environment.

Uses administrator API with recorded reasons; preserves account IDs and passwords.
Re-running is safe for already renamed users. Private credential file is updated atomically.
"""
import argparse
import json
import shutil
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

from seed_demo import API, ROOT

DOMAIN = "@pharmacovigilance.com"
ADMIN = "admin.lukas" + DOMAIN


def email_name(username):
    if username.endswith(DOMAIN):
        return username
    return ("admin.lukas" if username == "admin.omar" else username) + DOMAIN


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", choices=("rehearsal", "capstone"), required=True)
    args = parser.parse_args()
    port = 8082 if args.instance == "rehearsal" else 8081
    for _ in range(60):
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                if json.load(response).get("status") == "ok":
                    break
        except (OSError, ValueError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Demo API did not become ready")
    credential_file = ROOT / ".local" / args.instance / "demo-credentials.txt"
    lines = credential_file.read_text(encoding="utf8").splitlines()
    entries = [line.split("\t") for line in lines if line and not line.startswith("#")]
    credentials = {username: password for username, _, password in entries}
    admin_key = ADMIN if ADMIN in credentials else "admin.omar"
    # Recover safely if a previous run renamed the admin but was interrupted before writing credentials.
    try:
        admin = API(f"http://127.0.0.1:{port}", admin_key, credentials)
    except RuntimeError as exc:
        if admin_key != "admin.omar" or "HTTP 401" not in str(exc):
            raise
        admin = API(f"http://127.0.0.1:{port}", ADMIN, {ADMIN: credentials[admin_key]})
    system = admin.call("/api/system")
    assert system["data_mode"] == "SYNTHETIC DATA ONLY" and system["extraction"]["mode"] == "fixture"
    users = admin.call("/api/users")
    targets = {u["id"]: email_name(u["username"]) for u in users}
    if len(set(targets.values())) != len(targets):
        raise RuntimeError("Username collision; no account changes made")
    backup = credential_file.with_name("demo-credentials-before-user-admin-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".txt")
    shutil.copy2(credential_file, backup)
    # Rename administrator last because their current session is revoked on rename.
    changed = 0
    for u in sorted(users, key=lambda u: u["username"] in ("admin.omar", ADMIN)):
        name = "Dr. Lukas Brenner" if targets[u["id"]] == ADMIN else u["display_name"]
        username = targets[u["id"]]
        if username == u["username"] and name == u["display_name"]:
            continue
        body = {"username": username, "display_name": name, "role": u["role"], "active": u["active"],
                "reason": "Synthetic client demonstration account naming; retain role and identity",
                "admin_password": admin.password}
        req = Request(f"{admin.base}/api/users/{u['id']}", method="PUT", data=json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "x-csrf-token": admin.csrf})
        with admin.opener.open(req, timeout=30) as response:
            updated = json.load(response)
        assert updated["id"] == u["id"] and updated["username"] == username
        changed += 1
    updated_entries = [(email_name(username), role, password) for username, role, password in entries]
    tmp = credential_file.with_suffix(".tmp")
    tmp.write_text("\n".join([line for line in lines if line.startswith("#")] +
                              ["\t".join(entry) for entry in updated_entries]) + "\n", encoding="utf8")
    tmp.replace(credential_file)
    new_credentials = {username: password for username, _, password in updated_entries}
    fresh = API(f"http://127.0.0.1:{port}", ADMIN, new_credentials)
    final = fresh.call("/api/users")
    assert {u["id"] for u in final} == {u["id"] for u in users}
    assert all(u["username"].endswith(DOMAIN) for u in final)
    assert fresh.call("/api/audit/verify")["valid"]
    print(json.dumps({"instance": args.instance, "accounts": len(final), "renamed": changed,
                      "administrator": ADMIN, "identities_preserved": True, "audit_valid": True}))


if __name__ == "__main__":
    main()
