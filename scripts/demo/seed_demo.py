"""Seed synthetic walkthroughs through the real API; Python stdlib only.

Credentials are consumed in memory and never logged. No external inference calls,
timing sessions or regulatory submissions are created by this script.
"""
import argparse
import http.cookiejar
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]


class API:
    def __init__(self, base, username, credentials):
        self.base = base.rstrip("/")
        if username not in credentials:
            alias = ("admin.lukas" if username == "admin.omar" else username) + "@pharmacovigilance.com"
            username = alias if alias in credentials else username
        self.password = credentials[username]
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ""
        self.csrf = self.call("/api/auth/login", {"username": username, "password": self.password})["csrf_token"]

    def call(self, path, body=None, *, data=None, content_type="application/json"):
        if body is not None:
            data = json.dumps(body).encode()
        req = Request(self.base + path, data=data, headers={"Content-Type": content_type, "x-csrf-token": self.csrf})
        try:
            with self.opener.open(req, timeout=30) as response:
                return json.load(response)
        except HTTPError as exc:
            # Do not echo request bodies, cookies, passwords or server diagnostics.
            raise RuntimeError(f"API {req.get_method()} {path}: HTTP {exc.code}") from None


def render(now, run):
    """Relative receipts keep overdue and near-due walkthroughs useful on any day."""
    def row(name, patient, days, event="rash", product="Biologic-X", **extra):
        source = f"DEMO-{run}-{name}"
        return {"source_id": source, "channel": "email", "language": "en", "synthetic": True,
                "company_received_at": (now - timedelta(days=days)).isoformat(),
                "safety_received_at": (now - timedelta(hours=1)).isoformat(),
                "receipt_evidence": {"kind": "synthetic_source_metadata", "reference": source + "-receipt"},
                "narrative": f"Reporter R-SYN-{patient} reports patient P-SYN-{patient} developed {event} after {product}.",
                **extra}
    return [row("DELAYED", 601, 16), row("DUPLICATE", 601, 15, channel="call_transcript"),
            row("INCOMPLETE", 602, 4, product="an unknown product"), row("COMPLETION", 602, 2),
            row("INITIAL", 603, 7), row("SERIOUS-FOLLOWUP", 603, 1, event="hospitalisation"),
            row("NEAR-DUE", 604, 15), row("UNKNOWN", 605, 1, company_received_at=None),
            row("MALFORMED", 606, 1, language=42)]


def seed(proc, med, rows, run):
    boundary = "soh-" + uuid.uuid4().hex
    payload = "\n".join(json.dumps(r) for r in rows) + "\n"
    multipart = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"adapter\"\r\n\r\nenvelope_jsonl\r\n"
                 f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"demo-{run}.jsonl\"\r\n"
                 f"Content-Type: application/json\r\n\r\n{payload}\r\n--{boundary}--\r\n").encode()
    batch = proc.call("/api/intake/batches", data=multipart, content_type=f"multipart/form-data; boundary={boundary}")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        detail = proc.call(f"/api/intake/batches/{batch['id']}")
        if detail["batch"]["status"] == "failed":
            raise RuntimeError("Demo import failed; inspect the batch in Intake")
        items = detail["items"]
        if len(items) == 8 and all(i["status"] == "in_review" for i in items):
            break
        time.sleep(2)
    else:
        raise RuntimeError("Timed out waiting for demo import and extraction")
    b = detail["batch"]
    assert b["reconciled"] and b["rows_received"] == b["accepted"] + b["exact_repeats"] + b["quarantined"] == 9
    assert len(detail["quarantine"]) == 1
    by_name = {i["source_id"].split(f"DEMO-{run}-", 1)[1]: i for i in items}
    originals = {r["source_id"]: r for r in rows}

    def criteria(item):
        narrative = originals[item["source_id"]]["narrative"]
        patient = re.search(r"P-SYN-\d+", narrative)[0]
        reporter = re.search(r"R-SYN-\d+", narrative)[0]
        product = "Biologic-X" if "Biologic-X" in narrative else None
        event = "hospitalisation" if "hospitalisation" in narrative else "rash"
        return ({"patient_token": patient, "reporter_token": reporter, "suspect_product": product, "event_terms": [event]},
                {k: {"status": "present" if v else "absent", "evidence": v or ""}
                 for k, v in zip(("patient", "reporter", "suspect_product", "adverse_event"), (patient, reporter, product, event))})

    def create(name):
        item = by_name[name]
        fields, crit = criteria(item)
        return proc.call(f"/api/intake/items/{item['id']}/create-case", {
            "expected_version": item["version"], "fields": fields, "criteria": crit,
            "reason": "Automated synthetic walkthrough: criteria checked against generated source"})["case_id"]

    def link(name, cid, kind):
        item = by_name[name]
        current = proc.call(f"/api/cases/{cid}")["case"]["current_revision"]
        return proc.call(f"/api/intake/items/{item['id']}/link", {
            "expected_version": item["version"], "case_id": cid, "expected_case_revision": current,
            "link_type": kind, "criteria": criteria(item)[1], "reason": "Automated synthetic source linkage for walkthrough"})

    def assess(cid, seriousness):
        rev = proc.call(f"/api/cases/{cid}")["case"]["current_revision"]
        proc.call(f"/api/cases/{cid}/verify", {"expected_revision": rev, "password": proc.password})
        med.call(f"/api/cases/{cid}/medical-assessment", {"expected_revision": rev, "seriousness": seriousness,
                 "seriousness_criteria": ["hospitalisation"] if seriousness == "serious" else [],
                 "expectedness": "unexpected", "causality": "related", "password": med.password,
                 "rationale": "AUTOMATED SYNTHETIC DEMO decision; not a clinical assessment"})

    delayed = create("DELAYED")
    link("DUPLICATE", delayed, "duplicate_source")
    complete = create("INCOMPLETE")
    assert proc.call(f"/api/cases/{complete}")["clocks"][0]["status"] == "awaiting_criteria"
    link("COMPLETION", complete, "additional_information")
    initial = create("INITIAL")
    assess(initial, "non_serious")
    link("SERIOUS-FOLLOWUP", initial, "followup")
    med.call(f"/api/cases/{initial}/followup-decision", {"expected_revision": 2,
             "intake_item_id": by_name["SERIOUS-FOLLOWUP"]["id"], "changes_seriousness": True,
             "rationale": "AUTOMATED SYNTHETIC DEMO: hospitalisation changes seriousness", "password": med.password})
    near = create("NEAR-DUE")
    assess(near, "serious")
    unknown = create("UNKNOWN")
    assert proc.call(f"/api/cases/{unknown}")["clocks"][0]["due_at"] is None
    assert len(proc.call(f"/api/cases/{delayed}")["sources"]) == 2
    assert proc.call(f"/api/cases/{complete}")["clocks"][0]["status"] == "provisional"
    followup_clocks = {c["clock_type"]: c for c in proc.call(f"/api/cases/{initial}")["clocks"]}
    assert followup_clocks["initial"]["status"] == "no_pilot_rule"
    assert followup_clocks["followup"]["status"] == "provisional"
    assert proc.call(f"/api/cases/{near}")["clocks"][0]["status"] == "verified"
    return {"batch_id": batch["id"], "rows": 9, "accepted": 8, "quarantined": 1,
            "cases": {"delayed_duplicate": delayed, "completed_criteria": complete, "serious_followup": initial,
                      "near_due": near, "unknown_receipt": unknown}}


