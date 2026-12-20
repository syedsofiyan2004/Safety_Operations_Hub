"""Acceptance cohort through the actual rehearsal API. Synthetic automation only."""
import csv
import hashlib
import io
import json
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request
from urllib.error import HTTPError

from seed_demo import API, ROOT

BASE = "http://127.0.0.1:8082"
OUT = ROOT / "docs/evaluation/final-acceptance"
REASON = "AUTOMATED SYNTHETIC ACCEPTANCE: reviewed generated source against expected criteria."


def wait_for(fn, timeout=100):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(1)
    raise RuntimeError("Timed out waiting for rehearsal workflow")


def request(api, path, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(api.base + path, method=method, data=data,
                  headers={"Content-Type": "application/json", "x-csrf-token": api.csrf})
    try:
        with api.opener.open(req, timeout=30) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, b""


def upload(api, filename, adapter, text):
    boundary = "acceptance-" + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="adapter"\r\n\r\n{adapter}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f'Content-Type: text/plain\r\n\r\n{text}\r\n--{boundary}--\r\n').encode()
    b = api.call("/api/intake/batches", data=body, content_type=f"multipart/form-data; boundary={boundary}")
    def ready():
        d = api.call(f"/api/intake/batches/{b['id']}")
        assert d["batch"]["status"] != "failed"
        return d if d["batch"]["reconciled"] and all(i["status"] == "in_review" for i in d["items"]) else None
    return wait_for(ready)


def csv_text(headers, values):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(headers)
    writer.writerow(values)
    return stream.getvalue()


