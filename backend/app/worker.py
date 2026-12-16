"""Durable database-backed worker: batch imports, extraction jobs, simulated imports and alert evaluation.

Each step runs in its own transaction (batch imports commit per chunk). A crash leaves jobs in their previous
durable state, so they are picked up again on restart (queued/processing batches, pending extraction,
queued or in-flight imports).
"""
import logging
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


def run_once() -> dict:
    return {
        "intake_rows": run_imports(),
        "extracted": step("extraction", extraction.process_pending),
        "imports": run_transmissions(),
        "alerts": step("alerts", lambda db: alerts.evaluate(db)["created"]),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    log.info("worker starting: extraction_mode=%s external_key_present=%s provider_verified=%s",
             s.extraction_mode, api_key_present(), s.llm_provider_verified_for_client)
    while True:
        result = run_once()
        busy = result["intake_rows"] or result["extracted"] or result["imports"]
        if any(result.values()):
            log.info("worker cycle %s", result)
        if not busy:
            time.sleep(s.worker_interval_seconds)


if __name__ == "__main__":
    main()
