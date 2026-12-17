"""Durable database-backed worker: batch imports, extraction jobs, simulated imports and alert evaluation.

Each step runs in its own transaction (batch imports commit per chunk). A crash leaves jobs in their previous
durable state, so they are picked up again on restart (queued/processing batches, pending or stale-claimed
extraction, queued or in-flight imports). Alert evaluation runs on its own thread and interval, so slow
imports, extraction or provider calls cannot delay deadline alerts; extraction makes external calls with
no transaction open, so it never holds the audit lock that alert writes need.
"""
import logging
import threading
import time

from . import alerts
from .config import get_settings
from .db import get_sessionmaker
from .extraction import service as extraction
from .extraction.provider import api_key_present
from .gateway import service as gateway
from .intake import service as intake

log = logging.getLogger("soh.worker")


def step(name: str, fn) -> int:
    with get_sessionmaker()() as db:
        try:
            result = fn(db)
            db.commit()
            return result if isinstance(result, int) else 0
        except Exception as exc:  # keep the loop alive; log type only (no record content)
            db.rollback()
            log.error("worker step %s failed: %s", name, type(exc).__name__)
            return 0


def run_imports() -> int:
    try:
        return intake.run_import_jobs(get_sessionmaker(), budget_seconds=get_settings().import_budget_seconds)
    except Exception as exc:
        log.error("worker step intake failed: %s", type(exc).__name__)
        return 0


def run_transmissions() -> int:
    try:
        return gateway.run_transmissions(get_sessionmaker())
    except Exception as exc:
        log.error("worker step gateway failed: %s", type(exc).__name__)
        return 0


def run_extraction() -> int:
    try:
        return extraction.run_extraction_jobs(get_sessionmaker())
    except Exception as exc:
        log.error("worker step extraction failed: %s", type(exc).__name__)
        return 0


def evaluate_alerts() -> int:
    return step("alerts", lambda db: alerts.evaluate(db)["created"])


def run_once() -> dict:
    return {"intake_rows": run_imports(), "extracted": run_extraction(), "imports": run_transmissions()}


def alert_loop(stop: threading.Event, interval: float) -> None:
    while not stop.is_set():
        started = time.monotonic()
        created = evaluate_alerts()
        if created:
            log.info("alert cycle created=%s", created)
        stop.wait(max(0.0, interval - (time.monotonic() - started)))


def start_alert_thread(stop: threading.Event) -> threading.Thread:
    t = threading.Thread(target=alert_loop, args=(stop, get_settings().alert_interval_seconds),
                         name="soh-alerts", daemon=True)
    t.start()
    return t


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    log.info("worker starting: extraction_mode=%s provider=%s external_key_present=%s provider_verified=%s "
             "alert_interval=%ss", s.extraction_mode, s.llm_provider, api_key_present(s.llm_provider),
             s.llm_provider_verified_for_client, s.alert_interval_seconds)
    stop = threading.Event()
    alert_thread = start_alert_thread(stop)
    while True:
        if not alert_thread.is_alive():  # never run without deadline alerts
            log.error("alert thread stopped; restarting")
            alert_thread = start_alert_thread(stop)
        result = run_once()
        busy = result["intake_rows"] or result["extracted"] or result["imports"]
        if any(result.values()):
            log.info("worker cycle %s", result)
        if not busy:
            time.sleep(s.worker_interval_seconds)


if __name__ == "__main__":
    main()
