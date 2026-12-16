"""Local SafetyOne import simulator.

Behaves like an import endpoint for the SOH-ICSR-DEMO-1.0 contract: safe XML parsing, schema and
business-rule checks, ACK or rejection, idempotent handling of already-accepted messages, and a
fault-injection control for rejection / outage testing. It has no connection to any regulator and its
acknowledgements are simulated.
"""
import hashlib
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from lxml import etree
from pydantic import BaseModel

from app.gateway import xml_contract

DISCLAIMER = "SIMULATED SafetyOne import acknowledgement - not a regulatory acknowledgement or submission."
MAX_BYTES = 1024 * 1024
DB_PATH = Path(os.environ.get("SIM_DATA_DIR", "/data")) / "simulator.sqlite3"
NS = {"s": xml_contract.NS}

app = FastAPI(title="SafetyOne import simulator (local)", docs_url=None, redoc_url=None)


def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS imports (id INTEGER PRIMARY KEY, received_at TEXT, message_id TEXT,
                    idempotency_key TEXT, status TEXT, ack_id TEXT, errors TEXT)""")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(imports)")}
    if "payload_sha256" not in cols:
        conn.execute("ALTER TABLE imports ADD COLUMN payload_sha256 TEXT")
    conn.execute("CREATE TABLE IF NOT EXISTS control (k TEXT PRIMARY KEY, v TEXT)")
    return conn


def _mode(conn) -> str:
    row = conn.execute("SELECT v FROM control WHERE k='mode'").fetchone()
    return row[0] if row else "normal"


def _set_mode(conn, mode: str) -> None:
    conn.execute("INSERT INTO control(k, v) VALUES('mode', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (mode,))


def _record(conn, message_id, key, status, ack_id, errors, payload_sha256=None) -> None:
    conn.execute("INSERT INTO imports(received_at, message_id, idempotency_key, status, ack_id, errors, payload_sha256) "
                 "VALUES (?,?,?,?,?,?,?)",
                 (datetime.now(timezone.utc).isoformat(), message_id, key, status, ack_id, "\n".join(errors),
                  payload_sha256))
    conn.commit()


def _reply(status: str, digest: str, *, ack_id=None, message_id=None, errors=None, replayed=False):
    body = {"status": status, "simulated": True, "notice": DISCLAIMER, "payload_sha256": digest}
    if ack_id:
        body["ack_id"] = ack_id
    if message_id:
        body["message_id"] = message_id
    if errors:
        body["errors"] = errors
    if replayed:
        body["replayed"] = True
    return JSONResponse(body, status_code=422 if status == "rejected" else 200)


def _business_rules(doc) -> list[str]:
    errors = []
    if doc.find("s:case/s:dayZero", NS) is None:
        errors.append("SIM-BR-001: dayZero is required for import")
    m = doc.find("s:case/s:medicalAssessment", NS)
    if m is not None and m.findtext("s:seriousness", namespaces=NS) == "serious" and \
            not m.findall("s:seriousnessCriterion", NS):
        errors.append("SIM-BR-002: serious case requires at least one seriousness criterion")
    for src in doc.findall("s:case/s:source", NS):
        if src.find("s:companyReceivedAt", NS) is None and src.find("s:companyReceivedDate", NS) is None:
            errors.append(f"SIM-BR-003: source {src.findtext('s:sourceId', namespaces=NS)} lacks company receipt")
    return errors


@app.get("/health")
def health():
    return {"status": "ok", "simulated": True}


@app.post("/imports")
async def receive(request: Request):
    body = await request.body()
    if len(body) > MAX_BYTES:
        raise HTTPException(413, "Message too large")
    key = request.headers.get("idempotency-key", "")
    digest = hashlib.sha256(body).hexdigest()
    with closing(db()) as conn:
        if key:
            # Same idempotency key = same delivery retried (e.g. sender crashed before recording the reply).
            prior = conn.execute(
                "SELECT status, ack_id, message_id, errors, payload_sha256 FROM imports WHERE idempotency_key=? "
                "AND status IN ('accepted','duplicate_of_accepted','rejected') ORDER BY id DESC LIMIT 1",
                (key,)).fetchone()
            if prior and prior[4] == digest:
                return _reply(prior[0], digest, ack_id=prior[1], message_id=prior[2],
                              errors=prior[3].split("\n") if prior[3] else None, replayed=True)
        mode = _mode(conn)
        if mode == "error_next":
            _set_mode(conn, "normal")
            _record(conn, None, key, "unavailable", None, ["fault injection: service unavailable"], digest)
            return JSONResponse({"status": "unavailable", "simulated": True}, status_code=503)
        claimed = request.headers.get("x-payload-sha256", "")
        if claimed != digest:
            errors = ["SIM-INT-001: payload hash header missing or does not match the received message"]
            _record(conn, None, key, "rejected", None, errors, digest)
            return _reply("rejected", digest, errors=errors)
        errors = xml_contract.validate(body)
        message_id = None
        if not errors:
            doc = xml_contract.safe_parse(body)
            message_id = doc.findtext("s:header/s:messageId", namespaces=NS)
            prior = conn.execute("SELECT ack_id FROM imports WHERE message_id=? AND status='accepted'",
                                 (message_id,)).fetchone()
            if prior:
                _record(conn, message_id, key, "duplicate_of_accepted", prior[0], [], digest)
                return _reply("duplicate_of_accepted", digest, ack_id=prior[0], message_id=message_id)
            errors = _business_rules(doc)
            if not errors and mode == "reject_next":
                _set_mode(conn, "normal")
                errors = ["SIM-REJ-INJECTED: simulated business-rule rejection (fault injection)"]
        if errors:
            _record(conn, message_id, key, "rejected", None, errors, digest)
            return _reply("rejected", digest, errors=errors)
        ack = f"SIM-ACK-{uuid.uuid4().hex[:12].upper()}"
        _record(conn, message_id, key, "accepted", ack, [], digest)
        return _reply("accepted", digest, ack_id=ack, message_id=message_id)


@app.get("/imports")
def list_imports(limit: int = 50):
    with closing(db()) as conn:
        rows = conn.execute("SELECT id, received_at, message_id, status, ack_id, errors, idempotency_key, payload_sha256 "
                            "FROM imports ORDER BY id DESC LIMIT ?", (min(limit, 200),)).fetchall()
    return {"simulated": True, "imports": [
        {"id": r[0], "received_at": r[1], "message_id": r[2], "status": r[3], "ack_id": r[4],
         "errors": r[5].split("\n") if r[5] else [], "idempotency_key": r[6], "payload_sha256": r[7]}
        for r in rows]}


class Control(BaseModel):
    mode: Literal["normal", "reject_next", "error_next"]


@app.get("/control")
def get_control():
    with closing(db()) as conn:
        return {"mode": _mode(conn), "simulated": True}


@app.put("/control")
def put_control(c: Control):
    with closing(db()) as conn:
        _set_mode(conn, c.mode)
        conn.commit()
        return {"mode": c.mode, "simulated": True}


@app.exception_handler(etree.XMLSyntaxError)
def xml_error(_, exc):
    return JSONResponse({"status": "rejected", "errors": ["parse error"], "simulated": True}, status_code=422)
