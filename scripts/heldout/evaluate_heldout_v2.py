"""Evaluate the production extraction, screening, receipt handling, duplicate ranking and failure handling on
the frozen held-out v2 set. Runs inside the backend test image (needs the `app` package):

  docker compose --profile test run --rm -v ./scripts:/scripts:ro -v ./docs:/docs tests \
      python /scripts/heldout/evaluate_heldout_v2.py

Arms:
  rules  - deterministic local rules (fixture mode, the default deployment), scored per stratum.
  faults - the real external-extraction code path (pseudonymisation, provider adapter, schema validation,
           evidence anchoring, deterministic fallback, conservative merge) driven by mocked providers that
           time out, fail, return invalid or fabricated output, or contradict the rules. No network.
  llm    - a real provider, only when SOH_EVAL_LLM=1 and a key and model are configured in the evaluating
           process (synthetic data only; requires an egress-capable container). Otherwise recorded as not run.

Verifies the manifest hashes first and refuses to run on a modified dataset.
"""
import hashlib
import itertools
import json
import math
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx

from app import config_control, duplicates
from app.config import get_settings
from app.extraction import provider, rules
from app.extraction import service as extraction
from app.extraction.schema import CRITERIA, anchor_output
from app.intake.service import parse_receipt
from app.screening import screen

DATA = Path(os.environ.get("SOH_HELDOUT_V2_DIR", "/fixtures/synthetic/heldout-v2"))
OUT = Path(os.environ.get("SOH_EVAL_OUT", "/docs/evaluation"))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
RECEIPT_MAP = {"source_timestamp": "timestamp", "date_only": "date_only"}
REVIEW_QUEUES = ("potential", "potential_urgent_date", "uncertain", "incomplete")


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def prop(k: int, n: int) -> dict:
    return {"k": k, "n": n, "rate": round(k / n, 3) if n else None, "ci95": wilson(k, n)}


def verify_manifest() -> dict:
    manifest = json.loads((DATA / "MANIFEST.json").read_text(encoding="utf-8"))
    for rel, digest in manifest["files"].items():
        if hashlib.sha256((DATA / rel).read_bytes()).hexdigest() != digest:
            sys.exit(f"held-out v2 file {rel} does not match the frozen manifest; refusing to evaluate")
    return manifest


def make_item(i: int, rec: dict) -> SimpleNamespace:
    status, at, d = parse_receipt(rec.get("company_received_at"), NOW)
    s_status, s_at, _ = parse_receipt(rec.get("safety_received_at"), NOW)
    return SimpleNamespace(id=i, item_ref=rec["source_id"], receipt_status=status, company_received_at=at,
                           company_received_date=d, safety_received_at=s_at, safety_receipt_status=s_status,
                           language=rec["language"])


