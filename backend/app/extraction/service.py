"""Extraction jobs: local rules, optional external LLM, deterministic fallback and conservative merge.

Local rules always run (no network). In an external mode the pseudonymised text is also sent to the
configured provider. The external call is made with no database transaction or lock open: the item is
claimed and committed, the call runs, and the outcome is recorded in a new transaction (a claim left by a
crash is reclaimed after the timeout). Any external failure (policy block, missing key, timeout, HTTP
error, invalid JSON, schema violation) falls back to the local-rules suggestions and is recorded as such.
When both extractors ran, a criterion on which they disagree becomes 'uncertain', so disagreement always
reaches a human instead of being resolved by either extractor.
"""
import copy
import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, sessionmaker

from .. import audit, config_control, duplicates
from ..clock import utcnow
from ..config import get_settings
from ..models import ExtractionRun, IntakeItem
from ..screening import screen
from . import provider, rules
from .pseudonymise import project, restore
from .schema import CRITERIA, SCHEMA_VERSION, ExtractionOutput, anchor_output

log = logging.getLogger("soh.extraction")


def external_enabled() -> bool:
    s = get_settings()
    return s.extraction_mode in ("external_dev", "local_ollama") or (s.extraction_mode == "approved" and s.llm_provider_verified_for_client)


def mode_description(cfg: dict | None = None) -> dict:
    s = get_settings()
    mode = s.extraction_mode
    name = (cfg or {}).get("external_provider", s.llm_provider)
    if mode == "local_ollama":
        label = ("Local Ollama inference with deterministic fallback" if name == "ollama" else
                 "Local Ollama mode requires the active Ollama config; using local rules")
    elif mode == "external_dev":
        label = ("External LLM - DEVELOPMENT ONLY (synthetic data), local-rules fallback. Provider not verified "
                 "against the client's EU-hosting / zero-retention / no-training restriction.")
    elif mode == "approved" and name == "bedrock":
        label = "Bedrock is restricted to synthetic development mode; using local rules"
    elif mode == "approved":
        label = ("Approved-provider mode" if s.llm_provider_verified_for_client
                 else "Approved-provider mode requested but provider NOT verified: external calls disabled "
                      "(fail closed, local-rules fallback)")
    else:
        label = "Fixture mode: deterministic local rules, no AI inference, no network"
    configured_model = (cfg or {}).get("external_model") or s.llm_model or "unset"
    permitted = (mode == "external_dev" and name != "ollama") or (mode == "local_ollama" and name == "ollama") or (
        mode == "approved" and s.llm_provider_verified_for_client and name not in ("bedrock", "ollama"))
    endpoint = provider.resolve_base_url(name, (cfg or {}).get("external_base_url") or s.llm_base_url)
    configured = configured_model != "unset" and bool(endpoint)
    use_model = permitted and configured
    out = {"mode": mode, "label": label,
           "provider": name if use_model else "local",
           "model": configured_model if use_model else rules.RULES_VERSION,
           "configured_provider": name, "configured_model": configured_model,
           "inference_enabled": use_model,
           "status": "configured_for_inference" if use_model else "deterministic_rules",
           "status_note": "Per-report outcomes record success, policy blocks and fallback; runtime connectivity is not probed here.",
           "credential": "worker environment only; never stored, logged or shown",
           "fallback": "deterministic local rules on any external failure",
           "provider_verified_for_client": s.llm_provider_verified_for_client,
           "local_rules_version": rules.RULES_VERSION,
           "configured_local_rules_version": (cfg or {}).get("local_rules_version")}
    if use_model:
        out["endpoint"] = endpoint
    return out


@dataclass
class Job:
    item_id: int
    item_ref: str
    narrative: str
    claimed_at: datetime | None
    cfg_rev_id: int
    cfg: dict
    external: bool
    synthetic: bool = False


@dataclass
class Outcome:
    mode: str
    provider: str
    model: str
    prompt_version: str
    development_only: bool
    status: str
    suggestions: dict | None
    error_code: str | None = None
    external_status: str | None = None
    fallback_used: bool = False
    latency_ms: int | None = None
    outbound_chars: int | None = None
    outbound_sha256: str | None = None
    agreement: dict | None = None
    started_at: datetime | None = None
    notes: list[str] = field(default_factory=list)


