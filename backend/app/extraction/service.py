import hashlib
import logging

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, config_control, duplicates
from ..clock import utcnow
from ..config import get_settings
from ..models import ExtractionRun, IntakeItem
from ..screening import screen
from . import provider, rules
from .pseudonymise import project, restore
from .schema import SCHEMA_VERSION, ExtractionOutput, anchor_output

log = logging.getLogger("soh.extraction")


def mode_description() -> dict:
    s = get_settings()
    mode = s.extraction_mode
    if mode == "external_dev":
        label = ("External LLM - DEVELOPMENT ONLY (synthetic data). Provider not verified against the client's "
                 "EU-hosting / zero-retention / no-training restriction.")
    elif mode == "approved":
        label = ("Approved-provider mode" if s.llm_provider_verified_for_client
                 else "Approved-provider mode requested but provider NOT verified: external calls disabled (fail closed)")
    else:
        label = "Fixture mode: deterministic local rules, no AI inference, no network"
    return {"mode": mode, "label": label, "provider": s.llm_provider if mode != "fixture" else "local",
            "api_key_configured": provider.api_key_present(),
            "provider_verified_for_client": s.llm_provider_verified_for_client}


def _run_external(item: IntakeItem, cfg: dict, run: ExtractionRun) -> dict | None:
    s = get_settings()
    proj = project(item.narrative)
    run.outbound_chars = len(proj.text)
    run.outbound_sha256 = hashlib.sha256(proj.text.encode()).hexdigest()
    if not proj.allowed:
        run.status, run.error_code = "policy_blocked", ",".join(proj.blocked_reasons)[:64]
        return None
    res = provider.call_anthropic(proj.text, cfg["external_model"], s.llm_base_url, s.llm_timeout_seconds)
    run.latency_ms = res.latency_ms
    if res.status != "succeeded":
        run.status, run.error_code = res.status, res.error_code
        return None
    try:
        restored = _restore_payload(res.payload, proj.mapping)
        out = ExtractionOutput.model_validate(restored)
    except (ValidationError, TypeError, AttributeError):
        run.status, run.error_code = "invalid_output", "schema_validation_failed"
        return None
    suggestions, problems = anchor_output(out, item.narrative)
    run.status = "succeeded_with_rejections" if problems else "succeeded"
    return suggestions


def _restore_payload(payload, mapping):
    if isinstance(payload, dict):
        return {k: _restore_payload(v, mapping) for k, v in payload.items()}
    if isinstance(payload, list):
        return [_restore_payload(v, mapping) for v in payload]
    if isinstance(payload, str):
        return restore(payload, mapping)
    return payload


def extract_item(db: Session, item: IntakeItem) -> ExtractionRun:
    s = get_settings()
    cfg_rev = config_control.active(db, "extraction")
    cfg = cfg_rev.content
    started = utcnow()
    run = ExtractionRun(intake_item_id=item.id, config_revision_id=cfg_rev.id, schema_version=SCHEMA_VERSION,
                        started_at=started, status="running", mode=s.extraction_mode, development_only=False,
                        provider="local", model=rules.RULES_VERSION, prompt_version="n/a")
    suggestions = None
    if s.extraction_mode == "fixture":
        run.mode = "local_rules"
        out = rules.extract(item.narrative, cfg["known_products"], cfg["product_pattern"])
        suggestions, problems = anchor_output(out, item.narrative)
        run.status = "succeeded" if not problems else "succeeded_with_rejections"
    elif s.extraction_mode == "external_dev" or (s.extraction_mode == "approved" and s.llm_provider_verified_for_client):
        run.provider = cfg["external_provider"]
        run.model = cfg["external_model"] or "unset"
        run.prompt_version = cfg["prompt_version"]
        run.development_only = s.extraction_mode == "external_dev"
        suggestions = _run_external(item, cfg, run)
    else:
        run.provider = cfg["external_provider"]
        run.model = cfg["external_model"] or "unset"
        run.status, run.error_code = "policy_blocked", "provider_not_verified"
    run.finished_at = utcnow()
    run.suggestions = suggestions
    db.add(run)
    db.flush()

    category, reasons, urgent = screen(item, suggestions, run.status)
    item.latest_extraction_id = run.id
    item.extraction_status = run.status
    item.screening_category = category
    item.screening_reasons = reasons
    item.urgent = urgent
    if item.status == "awaiting_screening":
        item.status = "in_review"
    feats = duplicates.features(suggestions)
    item.match_patient = feats["patient"]
    item.match_product = feats["product"]
    item.match_reporter = feats["reporter"]
    item.version += 1
    # Technical log carries identifiers and outcome only, never narrative text or credentials.
    log.info("extraction item=%s run=%s mode=%s status=%s", item.item_ref, run.id, run.mode, run.status)
    audit.record(db, None, "extraction_completed", "intake_item", item.id, entity_ref=item.item_ref,
                 after={"run_id": run.id, "mode": run.mode, "status": run.status, "error_code": run.error_code,
                        "development_only": run.development_only, "config_revision_id": cfg_rev.id,
                        "screening_category": category, "urgent": urgent},
                 system_actor="extraction-worker")
    duplicates.generate_for(db, item)
    return run


def process_pending(db: Session, limit: int = 25) -> int:
    items = db.execute(
        select(IntakeItem).where(IntakeItem.extraction_status == "pending").order_by(IntakeItem.id)
        .limit(limit).with_for_update(skip_locked=True)
    ).scalars().all()
    for item in items:
        savepoint = db.begin_nested()
        try:
            extract_item(db, item)
            savepoint.commit()
        except Exception as exc:
            # One poisoned record must not block the queue: keep it visible as uncertain for human handling.
            savepoint.rollback()
            db.info.pop("audit_tail", None)
            log.error("extraction item=%s failed: %s", item.item_ref, type(exc).__name__)
            _record_failure(db, item, type(exc).__name__)
    return len(items)


def _record_failure(db: Session, item: IntakeItem, error: str) -> None:
    now = utcnow()
    cfg_rev = config_control.active(db, "extraction")
    run = ExtractionRun(intake_item_id=item.id, config_revision_id=cfg_rev.id, schema_version=SCHEMA_VERSION,
                        started_at=now, finished_at=now, status="failed", error_code=error[:64],
                        mode=get_settings().extraction_mode, development_only=False, provider="local",
                        model=rules.RULES_VERSION, prompt_version="n/a", suggestions=None)
    db.add(run)
    db.flush()
    category, reasons, urgent = screen(item, None, run.status)
    item.latest_extraction_id = run.id
    item.extraction_status = "failed"
    item.screening_category, item.screening_reasons, item.urgent = category, reasons, urgent
    if item.status == "awaiting_screening":
        item.status = "in_review"
    item.version += 1
    audit.record(db, None, "extraction_completed", "intake_item", item.id, entity_ref=item.item_ref,
                 after={"run_id": run.id, "status": "failed", "error_code": error[:64], "screening_category": category},
                 system_actor="extraction-worker")


def request_rerun(db: Session, user, item: IntakeItem) -> None:
    item.extraction_status = "pending"
    item.version += 1
    audit.record(db, user, "extraction_rerun_requested", "intake_item", item.id, entity_ref=item.item_ref)