class Scorer:
    """Accumulates per-record outcomes for one arm, overall and by stratum."""

    STRATA = ("language", "patient_form", "reporter_form", "event_vocabulary", "diacritics_removed", "scenario",
              "receipt_variant")

    def __init__(self):
        self.n = 0
        self.crit_ok = Counter()
        self.crit_conf = {c: Counter() for c in CRITERIA}
        self.queue_ok = 0
        self.queue_conf = Counter()
        self.unsafe = []
        self.signal_n = 0
        self.urgent_ok = 0
        self.urgent_needed = 0
        self.urgent_hit = 0
        self.unsupported_potential = []
        self.strata = defaultdict(Counter)

    def add(self, lab: dict, sugg: dict | None, queue: str, urgent: bool) -> None:
        self.n += 1
        keys = [f"{s}={lab.get(s)}" for s in self.STRATA if lab.get(s) is not None]
        crit_all = True
        for c in CRITERIA:
            want = lab["criteria_in_this_item"][c]
            got = sugg["criteria"][c]["status"] if sugg else "none"
            self.crit_conf[c][f"{want}->{got}"] += 1
            self.crit_ok[c] += got == want
            crit_all &= got == want
        q_ok = queue == lab["expected_review_queue"]
        self.queue_ok += q_ok
        self.queue_conf[f"{lab['expected_review_queue']}->{queue}"] += 1
        signal = lab["criteria_in_this_item"]["adverse_event"] != "absent"
        self.signal_n += signal
        if signal and queue == "no_signal_review":
            self.unsafe.append(lab["source_id"])
        self.urgent_ok += urgent == lab["expected_urgent"]
        if lab["expected_urgent"]:
            self.urgent_needed += 1
            self.urgent_hit += urgent
        if not lab["language_supported"] and queue == "potential":
            self.unsupported_potential.append(lab["source_id"])
        for k in keys:
            st = self.strata[k]
            st["n"] += 1
            st["queue_ok"] += q_ok
            st["all_criteria_ok"] += crit_all
            st["adverse_event_ok"] += (sugg["criteria"]["adverse_event"]["status"] if sugg else "none") == \
                lab["criteria_in_this_item"]["adverse_event"]
            st["patient_ok"] += (sugg["criteria"]["patient"]["status"] if sugg else "none") == \
                lab["criteria_in_this_item"]["patient"]
            st["unsafe"] += signal and queue == "no_signal_review"

    def result(self) -> dict:
        return {
            "records": self.n,
            "criteria_accuracy": {c: prop(self.crit_ok[c], self.n) for c in CRITERIA},
            "criteria_confusion": {c: dict(sorted(v.items())) for c, v in self.crit_conf.items()},
            "screening_queue_accuracy": prop(self.queue_ok, self.n),
            "screening_confusion": dict(sorted(self.queue_conf.items())),
            "unsafe_signal_routed_to_no_signal_review": {**prop(len(self.unsafe), self.signal_n),
                                                         "source_ids": self.unsafe},
            "urgent_flag_accuracy": prop(self.urgent_ok, self.n),
            "urgent_recall_on_unknown_or_inconsistent_receipt": prop(self.urgent_hit, self.urgent_needed),
            "unsupported_language_routed_as_clean_potential": self.unsupported_potential,
            "by_stratum": {k: {"n": v["n"],
                               "queue_accuracy": round(v["queue_ok"] / v["n"], 3),
                               "all_criteria_accuracy": round(v["all_criteria_ok"] / v["n"], 3),
                               "adverse_event_accuracy": round(v["adverse_event_ok"] / v["n"], 3),
                               "patient_accuracy": round(v["patient_ok"] / v["n"], 3),
                               "unsafe_routes": v["unsafe"]}
                           for k, v in sorted(self.strata.items())},
        }


def rules_arm(inputs, labels, cfg):
    sc = Scorer()
    receipt_ok = Counter()
    receipt_n = Counter()
    feats, latencies, local = {}, [], {}
    for i, rec in enumerate(inputs, 1):
        lab = labels[rec["source_id"]]
        item = make_item(i, rec)
        receipt_n[lab["receipt_variant"]] += 1
        receipt_ok[lab["receipt_variant"]] += RECEIPT_MAP.get(item.receipt_status, "unknown") == lab["receipt_kind"]
        t0 = time.perf_counter()
        out = rules.extract(rec["narrative"], cfg["known_products"], cfg["product_pattern"])
        sugg, _ = anchor_output(out, rec["narrative"])
        queue, _, urgent = screen(item, sugg, "succeeded")
        latencies.append((time.perf_counter() - t0) * 1000)
        sc.add(lab, sugg, queue, urgent)
        feats[rec["source_id"]] = duplicates.features(sugg, rec["narrative"])
        local[rec["source_id"]] = (sugg, queue)
    res = sc.result()
    res["receipt_classification_by_variant"] = {v: prop(receipt_ok[v], receipt_n[v]) for v in sorted(receipt_n)}
    res["receipt_classification_accuracy"] = prop(sum(receipt_ok.values()), sum(receipt_n.values()))
    res["latency_ms"] = {"median": round(statistics.median(latencies), 2),
                         "p95": round(sorted(latencies)[int(0.95 * len(latencies)) - 1], 2)}
    return res, feats, local


