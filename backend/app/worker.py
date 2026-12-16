"""Durable database-backed worker: extraction jobs, simulated imports and alert evaluation.

Each step runs in its own transaction. A crash leaves jobs in their previous durable state, so they
are picked up again on restart (pending extraction, queued imports).
"""
import logging
import time

from . import alerts
from .config import get_settings
from .db import get_sessionmaker
from .extraction import service as extraction
from .extraction.provider import api_key_present
from .gateway import service as gateway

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


def run_once() -> dict:
    return {
        "extracted": step("extraction", extraction.process_pending),
        "imports": step("imports", gateway.process_queued),
        "alerts": step("alerts", lambda db: alerts.evaluate(db)["created"]),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    log.info("worker starting: extraction_mode=%s external_key_present=%s provider_verified=%s",
             s.extraction_mode, api_key_present(), s.llm_provider_verified_for_client)
    while True:
        result = run_once()
        if any(result.values()):
            log.info("worker cycle %s", result)
        time.sleep(s.worker_interval_seconds)


if __name__ == "__main__":
    main()