def _restore_payload(payload, mapping):
    if isinstance(payload, dict):
        return {k: _restore_payload(v, mapping) for k, v in payload.items()}
    if isinstance(payload, list):
        return [_restore_payload(v, mapping) for v in payload]
    if isinstance(payload, str):
        return restore(payload, mapping)
    return payload


def local_suggestions(narrative: str, cfg: dict) -> tuple[dict, list[str]]:
    out = rules.extract(narrative, cfg["known_products"], cfg["product_pattern"])
    return anchor_output(out, narrative)


def merge(model: dict, local: dict) -> tuple[dict, dict]:
    """Conservative combination: agreement keeps the status; any disagreement becomes 'uncertain'."""
    out = copy.deepcopy(model)
    agreement: dict = {}
    notes = []
    for c in CRITERIA:
        a, b = model["criteria"][c], local["criteria"][c]
        agreement[c] = {"model": a["status"], "rules": b["status"]}
        if a["status"] == b["status"]:
            entry = a if a["evidence"] else b
            out["criteria"][c] = {**entry, "status": a["status"], "source": "model+rules"}
        else:
            entry = a if a["evidence"] else b
            out["criteria"][c] = {**entry, "status": "uncertain", "source": "disagreement"}
            notes.append(f"{c}: model says {a['status']}, local rules say {b['status']}; human decision required")
    for k in ("patient_token", "reporter_token", "suspect_product", "event_date"):
        # The deterministic identifier parser only supplies explicit identifiers. Keep these
        # for matching when a model suggests a description in the same field.
        if local.get(k) is not None and (k in ("patient_token", "reporter_token") or out.get(k) is None):
            out[k] = local[k]
    seen = {t["value"].lower() for t in out["event_terms"]}
    out["event_terms"] += [t for t in local["event_terms"] if t["value"].lower() not in seen]
    out["uncertainty_notes"] = (list(model.get("uncertainty_notes", [])) + notes
                                + [f"local rules: {n}" for n in local.get("uncertainty_notes", [])])
    agreement["all_agree"] = not notes
    return out, agreement


def _fallback(o: Outcome, local: dict, status: str, error: str | None) -> Outcome:
    o.status, o.error_code, o.external_status = status, (error or status)[:64], status
    o.fallback_used = True
    o.suggestions = copy.deepcopy(local)
    for c in CRITERIA:
        o.suggestions["criteria"][c]["source"] = "rules_fallback"
    o.suggestions["uncertainty_notes"] = ([f"External extraction {status}; local-rules fallback shown"]
                                          + list(local.get("uncertainty_notes", [])))
    return o


