"""Synthetic ingestion and local-extraction load test (one month of projected volume: 12,600 items).

Runs inside the backend test image against the disposable soh_test database (it is reset first):

  docker compose --profile test run --rm --no-deps -e PYTHONPATH=/app -v ./scripts:/scripts:ro -v ./docs:/docs \
      tests python /scripts/load/load_test.py

Measures local throughput only. No external LLM is called (fixture mode), no arrival distribution or
concurrency is assumed, and live-extraction throughput or cost is not inferred from these numbers.
"""
import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app import cli, config_control
from app.clock import FixedClock, set_clock
from app.db import get_sessionmaker
from app.extraction import service as extraction
from app.intake.service import enqueue_batch, run_import_jobs
from app.models import DuplicateCandidate, IntakeBatch, IntakeItem, IntakeQuarantine, User
from app.security import hash_password

TOTAL_ROWS = 12_600
BATCHES = 3
REPEAT_RATE = 0.01
MALFORMED_RATE = 0.005
SEED = 12600
OUT = Path(os.environ.get("SOH_EVAL_OUT", "/docs/evaluation"))
CET = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc)

PHRASES = [
    "Reporter {r} reports patient {p} had {ev} after {prod}.",
    "Meldung von {r}: Patient {p} bekam {ev} nach {prod}.",
    "Le déclarant {r} signale que le patient {p} a présenté {ev} après {prod}.",
    "Il segnalatore {r} riferisce che il paziente {p} ha avuto {ev} dopo {prod}.",
    "El notificador {r} informa que el paciente {p} tuvo {ev} tras usar {prod}.",
    "Request from {r}: please send the product brochure. No adverse event is reported.",
]
EVENTS = ["a rash", "Hautausschlag", "nausea", "Kopfschmerzen", "vertigini", "mareos", "a headache"]
LANGS = ["en", "de", "fr", "it", "es", "en"]
CHANNELS = ["email", "call_transcript", "crm_export", "social_vendor", "sales_report"]


def build_rows(rng: random.Random) -> list[str]:
    rows: list[str] = []
    unique: list[str] = []
    start = datetime(2026, 12, 1, 0, 0, tzinfo=CET)
    for i in range(TOTAL_ROWS):
        roll = rng.random()
        if unique and roll < REPEAT_RATE:
            rows.append(rng.choice(unique))
            continue
        if roll < REPEAT_RATE + MALFORMED_RATE:
            rows.append('{"source_id": "LOAD-BROKEN-%d", "narrative": ' % i)
            continue
        k = rng.randrange(len(PHRASES))
        received = start + timedelta(minutes=rng.randint(0, 30 * 24 * 60))
        rec = {
            "source_id": f"LOAD-{i:05d}", "channel": CHANNELS[i % 5], "language": LANGS[k],
            "company_received_at": received.isoformat(),
            "safety_received_at": (received + timedelta(hours=rng.randint(1, 48))).isoformat(),
            "receipt_evidence": {"kind": "synthetic_source_metadata", "reference": f"LOAD-{i:05d}-receipt"},
            "narrative": PHRASES[k].format(r=f"R-SYN-{rng.randint(1000, 4999)}", p=f"P-SYN-{rng.randint(1000, 9999)}",
                                           ev=rng.choice(EVENTS), prod=rng.choice(["Biologic-X", "Biologic-Y", "Biologic-Z"])),
            "synthetic": True,
        }
        line = json.dumps(rec, ensure_ascii=False)
        rows.append(line)
        unique.append(line)
    return rows


