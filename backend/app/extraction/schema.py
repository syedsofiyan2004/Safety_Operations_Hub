"""Strict extraction contract. Extra keys (for example seriousness or causality) are rejected."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "extraction-schema-v1"
CRITERIA = ("patient", "reporter", "suspect_product", "adverse_event")
Status = Literal["present", "absent", "uncertain"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Criterion(Strict):
    status: Status
    evidence: str = Field(default="", max_length=400)


class Criteria(Strict):
    patient: Criterion
    reporter: Criterion
    suspect_product: Criterion
    adverse_event: Criterion


class Value(Strict):
    value: str | None = Field(default=None, max_length=200)
    evidence: str = Field(default="", max_length=400)


class ExtractionOutput(Strict):
    criteria: Criteria
    patient_token: Value
    reporter_token: Value
    suspect_product: Value
    event_terms: list[Value] = Field(default_factory=list, max_length=10)
    event_date: Value
    uncertainty_notes: list[str] = Field(default_factory=list, max_length=10)


def locate(text: str, quote: str) -> tuple[int, int] | None:
    if not quote:
        return None
    idx = text.find(quote)
    if idx < 0:
        return None
    return idx, idx + len(quote)


def anchor_output(out: ExtractionOutput, text: str) -> tuple[dict, list[str]]:
    """Convert a validated output into stored suggestions with verified source offsets.

    Any claimed value whose evidence cannot be found verbatim in the source is downgraded to
    uncertain (criteria) or dropped (values); such fabrications are reported as problems.
    """
    problems: list[str] = []
    criteria = {}
    for name in CRITERIA:
        c: Criterion = getattr(out.criteria, name)
        span = locate(text, c.evidence)
        status = c.status
        if c.status == "present" and span is None:
            status = "uncertain"
            problems.append(f"{name}: evidence not found in source; downgraded to uncertain")
        criteria[name] = {
            "status": status,
            "evidence": c.evidence if span else "",
            "start": span[0] if span else None,
            "end": span[1] if span else None,
        }

    def anchored(v: Value, label: str) -> dict | None:
        if v.value is None:
            return None
        span = locate(text, v.evidence)
        if span is None or not v.value.strip() or v.value.casefold() not in v.evidence.casefold():
            problems.append(f"{label}: value not supported by its verbatim evidence; rejected")
            return None
        return {"value": v.value, "evidence": v.evidence, "start": span[0], "end": span[1]}

    result = {
        "criteria": criteria,
        "patient_token": anchored(out.patient_token, "patient_token"),
        "reporter_token": anchored(out.reporter_token, "reporter_token"),
        "suspect_product": anchored(out.suspect_product, "suspect_product"),
        "event_terms": [t for t in (anchored(v, "event_term") for v in out.event_terms) if t],
        "event_date": anchored(out.event_date, "event_date"),
        "uncertainty_notes": list(out.uncertainty_notes) + problems,
    }
    return result, problems