def main():
    creds = {line.split("\t")[0]: line.split("\t")[2] for line in
             (ROOT / ".local/rehearsal/demo-credentials.txt").read_text(encoding="utf8").splitlines()
             if line and not line.startswith("#")}
    proc, med, sup, admin, auditor = [API(BASE, user, creds) for user in
                                     ("proc.anna", "med.rhea", "sup.lena", "admin.omar", "audit.ida")]
    assert proc.call("/api/system")["extraction"]["mode"] == "fixture"
    assert sup.call("/api/gateway/simulator")["control"]["mode"] == "normal"
    before = sup.call("/api/ops/metrics")
    now = datetime.now(timezone.utc)
    run = "ACC-" + now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    number = 100000000 + int(uuid.uuid4().hex[:7], 16)
    receipt = (now - timedelta(hours=2)).isoformat()
    handover = (now - timedelta(hours=1)).isoformat()
    definitions = {}
    batches, items, cases, exports = [], {}, {}, []
    def define(name, n, language, channel, event, narrative, product="Biologic-X", received=receipt):
        sid = f"{run}-{name}"
        patient, reporter = f"P-SYN-{number+n}", f"R-SYN-{number+n}"
        text = narrative.format(p=patient, r=reporter, prod=product or "unknown product", event=event)
        definitions[name] = {"source_id": sid, "language": language, "channel": channel,
                             "event": event, "patient": patient, "reporter": reporter, "product": product,
                             "narrative": text, "receipt": received}
        return definitions[name]
    def ingest(name, d, adapter, extension, body):
        detail = upload(proc, f"{run}-{name}.{extension}", adapter, body)
        batches.append(detail["batch"])
        assert detail["batch"]["accepted"] == 1 and detail["batch"]["quarantined"] == 0
        item = detail["items"][0]
        assert item["source_id"] == d["source_id"] and item["language"] == d["language"] and item["channel"] == d["channel"]
        full = proc.call(f"/api/intake/items/{item['id']}")["item"]
        assert d["narrative"] in full["narrative"] and datetime.fromisoformat(full["company_received_at"]) == datetime.fromisoformat(d["receipt"])
        items[name] = full
    # Actual five native adapters; one complete case per language/channel.
    d = define("EN", 1, "en", "email", "hospitalisation", "Reporter {r} reports patient {p} had {event} after {prod}.")
    ingest("EN", d, "email_eml", "eml", f'Message-ID: <{d["source_id"]}@synthetic.invalid>\nX-Source-Id: {d["source_id"]}\nX-Company-Received: {receipt}\nX-Safety-Received: {handover}\nX-Synthetic: true\nContent-Language: en\nContent-Type: text/plain; charset=utf-8\n\n{d["narrative"]}\n')
    d = define("DE", 2, "de", "call_transcript", "hospitalisiert", "Meldung von {r}: Patient {p} wurde nach {prod} {event}.")
    ingest("DE", d, "call_transcript_txt", "txt", f'=== CALL {d["source_id"]} ===\nCall-Started: {receipt}\nRouted-To-Safety: {handover}\nLanguage: de\nSynthetic: true\n\n{d["narrative"]}\n')
    d = define("FR", 3, "fr", "crm_export", "hospitalisation", "Le déclarant {r} signale une {event} du patient {p} après {prod}.")
    ingest("FR", d, "crm_csv", "csv", csv_text(["crm_record_id","created_at","forwarded_to_safety_at","language","request_text","synthetic"],[d["source_id"], receipt,handover,"fr",d["narrative"],"true"]))
    d = define("IT", 4, "it", "social_vendor", "ricovero", "Il segnalatore {r} riferisce {event} del paziente {p} dopo {prod}.")
    ingest("IT", d, "social_vendor_json", "json", json.dumps({"vendor":"Synthetic vendor","delivery_id":run,"posts":[{"post_id":d["source_id"],"delivered_to_company_at":receipt,"routed_to_safety_at":handover,"lang":"it","text":d["narrative"],"synthetic":True}]}))
    d = define("ES", 5, "es", "sales_report", "hospitalización", "El notificador {r} informa de la {event} del paciente {p} tras {prod}.")
    ingest("ES", d, "sales_form_csv", "csv", csv_text(["form_id","rep_contact_at","submitted_to_safety_at","language","report_text","synthetic"],[d["source_id"],receipt,handover,"es",d["narrative"],"true"]))
    define("DUP", 1, "fr", "crm_export", "hospitalisation", "Le déclarant {r} confirme une {event} du patient {p} après {prod}.", received=(now-timedelta(hours=1)).isoformat())
    define("FOLLOWUP", 7, "es", "sales_report", "hospitalización", "El notificador {r} informa de la {event} del paciente {p} tras {prod}.", received=(now-timedelta(minutes=30)).isoformat())
    define("MISSING", 6, "it", "email", "nausea", "Il segnalatore {r} riferisce che il paziente {p} ha avuto {event}; prodotto sconosciuto.", product=None, received=(now-timedelta(hours=3)).isoformat())
    define("COMPLETION", 6, "en", "email", "nausea", "Reporter {r} reports patient {p} had {event} after {prod}.", received=(now-timedelta(hours=1)).isoformat())
    define("INITIAL", 7, "de", "call_transcript", "Hautausschlag", "Meldung von {r}: Patient {p} bekam {event} nach {prod}.")
    define("NEAR", 8, "en", "email", "hospitalisation", "Reporter {r} reports patient {p} had {event} after {prod}.", received=(now-timedelta(days=15)).isoformat())
    define("UNKNOWN", 9, "en", "email", "rash", "Reporter {r} reports patient {p} had {event} after {prod}.", received=None)
    names = ["DUP","FOLLOWUP","MISSING","COMPLETION","INITIAL","NEAR","UNKNOWN"]
    rows = [{"source_id":d["source_id"],"channel":d["channel"],"language":d["language"],"narrative":d["narrative"],"synthetic":True,
             "company_received_at":d["receipt"],"receipt_evidence":{"kind":"synthetic_source_metadata","reference":d["source_id"]}}
            for d in (definitions[n] for n in names)]
    rows.append({"source_id":run+"-BROKEN","channel":"email","language":42,"synthetic":True,"narrative":"Synthetic invalid language"})
    detail = upload(proc, run+"-complex.jsonl", "envelope_jsonl", "\n".join(json.dumps(row) for row in rows))
    batches.append(detail["batch"])
    assert detail["batch"]["accepted"] == 7 and detail["batch"]["quarantined"] == 1
    for item in detail["items"]:
        name = item["source_id"].removeprefix(run+"-")
        items[name] = proc.call(f"/api/intake/items/{item['id']}")["item"]
    quarantine = detail["quarantine"][0]
    proc.call(f"/api/intake/quarantine/{quarantine['id']}/resolve", {"resolution_kind":"authorised_disposition","resolution":REASON+" Invalid test format, retain original.","password":proc.password})
    def payload(name):
        d = definitions[name]
        f = {"patient_token":d["patient"],"reporter_token":d["reporter"],"suspect_product":d["product"],"event_terms":[d["event"]]}
        crit = {k:{"status":"present" if v else "absent","evidence":v or ""} for k,v in zip(
            ("patient","reporter","suspect_product","adverse_event"),(d["patient"],d["reporter"],d["product"],d["event"]))}
        return f,crit
    extraction = {}
    for name,item in items.items():
        latest = proc.call(f"/api/intake/items/{item['id']}")["latest_extraction"]
        expected = payload(name)[1]
        statuses = latest["suggestions"]["criteria"]
        extraction[name] = {"run":latest["id"],"model":latest["model"],"criterion_status_correct":sum(statuses[k]["status"]==v["status"] for k,v in expected.items()),"expected":4,"screening":item["screening_category"]}
        assert item["screening_category"] != "no_signal_review"
    def case(cid): return proc.call(f"/api/cases/{cid}")
    def create(name):
        f,crit = payload(name); item = items[name]
        cid = proc.call(f"/api/intake/items/{item['id']}/create-case",{"expected_version":item["version"],"fields":f,"criteria":crit,"reason":REASON})["case_id"]
        cases[name] = cid
        return cid
    def link(name,cid,kind):
        f,crit=payload(name); item=items[name]
        proc.call(f"/api/intake/items/{item['id']}/link",{"expected_version":item["version"],"case_id":cid,"expected_case_revision":case(cid)["case"]["current_revision"],"link_type":kind,"criteria":crit,"reason":REASON})
    def assess(cid, serious=True):
        rev=case(cid)["case"]["current_revision"]
        proc.call(f"/api/cases/{cid}/verify",{"expected_revision":rev,"password":proc.password})
        med.call(f"/api/cases/{cid}/medical-assessment",{"expected_revision":rev,"seriousness":"serious" if serious else "non_serious","seriousness_criteria":["hospitalisation"] if serious else [],"expectedness":"unexpected","causality":"related","password":med.password,"rationale":REASON})
    en=create("EN")
    initial_zero=case(en)["clocks"][0]["day_zero_at"]
    candidates=proc.call("/api/duplicates")["candidates"]
    pair=next(c for c in candidates if {c["left"]["source_id"],c["right"]["source_id"]}=={definitions["EN"]["source_id"],definitions["DUP"]["source_id"]})
    proc.call(f"/api/duplicates/{pair['id']}/decide", {"decision":"confirmed_same_case","reason":REASON})
    link("DUP",en,"duplicate_source")
    assert case(en)["clocks"][0]["day_zero_at"]==initial_zero and len(case(en)["sources"])==2
    for name in ["DE","FR","IT","ES","NEAR"]: create(name)
    missing=create("MISSING")
    assert case(missing)["clocks"][0]["status"]=="awaiting_criteria"
    link("COMPLETION",missing,"additional_information")
    assert datetime.fromisoformat(case(missing)["clocks"][0]["day_zero_at"])==datetime.fromisoformat(definitions["COMPLETION"]["receipt"])
    unknown=create("UNKNOWN")
    unknown_detail=case(unknown)
    assert unknown_detail["clocks"][0]["due_at"] is None
    assert any("receipt" in b and "unresolved" in b for b in unknown_detail["export_blockers"])
    unknown_export_status=request(proc,f"/api/cases/{unknown}/exports","POST",{"expected_revision":unknown_detail["case"]["current_revision"]})[0]
    assert unknown_export_status==409
    init=create("INITIAL"); assess(init,False)
    link("FOLLOWUP",init,"followup")
    med.call(f"/api/cases/{init}/followup-decision",{"expected_revision":2,"intake_item_id":items["FOLLOWUP"]["id"],"changes_seriousness":True,"rationale":REASON,"password":med.password})
    assess(init)
    clocks={c["clock_type"]:c for c in case(init)["clocks"]}
    assert clocks["initial"]["status"]=="no_pilot_rule" and clocks["followup"]["status"]=="verified"
    assert datetime.fromisoformat(clocks["followup"]["day_zero_at"])==datetime.fromisoformat(definitions["FOLLOWUP"]["receipt"])
    # Near-due warning and unowned escalation before any handoff.
    near=cases["NEAR"]
    sup.call("/api/work/assign",{"kind":"case","id":near,"assignee_id":None,"reason":REASON})
    sup.call("/api/alerts/evaluate",{})
    def all_alerts():
        result=[]
        for page in range(1,100):
            got=sup.call(f"/api/alerts?status=active&page={page}&page_size=100")
            result+=got
            if len(got)<100: break
        return result
    alert=[a for a in all_alerts() if a["case_id"]==near and a["kind"]=="prebreach_24h"]
    assert alert and alert[0]["escalated_at"] and datetime.fromisoformat(alert[0]["due_at"])>now
    sup.call(f"/api/alerts/{alert[0]['id']}/ack",{"note":REASON})
    # Five explicit role permissions, with real requests and 403 denials.
    rbac={}
    for name,api,path,method,body in [
        ("processor",proc,"/api/audit","GET",None),
        ("medical_reviewer",med,f"/api/cases/{en}/verify","POST",{"expected_revision":2,"password":med.password}),
        ("supervisor",sup,f"/api/cases/{en}/medical-assessment","POST",{"expected_revision":2,"seriousness":"serious","seriousness_criteria":["hospitalisation"],"expectedness":"unexpected","causality":"related","rationale":REASON,"password":sup.password}),
        ("admin",admin,f"/api/cases/{en}/verify","POST",{"expected_revision":2,"password":admin.password}),
        ("auditor",auditor,"/api/alerts/evaluate","POST",{})]:
        allowed=request(api,"/api/ops/overview")[0]; denied=request(api,path,method,body)[0]
        assert allowed==200 and denied==403
        rbac[name]={"read":allowed,"restricted_action":denied}
    assert request(admin,"/api/audit")[0]==200 and request(auditor,"/api/audit")[0]==200
    # Reject one valid XML, prove the clock remains outstanding, then retry.
    def handoff(cid,reject=False):
        rev=case(cid)["case"]["current_revision"]
        e=proc.call(f"/api/cases/{cid}/exports",{"expected_revision":rev})
        assert e["validation_status"]=="valid_demo_contract"
        status,xml=request(proc,f"/api/gateway/exports/{e['id']}/xml")
        assert status==200 and xml.startswith(b"<?xml")
        sup.call(f"/api/gateway/exports/{e['id']}/release",{"password":sup.password})
        if reject:
            assert request(sup,"/api/gateway/simulator/control","PUT",{"mode":"reject_next"})[0]==200
        try:
            proc.call(f"/api/gateway/exports/{e['id']}/submit",{})
            def last(expected):
                current=next(x for x in case(cid)["exports"] if x["id"]==e["id"])
                return current if current["attempts"] and current["attempts"][-1]["status"]==expected else None
            if reject:
                wait_for(lambda:last("rejected"))
                assert all(not c["completed_at"] for c in case(cid)["clocks"] if c["status"]=="verified")
                proc.call(f"/api/gateway/exports/{e['id']}/submit",{})
            final=wait_for(lambda:last("accepted"))
        finally:
            if reject: request(sup,"/api/gateway/simulator/control","PUT",{"mode":"normal"})
        assert final["attempts"][-1]["simulator_ack_id"]
        assert final["attempts"][-1]["payload_sha256"]==final["attempts"][-1]["simulator_response"]["payload_sha256"]
        completed=[c for c in case(cid)["clocks"] if c["status"]=="verified"]
        assert completed and all(c["completion_basis"]=="simulated_import_ack" and datetime.fromisoformat(c["completed_at"])<=datetime.fromisoformat(c["due_at"]) for c in completed)
        exports.append({"case":cid,"export":e["id"],"xml_sha256":hashlib.sha256(xml).hexdigest(),"attempts":[a["status"] for a in final["attempts"]],"ack":final["attempts"][-1]["simulator_ack_id"],"completed_clocks":len(completed)})
    for name in ["EN","DE","FR","IT","ES","NEAR"]:
        assess(cases[name]); handoff(cases[name],reject=name=="EN")
    handoff(init)
    assess(missing,False)
    # Cohort denominators based on persisted intake and clock snapshots, not global historical totals.
    triage=[]
    for name,item in items.items():
        final=proc.call(f"/api/intake/items/{item['id']}")["item"]
        hours=(datetime.fromisoformat(final["triaged_at"])-datetime.fromisoformat(final["company_received_at"])).total_seconds()/3600 if final["company_received_at"] and final["triaged_at"] else None
        triage.append({"name":name,"id":item["id"],"channel":item["channel"],"language":item["language"],"hours_to_triage":hours,"status":final["status"]})
    measured=[x for x in triage if x["hours_to_triage"] is not None]
    assert len(measured)==11 and sum(x["hours_to_triage"]<=24 for x in measured)==10
    scope=[]
    for name,cid in cases.items():
        d=case(cid); initial=next(c for c in d["clocks"] if c["clock_type"]=="initial")
        ref=initial["basis"].get("completing_item")
        completing=next((i for i in items.values() if i["item_ref"]==ref),None)
        hours=None
        if initial["day_zero_at"] and completing:
            actual=proc.call(f"/api/intake/items/{completing['id']}")["item"]
            hours=(datetime.fromisoformat(actual["triaged_at"])-datetime.fromisoformat(initial["day_zero_at"])).total_seconds()/3600
        scope.append({"name":name,"case":cid,"hours_to_day_zero_triage":hours,"initial_status":initial["status"]})
    cmeasure=[x for x in scope if x["hours_to_day_zero_triage"] is not None]
    assert sum(e["completed_clocks"] for e in exports)==7
    assert sup.call("/api/audit/verify")["valid"]
    for path in (f"/api/cases/{en}/evidence-pack","/api/inspection-pack"):
        status,content=request(sup,path,"POST",{})
        assert status==200
        with zipfile.ZipFile(io.BytesIO(content)) as pack:
            for f in json.loads(pack.read("MANIFEST.json"))["files"]:
                assert hashlib.sha256(pack.read(f["path"])).hexdigest()==f["sha256"]
    after=sup.call("/api/ops/metrics")
    out={"run":run,"scope":"Automated synthetic acceptance, rehearsal only","batches":[{k:b[k] for k in ("id","rows_received","accepted","exact_repeats","quarantined","reconciled")} for b in batches],
         "extraction":extraction,"triage":triage,"triage_cases":scope,"case_triage_within_24h":{"k":sum(x["hours_to_day_zero_triage"]<=24 for x in cmeasure),"n":len(cmeasure)},"item_triage_within_24h":{"k":sum(x["hours_to_triage"]<=24 for x in measured),"n":len(measured)},
         "handoff":{"on_time":7,"eligible":7,"exports":exports},"duplicate":{"candidate":pair["id"],"status":"confirmed_same_case","day_zero_preserved":True},
         "alerts":{"case":near,"id":alert[0]["id"],"kind":alert[0]["kind"],"escalation_reason":alert[0]["escalation_reason"],"supervisor_ack":True},
         "missing_criteria_completed":missing,"unknown_receipt_case":unknown,"unknown_receipt_export_refused_http_status":unknown_export_status,"unknown_receipt_export_blockers":unknown_detail["export_blockers"],"followup_case":init,"quarantine":quarantine["id"],"rbac":rbac,"audit_valid":True,"evidence_hashes_verified":True,
         "metrics_before":before,"metrics_after":after}
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"cohort-results.json").write_text(json.dumps(out,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:out[k] for k in ("run","case_triage_within_24h","item_triage_within_24h","handoff","alerts","rbac")},indent=2))


if __name__=="__main__":
    main()
