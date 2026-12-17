"""Controlled configuration versions with independent approval.

Lifecycle: proposed -> (automated test) -> approved (independent signer) -> active -> superseded.
Historical extraction runs and clocks keep the id of the exact revision they used. Rollback is a new
proposal carrying the content of an earlier version, so it goes through the same controls.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, clocks
from .audit import canonical
from .clock import utcnow
from .extraction import rules as local_rules
from .extraction.provider import PROMPT_VERSION, PROVIDERS
from .extraction.schema import SCHEMA_VERSION
from .models import ConfigRevision, User
from .signatures import sign


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExtractionConfig(Strict):
    prompt_version: str
    schema_version: str
    local_rules_version: str
    external_provider: Literal["anthropic", "openai_compatible", "bedrock", "ollama"]
    external_model: str = Field(default="", max_length=128)
    external_base_url: str = Field(default="", max_length=256)
    known_products: list[str] = Field(min_length=1)
    product_pattern: str = ""

    @model_validator(mode="after")
    def fixed_provider_endpoint(self):
        if self.external_provider in ("bedrock", "ollama") and self.external_base_url:
            raise ValueError("Leave external_base_url empty for Bedrock or Ollama; the deployment sets the endpoint")
        return self

    @field_validator("product_pattern")
    @classmethod
    def compiles(cls, v: str) -> str:
        re.compile(v)
        return v

    @field_validator("external_base_url")
    @classmethod
    def https_endpoint(cls, v: str) -> str:
        if v and not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[\w./-]*)?$", v):
            raise ValueError("external_base_url must be an https:// URL without credentials or query")
        return v


class ExpeditedApplies(Strict):
    seriousness: Literal["serious"]
    expectedness: Literal["unexpected"]


class ExpeditedRule(Strict):
    calendar_days: int = Field(ge=1, le=90)
    applies_to: ExpeditedApplies
    due_interpretation: Literal["end_of_local_calendar_day"]
    assumption_label: str


class ClockRules(Strict):
    rule_version: str
    timezone: str
    triage_target_hours: int = Field(ge=1, le=168)
    expedited_rule: ExpeditedRule


class AlertPolicy(Strict):
    policy_version: str
    prebreach_hours: list[int] = Field(min_length=1)
    escalate_before_due_hours: int = Field(ge=1)
    escalate_unacknowledged_after_hours: int = Field(ge=1)
    triage_prebreach_hours: int = Field(ge=1)


SCHEMAS = {"extraction": ExtractionConfig, "clock_rules": ClockRules, "alert_policy": AlertPolicy}


def defaults(llm_model: str, llm_provider: str = "anthropic", llm_base_url: str = "") -> dict[str, dict]:
    return {
        "extraction": {
            "prompt_version": PROMPT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "local_rules_version": local_rules.RULES_VERSION,
            "external_provider": llm_provider if llm_provider in PROVIDERS else "anthropic",
            "external_model": llm_model,
            "external_base_url": "" if llm_provider in ("bedrock", "ollama") else llm_base_url,
            "known_products": ["Biologic-X", "Biologic-Y", "Biologic-Z"],
            "product_pattern": r"Biologic-[A-Z]",
        },
        "clock_rules": {
            "rule_version": "pilot-clock-v1",
            "timezone": "Europe/Zurich",
            "triage_target_hours": 24,
            "expedited_rule": {
                "calendar_days": 15,
                "applies_to": {"seriousness": "serious", "expectedness": "unexpected"},
                "due_interpretation": "end_of_local_calendar_day",
                "assumption_label": (
                    "Pilot assumption: client-stated 15 calendar days for serious unexpected cases only; "
                    "day zero calendar date in Europe/Zurich; due at end of the due day. Not a complete "
                    "regulatory rulebook; confirm with PV/QA before production."
                ),
            },
        },
        "alert_policy": {
            "policy_version": "pilot-alerts-v1",
            "prebreach_hours": [72, 24],
            "escalate_before_due_hours": 12,
            "escalate_unacknowledged_after_hours": 4,
            "triage_prebreach_hours": 6,
        },
    }


def content_hash(content: dict) -> str:
    return hashlib.sha256(canonical(content).encode()).hexdigest()


def active(db: Session, key: str) -> ConfigRevision:
    rev = db.execute(
        select(ConfigRevision).where(ConfigRevision.config_key == key, ConfigRevision.status == "active")
    ).scalar_one_or_none()
    if rev is None:
        raise RuntimeError(f"No active configuration for {key}")
    return rev


def seed(db: Session, llm_model: str, llm_provider: str = "anthropic", llm_base_url: str = "") -> None:
    now = utcnow()
    for key, content in defaults(llm_model, llm_provider, llm_base_url).items():
        exists = db.execute(select(ConfigRevision.id).where(ConfigRevision.config_key == key)).first()
        if exists:
            continue
        rev = ConfigRevision(
            config_key=key, version=1, content=content, content_hash=content_hash(content), status="active",
            rationale="Installation baseline. Seeded by the installer; not independently approved. "
                      "Any change must follow the proposal/test/approval workflow.",
            proposed_by=None, proposed_at=now, test_status="baseline", activated_at=now,
        )
        db.add(rev)
        db.flush()
        audit.record(db, None, "config_baseline_seeded", "config", rev.id, entity_ref=f"{key} v1",
                     revision=1, after=content, system_actor="installer")


def to_dict(r: ConfigRevision) -> dict:
    return {c.name: getattr(r, c.name) for c in r.__table__.columns}


def propose(db: Session, user: User, key: str, content: dict, rationale: str) -> ConfigRevision:
    if key not in SCHEMAS:
        raise HTTPException(404, "Unknown configuration key")
    if len(rationale.strip()) < 10:
        raise HTTPException(422, "A rationale of at least 10 characters is required")
    try:
        SCHEMAS[key].model_validate(content)
    except ValidationError as exc:
        raise HTTPException(422, f"Configuration does not match schema: {exc.errors()[0]['msg']}")
    last = db.execute(
        select(ConfigRevision.version).where(ConfigRevision.config_key == key).order_by(ConfigRevision.version.desc())
    ).scalars().first() or 0
    rev = ConfigRevision(
        config_key=key, version=last + 1, content=content, content_hash=content_hash(content), status="proposed",
        rationale=rationale, proposed_by=user.id, proposed_at=utcnow(), test_status="not_run",
    )
    db.add(rev)
    db.flush()
    audit.record(db, user, "config_proposed", "config", rev.id, entity_ref=f"{key} v{rev.version}",
                 revision=rev.version, reason=rationale, after=content)
    return rev


def _clock_suite(content: dict) -> list[dict]:
    rules = content
    days = rules["expedited_rule"]["calendar_days"]
    tz = rules["timezone"]

    def item(i, at=None, d=None, status="source_timestamp"):
        return SimpleNamespace(id=i, item_ref=f"T{i}", receipt_status=status, company_received_at=at,
                               company_received_date=d)

    def crit(*ids):
        return [{"item_id": i, "status": "present"} for i in ids]

    def case(mapping):
        return {"criteria": mapping}

    utc = timezone.utc
    results = []

    def check(name, ok):
        results.append({"check": name, "passed": bool(ok)})

    a = item(1, datetime(2026, 12, 1, 7, 0, tzinfo=utc))
    b = item(2, datetime(2026, 12, 13, 10, 0, tzinfo=utc))
    full = case({c: crit(1) for c in clocks.CRITERIA})
    r = clocks.compute_initial(full, {1: a}, None, False, rules)
    check("all criteria in one receipt uses company receipt date", r["day_zero_local_date"] == date(2026, 12, 1))
    check("provisional before medical assessment", r["status"] == "provisional")
    split = case({**{c: crit(1) for c in clocks.CRITERIA}, "suspect_product": crit(2)})
    r = clocks.compute_initial(split, {1: a, 2: b}, None, False, rules)
    check("late criterion completes day zero", r["day_zero_local_date"] == date(2026, 12, 13))
    unk = item(3, status="unknown")
    r = clocks.compute_initial(case({c: crit(3) for c in clocks.CRITERIA}), {3: unk}, None, False, rules)
    check("unknown receipt never produces a date", r["status"] == "unknown_start" and r["due_at"] is None)
    su = {"seriousness": "serious", "expectedness": "unexpected"}
    r = clocks.compute_initial(full, {1: a}, su, True, rules)
    check("serious unexpected verified clock uses configured days",
          r["status"] == "verified" and r["due_date"] == date(2026, 12, 1) + timedelta(days=days))
    r = clocks.compute_initial(full, {1: a}, {"seriousness": "non_serious", "expectedness": "unexpected"}, True, rules)
    check("non-serious case gets no pilot deadline", r["status"] == "no_pilot_rule" and r["due_at"] is None)
    late_night = item(4, datetime(2026, 3, 28, 23, 30, tzinfo=utc))  # 00:30 local on 29 Mar (DST day)
    r = clocks.compute_initial(case({c: crit(4) for c in clocks.CRITERIA}), {4: late_night}, su, True, rules)
    check("pilot timezone calendar date applied across UTC midnight / DST",
          tz != "Europe/Zurich" or r["day_zero_local_date"] == date(2026, 3, 29))
    return results


def _extraction_suite(content: dict) -> list[dict]:
    products = content["known_products"]
    pattern = content["product_pattern"]
    cases = [
        ("Reporter R-SYN-900 reports P-SYN-900 had a rash after %s." % products[0],
         {"patient": "present", "reporter": "present", "suspect_product": "present", "adverse_event": "present"}),
        ("Richiesta R-SYN-901: orari del servizio. Non viene segnalato alcun evento avverso.",
         {"adverse_event": "absent", "suspect_product": "absent"}),
        ("Alguien comentó que tuvo una reacción, sin indicar qué producto.",
         {"adverse_event": "uncertain", "patient": "absent"}),
    ]
    results = []
    for text, expected in cases:
        out = local_rules.extract(text, products, pattern)
        for crit, exp in expected.items():
            got = getattr(out.criteria, crit).status
            results.append({"check": f"local rules {crit} on smoke text", "passed": got == exp})
    unseen = local_rules.extract("Reporter R-SYN-902 says P-SYN-902 developed hiccups after %s." % products[0],
                                 products, pattern)
    results.append({"check": "unrecognised event wording is never marked absent",
                    "passed": unseen.criteria.adverse_event.status != "absent"})
    return results


def _alert_suite(content: dict) -> list[dict]:
    p = content["prebreach_hours"]
    return [
        {"check": "pre-breach thresholds strictly descending", "passed": p == sorted(p, reverse=True) and len(set(p)) == len(p)},
        {"check": "escalation happens before due time", "passed": content["escalate_before_due_hours"] > 0},
        {"check": "escalation window inside last pre-breach alert",
         "passed": content["escalate_before_due_hours"] <= min(p)},
    ]


def run_tests(db: Session, user: User, rev_id: int) -> ConfigRevision:
    rev = db.get(ConfigRevision, rev_id, with_for_update=True)
    if rev is None:
        raise HTTPException(404, "Configuration revision not found")
    if rev.status != "proposed":
        raise HTTPException(409, f"Only proposed revisions can be tested (status: {rev.status})")
    suite = {"clock_rules": _clock_suite, "extraction": _extraction_suite, "alert_policy": _alert_suite}[rev.config_key]
    try:
        results = suite(rev.content)
    except Exception as exc:  # a crashing configuration is a failed test, not a server error
        results = [{"check": "suite executed", "passed": False, "error": type(exc).__name__}]
    passed = all(r["passed"] for r in results)
    rev.test_status = "passed" if passed else "failed"
    rev.test_report = {"results": results, "executed_by": user.username, "content_hash": rev.content_hash}
    rev.tested_at = utcnow()
    audit.record(db, user, "config_tested", "config", rev.id, entity_ref=f"{rev.config_key} v{rev.version}",
                 revision=rev.version, after={"test_status": rev.test_status, "checks": len(results)})
    return rev


def approve(db: Session, user: User, rev_id: int, password: str, reason: str) -> ConfigRevision:
    rev = db.get(ConfigRevision, rev_id, with_for_update=True)
    if rev is None:
        raise HTTPException(404, "Configuration revision not found")
    if rev.proposed_by == user.id:
        raise HTTPException(403, "Independent approval required: the proposer cannot approve their own change")
    if rev.status != "proposed" or rev.test_status != "passed":
        raise HTTPException(409, "Only proposed revisions with passing tests can be approved")
    sig = sign(db, user, password, "config_approval", "config", rev.id, rev.version, rev.content_hash)
    rev.status = "approved"
    rev.approved_by = user.id
    rev.approved_at = sig.signed_at
    rev.approval_signature_id = sig.id
    rev.decision_reason = reason
    audit.record(db, user, "config_approved", "config", rev.id, entity_ref=f"{rev.config_key} v{rev.version}",
                 revision=rev.version, reason=reason, signature_id=sig.id)
    return rev


def reject(db: Session, user: User, rev_id: int, reason: str) -> ConfigRevision:
    rev = db.get(ConfigRevision, rev_id, with_for_update=True)
    if rev is None or rev.status not in ("proposed", "approved"):
        raise HTTPException(409, "Only proposed or approved revisions can be rejected")
    if len(reason.strip()) < 10:
        raise HTTPException(422, "A reason of at least 10 characters is required")
    rev.status = "rejected"
    rev.decision_reason = reason
    audit.record(db, user, "config_rejected", "config", rev.id, entity_ref=f"{rev.config_key} v{rev.version}",
                 revision=rev.version, reason=reason)
    return rev


def activate(db: Session, user: User, rev_id: int) -> ConfigRevision:
    rev = db.get(ConfigRevision, rev_id, with_for_update=True)
    if rev is None or rev.status != "approved" or rev.approval_signature_id is None:
        raise HTTPException(409, "Only independently approved revisions can be activated")
    if content_hash(rev.content) != rev.content_hash:
        raise HTTPException(409, "Content hash mismatch; activation refused")
    current = active(db, rev.config_key)
    now = utcnow()
    current.status = "superseded"
    current.superseded_at = now
    db.flush()
    rev.status = "active"
    rev.activated_at = now
    audit.record(db, user, "config_activated", "config", rev.id, entity_ref=f"{rev.config_key} v{rev.version}",
                 revision=rev.version, before={"active_version": current.version}, after={"active_version": rev.version})
    return rev


def propose_rollback(db: Session, user: User, rev_id: int, rationale: str) -> ConfigRevision:
    old = db.get(ConfigRevision, rev_id)
    if old is None:
        raise HTTPException(404, "Configuration revision not found")
    return propose(db, user, old.config_key, old.content, f"Rollback to v{old.version}: {rationale}")
