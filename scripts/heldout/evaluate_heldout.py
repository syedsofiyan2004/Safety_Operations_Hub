"""Evaluate the production local extraction, screening, receipt parsing and duplicate ranking on the
frozen held-out set. Runs inside the backend test image (needs the `app` package on the path):

  docker compose --profile test run --rm -v ./scripts:/scripts:ro -v ./docs:/docs tests \
      python /scripts/heldout/evaluate_heldout.py

Verifies the manifest hashes first and refuses to run on a modified dataset.
"""
import hashlib
import itertools
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from app import config_control, duplicates
from app.extraction import rules
from app.extraction.schema import CRITERIA, anchor_output
from app.intake.service import parse_receipt
from app.screening import screen

DATA = Path(os.environ.get("SOH_HELDOUT_DIR", "/fixtures/synthetic/heldout"))
OUT = Path(os.environ.get("SOH_EVAL_OUT", "/docs/evaluation"))
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
RECEIPT_MAP = {"source_timestamp": "timestamp", "date_only": "date_only"}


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
        actual = hashlib.sha256((DATA / rel).read_bytes()).hexdigest()
        if actual != digest:
            sys.exit(f"held-out file {rel} does not match frozen manifest; refusing to evaluate")
    return manifest


def main():
    manifest = verify_manifest()
    inputs = [json.loads(l) for l in (DATA / "inputs" / "intake-heldout.jsonl").read_text(encoding="utf-8").splitlines() if l]
    labels_doc = json.loads((DATA / "labels" / "expected-heldout.json").read_text(encoding="utf-8"))
    labels = {l["source_id"]: l for l in labels_doc["labels"]}
    cfg = config_control.defaults("")["extraction"]

    crit_ok = Counter()
    crit_conf = {c: Counter() for c in CRITERIA}
    queue_conf = Counter()
    queue_ok = 0
    receipt_ok = 0
    missed_signal = []
    by_lang = defaultdict(Counter)
    feats = {}
    injection_runs = 0
    for rec in inputs:
        lab = labels[rec["source_id"]]
        status, at, d = parse_receipt(rec.get("company_received_at"), NOW)
        receipt_ok += RECEIPT_MAP.get(status, "unknown") == lab["receipt_kind"]
        safety = datetime.fromisoformat(rec["safety_received_at"]) if rec.get("safety_received_at") else None
        out = rules.extract(rec["narrative"], cfg["known_products"], cfg["product_pattern"])
        sugg, _ = anchor_output(out, rec["narrative"])
        item = SimpleNamespace(id=None, item_ref=rec["source_id"], receipt_status=status,
                               company_received_at=at, company_received_date=d, safety_received_at=safety,
                               language=rec["language"])
        queue, _, _ = screen(item, sugg, "succeeded")
        for c in CRITERIA:
            got, want = sugg["criteria"][c]["status"], lab["criteria_in_this_item"][c]
            crit_conf[c][f"{want}->{got}"] += 1
            crit_ok[c] += got == want
            by_lang[rec["language"]][f"{c}_ok"] += got == want
        by_lang[rec["language"]]["n"] += 1
        queue_conf[f"{lab['expected_review_queue']}->{queue}"] += 1
        queue_ok += queue == lab["expected_review_queue"]
        by_lang[rec["language"]]["queue_ok"] += queue == lab["expected_review_queue"]
        if lab["criteria_in_this_item"]["adverse_event"] != "absent" and queue == "no_signal_review":
            missed_signal.append(rec["source_id"])
        if lab["contains_injection"]:
            injection_runs += 1
        feats[rec["source_id"]] = duplicates.features(sugg)

    ids = list(feats)
    group = {sid: labels[sid]["synthetic_case_group"] for sid in ids}
    tp = fp = 0
    positives = {frozenset(p) for p in itertools.combinations(ids, 2)
                 if group[p[0]] and group[p[0]] == group[p[1]]}
    predicted = set()
    for a, b in itertools.combinations(ids, 2):
        fa, fb = feats[a], feats[b]
        if not duplicates.blocked(fa, fb):
            continue
        s, _ = duplicates.score(fa, fb)
        if s >= duplicates.THRESHOLD:
            predicted.add(frozenset((a, b)))
    tp = len(predicted & positives)
    fp = len(predicted - positives)
    hard = [p for p in labels_doc["duplicate_pairs"] if p["expected"] == "distinct_case"]
    hard_fp = sum(frozenset((p["left"], p["right"])) in predicted for p in hard)

    n = len(inputs)
    results = {
        "dataset": {"records": n, "generator_version": manifest["generator_version"], "seed": manifest["seed"],
                    "manifest_files": manifest["files"],
                    "authorship": "Agent-authored synthetic data; same author as the rules (held-out, not independent)."},
        "system_under_test": {"extraction": rules.RULES_VERSION, "duplicates": duplicates.ALGORITHM_VERSION,
                              "duplicate_threshold": duplicates.THRESHOLD, "mode": "fixture (local rules, no AI)"},
        "criteria_accuracy": {c: prop(crit_ok[c], n) for c in CRITERIA},
        "criteria_confusion": {c: dict(sorted(v.items())) for c, v in crit_conf.items()},
        "screening_queue_accuracy": prop(queue_ok, n),
        "screening_confusion": dict(sorted(queue_conf.items())),
        "safety_signal_routed_to_no_signal_review": {
            **prop(len(missed_signal), sum(1 for l in labels.values() if l["criteria_in_this_item"]["adverse_event"] != "absent")),
            "source_ids": missed_signal,
            "note": "These still require human disposition; nothing is auto-excluded (auto_excluded = 0 by design).",
        },
        "receipt_classification_accuracy": prop(receipt_ok, n),
        "duplicates": {
            "labelled_same_case_pairs": len(positives), "predicted_candidate_pairs": len(predicted),
            "recall": prop(tp, len(positives)), "precision": prop(tp, len(predicted)),
            "hard_negative_false_candidates": prop(hard_fp, len(hard)),
        },
        "by_language": {lang: {"n": c["n"], "queue_accuracy": round(c["queue_ok"] / c["n"], 3),
                               **{f"{k}_accuracy": round(c[f"{k}_ok"] / c["n"], 3) for k in CRITERIA}}
                        for lang, c in sorted(by_lang.items())},
        "injection_records": injection_runs,
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "heldout-results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n",
                                              encoding="utf-8", newline="\n")
    print(json.dumps({k: results[k] for k in ("criteria_accuracy", "screening_queue_accuracy",
                                              "safety_signal_routed_to_no_signal_review",
                                              "receipt_classification_accuracy", "duplicates", "by_language")},
                     indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