def compute(job: Job) -> Outcome:
    """Run the extractors for one claimed item. Makes the only external call; touches no database."""
    s = get_settings()
    cfg = job.cfg
    started = utcnow()
    local, local_problems = local_suggestions(job.narrative, cfg)
    if not job.external:
        if s.extraction_mode == "fixture":
            for c in CRITERIA:
                local["criteria"][c]["source"] = "rules"
            return Outcome("local_rules", "local", rules.RULES_VERSION, "n/a", False,
                           "succeeded_with_rejections" if local_problems else "succeeded", local, started_at=started)
        o = Outcome(s.extraction_mode, cfg["external_provider"], cfg["external_model"] or "unset",
                    cfg["prompt_version"], False, "policy_blocked", None, started_at=started)
        return _fallback(o, local, "policy_blocked", "provider_not_verified")

    name = cfg["external_provider"]
    o = Outcome(s.extraction_mode, name, cfg["external_model"] or "unset", cfg["prompt_version"],
                s.extraction_mode == "external_dev", "running", None, started_at=started)
    if name == "ollama" and s.extraction_mode != "local_ollama":
        return _fallback(o, local, "policy_blocked", "ollama_requires_local_mode")
    if s.extraction_mode == "local_ollama" and name != "ollama":
        return _fallback(o, local, "policy_blocked", "local_mode_blocks_cloud")
    if name == "bedrock" and (s.extraction_mode != "external_dev" or not job.synthetic):
        return _fallback(o, local, "policy_blocked", "bedrock_development_only")
    proj = project(job.narrative)
    o.outbound_chars = len(proj.text)
    o.outbound_sha256 = hashlib.sha256(proj.text.encode()).hexdigest()
    if not proj.allowed:
        o.outbound_chars, o.outbound_sha256 = None, None  # nothing was sent
        return _fallback(o, local, "policy_blocked", ",".join(proj.blocked_reasons))
    res = provider.call_provider(name, proj.text, cfg["external_model"],
                                 provider.resolve_base_url(name, cfg.get("external_base_url") or s.llm_base_url),
                                 s.llm_timeout_seconds)
    o.latency_ms = res.latency_ms
    if res.status != "succeeded":
        if res.status == "not_configured":
            o.outbound_chars, o.outbound_sha256 = None, None
        return _fallback(o, local, res.status, res.error_code)
    try:
        out = ExtractionOutput.model_validate(_restore_payload(res.payload, proj.mapping))
    except (ValidationError, TypeError, AttributeError):
        return _fallback(o, local, "invalid_output", "schema_validation_failed")
    model_sugg, problems = anchor_output(out, job.narrative)
    o.suggestions, o.agreement = merge(model_sugg, local)
    o.external_status = "succeeded"
    o.status = "succeeded_with_rejections" if problems else "succeeded"
    return o


def record(db: Session, item: IntakeItem, job: Job, o: Outcome) -> ExtractionRun:
    run = ExtractionRun(intake_item_id=item.id, config_revision_id=job.cfg_rev_id, schema_version=SCHEMA_VERSION,
                        started_at=o.started_at or utcnow(), finished_at=utcnow(), status=o.status, mode=o.mode,
                        development_only=o.development_only, provider=o.provider, model=o.model,
                        prompt_version=o.prompt_version, error_code=o.error_code, latency_ms=o.latency_ms,
                        outbound_chars=o.outbound_chars, outbound_sha256=o.outbound_sha256,
                        suggestions=o.suggestions, external_status=o.external_status,
                        fallback_used=o.fallback_used, agreement=o.agreement)
    db.add(run)
    db.flush()
    category, reasons, urgent = screen(item, o.suggestions, o.status, o.fallback_used)
    item.latest_extraction_id = run.id
    item.extraction_status = run.status
    item.extraction_claimed_at = None
    item.screening_category = category
    item.screening_reasons = reasons
    item.urgent = urgent
    if item.status == "awaiting_screening":
        item.status = "in_review"
    feats = duplicates.features(o.suggestions)
    item.match_patient = feats["patient"]
    item.match_product = feats["product"]
    item.match_reporter = feats["reporter"]
    item.version += 1
    # Technical log carries identifiers and outcome only, never narrative text or credentials.
    log.info("extraction item=%s run=%s mode=%s status=%s fallback=%s", item.item_ref, run.id, run.mode,
             run.status, run.fallback_used)
    audit.record(db, None, "extraction_completed", "intake_item", item.id, entity_ref=item.item_ref,
                 after={"run_id": run.id, "mode": run.mode, "status": run.status, "error_code": run.error_code,
                        "external_status": run.external_status, "fallback_used": run.fallback_used,
                        "development_only": run.development_only, "config_revision_id": job.cfg_rev_id,
                        "screening_category": category, "urgent": urgent},
                 system_actor="extraction-worker")
    duplicates.generate_for(db, item)
    return run


def _job(item: IntakeItem, cfg_rev, claimed_at: datetime | None) -> Job:
    return Job(item.id, item.item_ref, item.narrative, claimed_at, cfg_rev.id, dict(cfg_rev.content),
               external_enabled(), synthetic=True)  # all intake adapters require an explicit synthetic marker