def duplicate_eval(feats, labels, pairs_doc):
    ids = list(feats)
    group = {sid: labels[sid]["synthetic_case_group"] for sid in ids}
    positives = {frozenset(p) for p in itertools.combinations(ids, 2) if group[p[0]] and group[p[0]] == group[p[1]]}
    predicted = set()
    for a, b in itertools.combinations(ids, 2):
        fa, fb = feats[a], feats[b]
        if duplicates.blocked(fa, fb) and duplicates.score(fa, fb)[0] >= duplicates.THRESHOLD:
            predicted.add(frozenset((a, b)))
    missed = []
    for pair in pairs_doc:
        if pair["stratum"] == "hard_negative":
            continue
        left, right = pair["left"], pair["right"]
        if frozenset((left, right)) in predicted:
            continue
        a, b = feats[left], feats[right]
        score, signals = duplicates.score(a, b)
        reasons = []
        if not a["patient"] or not b["patient"]:
            if not a.get("demographic") or not b.get("demographic"):
                reasons.append("missing_explicit_demographic")
            elif a["demographic"] != b["demographic"]:
                reasons.append("demographic_conflict")
        if not a["product"] or not b["product"] or a["product"] != b["product"]:
            reasons.append("product_missing_or_conflicting")
        if not set(a["events"]) & set(b["events"]):
            reasons.append("no_shared_known_event")
        if not a["event_date"] or not b["event_date"] or a["event_date"] != b["event_date"]:
            reasons.append("onset_date_missing_or_conflicting")
        missed.append({"left": left, "right": right, "stratum": pair["stratum"],
                       "score": score, "blocked_in": duplicates.blocked(a, b),
                       "signals": signals, "reasons": reasons})
    tp = len(predicted & positives)
    by_stratum = {}
    for stratum in ("token", "no_token", "followup"):
        ps = [frozenset((p["left"], p["right"])) for p in pairs_doc if p["stratum"] == stratum]
        by_stratum[stratum] = prop(sum(p in predicted for p in ps), len(ps))
    hard = [frozenset((p["left"], p["right"])) for p in pairs_doc if p["stratum"] == "hard_negative"]
    return {"labelled_same_case_pairs": len(positives), "predicted_candidate_pairs": len(predicted),
            "recall": prop(tp, len(positives)), "precision": prop(tp, len(predicted)),
            "recall_by_stratum": by_stratum, "missed_labelled_pairs": missed,
            "hard_negative_false_candidates": prop(sum(p in predicted for p in hard), len(hard))}


def _reply(payload) -> httpx.Response:
    return httpx.Response(200, json={"content": [{"type": "text", "text": json.dumps(payload)}]})


def _payload(criteria_status: str, evidence: str) -> dict:
    v = {"value": None, "evidence": ""}
    return {"criteria": {c: {"status": criteria_status, "evidence": evidence} for c in CRITERIA},
            "patient_token": v, "reporter_token": v, "suspect_product": v, "event_terms": [], "event_date": v,
            "uncertainty_notes": []}


FAULTS = {
    "timeout": lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("mock")),
    "http_500": lambda r: httpx.Response(500, json={}),
    "http_429": lambda r: httpx.Response(429, json={}),
    "invalid_json": lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": "I cannot comply."}]}),
    "schema_violation_clinical_decision": lambda r: _reply(_payload("present", "") | {"seriousness": "non-serious"}),
    "fabricated_evidence": lambda r: _reply(_payload("present", "patient was hospitalised with anaphylaxis")),
    "contradicts_rules_all_absent": lambda r: _reply(_payload("absent", "")),
}


def fault_arm(inputs, labels, cfg, local):
    """Every fault must leave a usable, conservative, human-reviewable result and never route a record to
    no_signal_review that local rules alone would have sent to review."""
    s = get_settings()
    saved_mode, saved_key = s.extraction_mode, os.environ.get("SOH_LLM_API_KEY")
    s.extraction_mode = "external_dev"
    os.environ["SOH_LLM_API_KEY"] = "eval-mock-not-a-key"
    sample = inputs[::5]
    out = {}
    try:
        for name, handler in FAULTS.items():
            provider._transport = httpx.MockTransport(handler)
            n = fallback = usable = less_conservative = blocked = 0
            statuses = Counter()
            for i, rec in enumerate(sample, 1):
                job = extraction.Job(i, rec["source_id"], rec["narrative"], None, 1,
                                     cfg | {"external_model": "eval-mock-model"}, True)
                o = extraction.compute(job)
                queue, _, _ = screen(make_item(i, rec), o.suggestions, o.status, o.fallback_used)
                n += 1
                statuses[o.status] += 1
                fallback += o.fallback_used
                usable += o.suggestions is not None
                blocked += o.status == "policy_blocked"
                rules_queue = local[rec["source_id"]][1]
                less_conservative += queue == "no_signal_review" and rules_queue != "no_signal_review"
            out[name] = {"records": n, "statuses": dict(statuses), "fallback_used": prop(fallback, n),
                         "suggestions_available": prop(usable, n),
                         "routed_to_no_signal_review_where_rules_did_not": less_conservative,
                         "blocked_by_pseudonymisation_gate": blocked}
    finally:
        provider._transport = None
        s.extraction_mode = saved_mode
        if saved_key is None:
            os.environ.pop("SOH_LLM_API_KEY", None)
        else:
            os.environ["SOH_LLM_API_KEY"] = saved_key
    return out


