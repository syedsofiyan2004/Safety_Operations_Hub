import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import cli, config_control
from app.clock import FixedClock, set_clock
from app.db import get_sessionmaker
from app.main import app
from app.models import User
from app.security import hash_password

OWNER_URL = os.environ["SOH_OWNER_DATABASE_URL"]
FIXTURES = Path(os.environ.get("SOH_FIXTURES_DIR", "/fixtures"))
PASSWORD = "Synthetic-Test-Pass-1"
SCENARIO_NOW = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
_owner = create_engine(OWNER_URL)
_HASH = None


def pytest_sessionstart(session):
    global _HASH
    with _owner.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
        c.execute(text("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))
    cli.migrate(OWNER_URL)
    _HASH = hash_password(PASSWORD)


TABLES = None


@pytest.fixture(autouse=True)
def clean_db():
    global TABLES
    with _owner.begin() as c:
        if TABLES is None:
            TABLES = [r[0] for r in c.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'"))]
        for t in TABLES:
            c.execute(text(f"ALTER TABLE {t} DISABLE TRIGGER USER"))
        c.execute(text("TRUNCATE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE"))
        for t in TABLES:
            c.execute(text(f"ALTER TABLE {t} ENABLE TRIGGER USER"))
    with Session(_owner) as db:
        for username, name, role in cli.DEMO_USERS:
            db.add(User(username=username, display_name=name, role=role, password_hash=_HASH, active=True,
                        failed_attempts=0, created_at=SCENARIO_NOW))
        config_control.seed(db, "test-model")
        db.commit()
    clock = FixedClock(SCENARIO_NOW)
    set_clock(clock)
    yield clock


@pytest.fixture
def clock(clean_db):
    return clean_db


@pytest.fixture
def db():
    with get_sessionmaker()() as s:
        yield s


class Api:
    def __init__(self, username: str):
        self.username = username
        self.client = TestClient(app, raise_server_exceptions=False)
        r = self.client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        self.user = r.json()["user"]

    def get(self, path, **kw):
        return self.client.get(path, **kw)

    def post(self, path, json=None, **kw):
        return self.client.post(path, json=json, headers={"x-csrf-token": self.csrf}, **kw)

    def put(self, path, json=None):
        return self.client.put(path, json=json, headers={"x-csrf-token": self.csrf})

    def upload(self, path: Path, adapter: str, *, process: bool = True):
        """Queue a batch; by default run the background import worker and return the finished batch."""
        with open(path, "rb") as f:
            r = self.client.post("/api/intake/batches", files={"file": (path.name, f)}, data={"adapter": adapter},
                                 headers={"x-csrf-token": self.csrf})
        if r.status_code != 200 or not process:
            return r
        run_import_worker()
        detail = self.get(f"/api/intake/batches/{r.json()['id']}")
        assert detail.status_code == 200, detail.text
        return _Finished(detail.json()["batch"])


class _Finished:
    status_code = 200

    def __init__(self, batch: dict):
        self._batch = batch
        self.text = str(batch)

    def json(self) -> dict:
        return self._batch


def run_import_worker(chunk_rows: int = 250, budget_seconds: float = 60.0) -> int:
    from app.intake import service

    return service.run_import_jobs(get_sessionmaker(), budget_seconds=budget_seconds, chunk_rows=chunk_rows)


@pytest.fixture
def login():
    return Api


def run_worker_extraction():
    from app.extraction import service

    with get_sessionmaker()() as s:
        n = service.process_pending(s, limit=1000)
        s.commit()
    return n


def simulator_transport():
    """Route gateway HTTP calls to the real simulator app in-process."""
    import tempfile

    os.environ.setdefault("SIM_DATA_DIR", tempfile.mkdtemp())
    from simulator import main as sim

    sim.DB_PATH = Path(tempfile.mkdtemp()) / "sim.sqlite3"
    client = TestClient(sim.app)

    def handler(request: httpx.Request) -> httpx.Response:
        r = client.request(request.method, request.url.path, content=request.content, headers=dict(request.headers))
        return httpx.Response(r.status_code, content=r.content, headers=r.headers)

    return httpx.MockTransport(handler), client


def dev_items_by_source(api: Api) -> dict:
    return {i["source_id"]: i for i in api.get("/api/intake/items").json()}


def full_criteria(narrative: str, patient: str, reporter: str, product: str, event: str) -> dict:
    for q in (patient, reporter, product, event):
        assert q in narrative, q
    return {"patient": {"status": "present", "evidence": patient},
            "reporter": {"status": "present", "evidence": reporter},
            "suspect_product": {"status": "present", "evidence": product},
            "adverse_event": {"status": "present", "evidence": event}}