def extract_item(db: Session, item: IntakeItem) -> ExtractionRun:
    """In-transaction extraction (local rules or mocked providers); the worker uses run_extraction_jobs."""
    cfg_rev = config_control.active(db, "extraction")
    job = _job(item, cfg_rev, None)
    return record(db, item, job, compute(job))


def process_pending(db: Session, limit: int = 25) -> int:
    items = db.execute(
        select(IntakeItem).where(IntakeItem.extraction_status == "pending").order_by(IntakeItem.id)
        .limit(limit).with_for_update(skip_locked=True)
    ).scalars().all()
    for item in items:
        _isolated(db, item, lambda: extract_item(db, item))
    return len(items)


def _isolated(db: Session, item: IntakeItem, fn) -> None:
    savepoint = db.begin_nested()
    try:
        fn()
        savepoint.commit()
    except Exception as exc:
        # One poisoned record must not block the queue: keep it visible as uncertain for human handling.
        savepoint.rollback()
        db.info.pop("audit_tail", None)
        log.error("extraction item=%s failed: %s", item.item_ref, type(exc).__name__)
        _record_failure(db, item, type(exc).__name__)


def _claim(maker: sessionmaker) -> Job | None:
    s = get_settings()
    now = utcnow()
    stale = now - timedelta(seconds=s.llm_timeout_seconds + 60)
    with maker() as db:
        item = db.execute(
            select(IntakeItem).where(or_(IntakeItem.extraction_status == "pending",
                                         and_(IntakeItem.extraction_status == "running",
                                              IntakeItem.extraction_claimed_at < stale)))
            .order_by(IntakeItem.id).limit(1).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if item is None:
            return None
        item.extraction_status = "running"
        item.extraction_claimed_at = now
        job = _job(item, config_control.active(db, "extraction"), now)
        db.commit()
        return job


def _finish(maker: sessionmaker, job: Job, outcome: Outcome) -> None:
    with maker() as db:
        item = db.get(IntakeItem, job.item_id, with_for_update=True)
        if item is None or item.extraction_status != "running" or item.extraction_claimed_at != job.claimed_at:
            return  # re-run requested or reclaimed meanwhile; the newer job records the outcome
        _isolated(db, item, lambda: record(db, item, job, outcome))
        db.commit()


def run_extraction_jobs(maker: sessionmaker, budget_seconds: float | None = None) -> int:
    """Background job: in fixture mode process local batches; with an external provider, claim one item at
    a time and call the provider with no transaction open. Stops once the time budget is used."""
    budget = get_settings().extraction_budget_seconds if budget_seconds is None else budget_seconds
    deadline = time.monotonic() + budget
    done = 0
    while time.monotonic() < deadline:
        if not external_enabled():  # no network call possible: process local batches in-transaction
            with maker() as db:
                n = process_pending(db, limit=50)
                db.commit()
            done += n
            if n == 0:
                break
            continue
        job = _claim(maker)
        if job is None:
            break
        try:
            outcome = compute(job)
        except Exception as exc:  # never leave a claimed item without an outcome
            log.error("extraction item=%s compute failed: %s", job.item_ref, type(exc).__name__)
            with maker() as db:
                item = db.get(IntakeItem, job.item_id, with_for_update=True)
                _record_failure(db, item, type(exc).__name__)
                db.commit()
            done += 1
            continue
        _finish(maker, job, outcome)
        done += 1
    return done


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
    item.extraction_claimed_at = None
    item.screening_category, item.screening_reasons, item.urgent = category, reasons, urgent
    if item.status == "awaiting_screening":
        item.status = "in_review"
    item.version += 1
    audit.record(db, None, "extraction_completed", "intake_item", item.id, entity_ref=item.item_ref,
                 after={"run_id": run.id, "status": "failed", "error_code": error[:64], "screening_category": category},
                 system_actor="extraction-worker")


def request_rerun(db: Session, user, item: IntakeItem) -> None:
    item.extraction_status = "pending"
    item.extraction_claimed_at = None
    item.version += 1
    audit.record(db, user, "extraction_rerun_requested", "intake_item", item.id, entity_ref=item.item_ref)