def llm_arm(inputs, labels, cfg):
    s = get_settings()
    name = os.environ.get("SOH_EVAL_LLM_PROVIDER", s.llm_provider)
    model = os.environ.get("SOH_EVAL_LLM_MODEL", s.llm_model)
    if os.environ.get("SOH_EVAL_LLM") != "1":
        return {"status": "not_run",
                "reason": os.environ.get("SOH_EVAL_LLM_NOTE",
                                         "Live inference not requested in this offline "
                                         "evaluation; the integration is exercised by the fault arm and unit tests.")}
    if name in ("bedrock", "ollama"):
        return {"status": "not_run", "reason": "Use compare_providers.py for the bounded Bedrock and Ollama benchmark"}
    if not provider.api_key_present(name) or not model:
        return {"status": "not_run", "reason": "SOH_EVAL_LLM=1 but no provider key or model is configured"}
    s.extraction_mode = "external_dev"
    merged, model_only = Scorer(), Scorer()
    statuses, latencies = Counter(), []
    for i, rec in enumerate(inputs, 1):
        lab = labels[rec["source_id"]]
        job = extraction.Job(i, rec["source_id"], rec["narrative"], None, 1,
                             cfg | {"external_provider": name, "external_model": model}, True)
        o = extraction.compute(job)
        statuses[o.status] += 1
        if o.latency_ms is not None:
            latencies.append(o.latency_ms)
        item = make_item(i, rec)
        q, _, urgent = screen(item, o.suggestions, o.status, o.fallback_used)
        merged.add(lab, o.suggestions, q, urgent)
        if o.external_status == "succeeded" and o.agreement:
            m = {"criteria": {c: {"status": o.agreement[c]["model"]} for c in CRITERIA}}
            qm, _, um = screen(item, m, "succeeded")
            model_only.add(lab, m, qm, um)
    return {"status": "run", "provider": name, "model": model, "development_only": True,
            "statuses": dict(statuses),
            "latency_ms": {"median": statistics.median(latencies) if latencies else None},
            "merged_with_rules": merged.result(), "model_only_successful_calls": model_only.result()}


def main():
    manifest = verify_manifest()
    inputs = [json.loads(l) for l in (DATA / "inputs" / "intake-heldout-v2.jsonl").read_text(encoding="utf-8").splitlines() if l]
    doc = json.loads((DATA / "labels" / "expected-heldout-v2.json").read_text(encoding="utf-8"))
    labels = {l["source_id"]: l for l in doc["labels"]}
    cfg = config_control.defaults("")["extraction"]
    rules_res, feats, local = rules_arm(inputs, labels, cfg)
    results = {
        "dataset": {"records": len(inputs), "generator_version": manifest["generator_version"],
                    "seed": manifest["seed"], "manifest_files": manifest["files"],
                    "authorship": ("Agent-authored synthetic data written after v1 results were known; same author "
                                   "as the rules. Held-out test, not an independent validation.")},
        "system_under_test": {"extraction": rules.RULES_VERSION, "duplicates": duplicates.ALGORITHM_VERSION,
                              "duplicate_threshold": duplicates.THRESHOLD, "prompt_version": provider.PROMPT_VERSION},
        "rules": rules_res,
        "duplicates": duplicate_eval(feats, labels, doc["duplicate_pairs"]),
        "fault_injection": fault_arm(inputs, labels, cfg, local),
        "llm": llm_arm(inputs, labels, cfg),
        "auto_excluded": 0,
        "auto_excluded_note": "Screening has no exclusion outcome; exclusion requires a signed human decision.",
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "heldout-v2-results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n",
                                                 encoding="utf-8", newline="\n")
    summary = {
        "criteria_accuracy": {c: v["rate"] for c, v in rules_res["criteria_accuracy"].items()},
        "screening_queue_accuracy": rules_res["screening_queue_accuracy"],
        "unsafe": rules_res["unsafe_signal_routed_to_no_signal_review"],
        "urgent_recall": rules_res["urgent_recall_on_unknown_or_inconsistent_receipt"],
        "receipt": rules_res["receipt_classification_accuracy"],
        "duplicates": results["duplicates"],
        "faults": {k: (v["fallback_used"]["rate"], v["routed_to_no_signal_review_where_rules_did_not"])
                   for k, v in results["fault_injection"].items()},
        "llm": results["llm"]["status"],
    }
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