def reset_db() -> None:
    owner = create_engine(os.environ["SOH_OWNER_DATABASE_URL"])
    with owner.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
        c.execute(text("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))
    cli.migrate(os.environ["SOH_OWNER_DATABASE_URL"])
    with Session(owner) as db:
        db.add(User(username="load.runner", display_name="Load test runner", role="processor",
                    password_hash=hash_password("load-test-not-a-login"), active=True, failed_attempts=0,
                    created_at=NOW))
        config_control.seed(db, "")
        db.commit()


def main():
    set_clock(FixedClock(NOW))
    reset_db()
    rows = build_rows(random.Random(SEED))
    size = len(rows) // BATCHES + 1
    chunks = [rows[i:i + size] for i in range(0, len(rows), size)]
    Maker = get_sessionmaker()
    batch_results = []
    t_ingest = time.perf_counter()
    for n, chunk in enumerate(chunks, 1):
        data = ("\n".join(chunk) + "\n").encode("utf-8")
        t0 = time.perf_counter()
        with Maker() as db:
            user = db.execute(select(User).where(User.username == "load.runner")).scalar_one()
            batch_id = enqueue_batch(db, user, f"load-{n}.jsonl", "envelope_jsonl", data).id
            db.commit()
        queued_s = time.perf_counter() - t0
        while run_import_jobs(Maker, budget_seconds=30.0, chunk_rows=250):
            pass
        with Maker() as db:
            b = db.get(IntakeBatch, batch_id)
            batch_results.append({"batch": b.batch_ref, "status": b.status, "rows": b.rows_received,
                                  "accepted": b.accepted, "exact_repeats": b.exact_repeats,
                                  "quarantined": b.quarantined, "reconciled": b.reconciled, "bytes": len(data),
                                  "upload_ack_seconds": round(queued_s, 2),
                                  "seconds": round(time.perf_counter() - t0, 2)})
    ingest_s = time.perf_counter() - t_ingest

    t_ext = time.perf_counter()
    processed = 0
    while True:
        with Maker() as db:
            n = extraction.process_pending(db, limit=200)
            db.commit()
        if n == 0:
            break
        processed += n
    ext_s = time.perf_counter() - t_ext

    with Maker() as db:
        totals = db.execute(select(func.sum(IntakeBatch.rows_received), func.sum(IntakeBatch.accepted),
                                   func.sum(IntakeBatch.exact_repeats), func.sum(IntakeBatch.quarantined))).one()
        items = db.execute(select(func.count()).select_from(IntakeItem)).scalar()
        pending = db.execute(select(func.count()).select_from(IntakeItem)
                             .where(IntakeItem.extraction_status == "pending")).scalar()
        quarantine = db.execute(select(func.count()).select_from(IntakeQuarantine)).scalar()
        dups = db.execute(select(func.count()).select_from(DuplicateCandidate)).scalar()
        excluded = db.execute(select(func.count()).select_from(IntakeItem).where(IntakeItem.status == "excluded")).scalar()

    result = {
        "scope": "Synthetic queued upload + background chunked ingestion (250 rows/commit) + reconciliation + "
                 "local-rules extraction/screening/duplicate ranking",
        "not_measured": "External/approved LLM throughput, latency or cost; concurrency; arrival distribution",
        "rows_generated": len(rows), "batches": batch_results,
        "totals": {"rows_received": totals[0], "accepted": totals[1], "exact_repeats": totals[2],
                   "quarantined": totals[3], "accounted_for": totals[1] + totals[2] + totals[3],
                   "items_in_db": items, "quarantine_rows_in_db": quarantine, "auto_excluded": excluded},
        "reconciled": totals[0] == len(rows) == totals[1] + totals[2] + totals[3] and items == totals[1]
        and quarantine == totals[3],
        "ingest_seconds": round(ingest_s, 2),
        "ingest_rows_per_second": round(len(rows) / ingest_s, 1),
        "extraction_items_processed": processed, "extraction_pending_after": pending,
        "extraction_seconds": round(ext_s, 2),
        "extraction_items_per_second": round(processed / ext_s, 1) if ext_s else None,
        "duplicate_candidates_created": dups,
        "environment": "Docker Desktop on the developer workstation; single worker loop; numbers are indicative only",
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "load-test-results.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