def update_rules(proposer, approver):
    current = next(r for r in proposer.call("/api/config")["extraction"] if r["status"] == "active")
    version = proposer.call("/api/system")["extraction"]["local_rules_version"]
    if current["content"]["local_rules_version"] == version:
        return {"id": current["id"], "status": "already_current"}
    revision = proposer.call("/api/config/extraction/propose", {
        "content": current["content"] | {"local_rules_version": version},
        "rationale": f"Synthetic demo: record deployed conservative {version}; retain all other settings"})
    path = f"/api/config/revisions/{revision['id']}"
    tested = proposer.call(path + "/test", {})
    if tested["test_status"] != "passed":
        raise RuntimeError("Configuration smoke tests failed; approval refused")
    approver.call(path + "/approve", {"password": approver.password,
                  "reason": "AUTOMATED SYNTHETIC DEMO approval via separate demo account; smoke tests pass"})
    activated = proposer.call(path + "/activate", {})
    return {"id": activated["id"], "version": activated["version"], "status": activated["status"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + uuid.uuid4().hex[:4])
    parser.add_argument("--render-only", action="store_true", help="Print synthetic JSONL without credentials or API calls")
    parser.add_argument("--update-rules-config", action="store_true", help="Exercise demo proposal/test/separate-account approval/activation")
    args = parser.parse_args()
    if not args.run_id.isalnum() or len(args.run_id) > 32:
        parser.error("run-id must be 1–32 letters/digits")
    rows = render(datetime.now(timezone.utc), args.run_id)
    if args.render_only:
        print("\n".join(json.dumps(r) for r in rows))
        return
    url = urlsplit(args.base_url)
    if url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1") or url.username or url.password:
        parser.error("Only the local HTTP demo stack is supported")
    credentials = {}
    for line in (ROOT / ".local/demo-credentials.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            user, _, password = line.split("\t")
            credentials[user] = password
    proc = API(args.base_url, "proc.anna", credentials)
    system = proc.call("/api/system")
    if system["extraction"]["mode"] != "fixture":
        raise RuntimeError("Demo seeding requires fixture extraction mode")
    result = seed(proc, API(args.base_url, "med.rhea", credentials), rows, args.run_id)
    if args.update_rules_config:
        result["extraction_config"] = update_rules(API(args.base_url, "sup.lena", credentials), API(args.base_url, "sup.marco", credentials))
    print(json.dumps({"label": "AUTOMATED SYNTHETIC DEMO", "run_id": args.run_id, **result}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, KeyError, AssertionError) as exc:
        raise SystemExit(f"Demo seed stopped ({type(exc).__name__}). Inspect local API/batch state before retrying.") from None
