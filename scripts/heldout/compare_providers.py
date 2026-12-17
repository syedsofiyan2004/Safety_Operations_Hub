"""Bounded live comparison on a fixed, multilingual subset of frozen held-out v2."""
import argparse
import json
import statistics
import sys
from unittest.mock import patch
from collections import Counter

from app import config_control, duplicates
from app.config import get_settings
from app.extraction import provider
from app.extraction.service import Job, compute
from app.screening import screen
from evaluate_heldout_v2 import DATA, Scorer, duplicate_eval, make_item, verify_manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("rules", "ollama", "bedrock"))
    parser.add_argument("--model", default="")
    args = parser.parse_args()
    allowed = {"amazon.nova-lite-v1:0", "amazon.nova-micro-v1:0"}
    if args.arm == "bedrock" and args.model not in allowed:
        parser.error("This bounded run allows in-region Nova Lite or Micro only")
    if args.arm != "rules" and not args.model:
        parser.error("--model is required for inference")

    verify_manifest()
    rows = {r["source_id"]: r for r in map(json.loads, (DATA / "inputs/intake-heldout-v2.jsonl").read_text(
        encoding="utf-8").splitlines())}
    assert all(row["synthetic"] is True for row in rows.values())
    doc = json.loads((DATA / "labels/expected-heldout-v2.json").read_text(encoding="utf-8"))
    labels = {label["source_id"]: label for label in doc["labels"]}
    pairs = [next(p for p in doc["duplicate_pairs"] if p["stratum"] == k)
             for k in ("no_token", "token", "hard_negative")]
    ids = list(dict.fromkeys(sid for pair in pairs for sid in (pair["left"], pair["right"])))
    for language, scenario in zip(("en", "de", "fr", "it", "es"),
                                  ("no_ae", "vague", "missing_product", "missing_patient", "negated_ae")):
        ids.append(next(sid for sid in rows if labels[sid]["language"] == language
                        and labels[sid]["scenario"] == scenario))
    assert len(ids) <= 11
    settings = get_settings()
    settings.extraction_mode = {"rules": "fixture", "ollama": "local_ollama", "bedrock": "external_dev"}[args.arm]
    cfg = config_control.defaults(args.model, args.arm)["extraction"]
    scorer, features, outcomes, results = Scorer(), {}, Counter(), []
    original_call = provider.call_provider
    usage = []

    def capture(*args, **kwargs):
        response = original_call(*args, **kwargs)
        usage.append({"input_tokens": response.input_tokens, "output_tokens": response.output_tokens})
        return response

    for i, sid in enumerate(ids):
        item = make_item(i, rows[sid])
        usage.clear()
        with patch.object(provider, "call_provider", side_effect=capture):
            outcome = compute(Job(i, sid, rows[sid]["narrative"], None, 0, cfg, args.arm != "rules", synthetic=True))
        print(f"{args.arm}: {i + 1}/{len(ids)} {outcome.status}", file=sys.stderr, flush=True)
        outcomes[outcome.status] += 1
        queue, _, urgent = screen(item, outcome.suggestions, outcome.status, outcome.fallback_used)
        scorer.add(labels[sid], outcome.suggestions, queue, urgent)
        features[sid] = duplicates.features(outcome.suggestions, rows[sid]["narrative"])
        results.append({"id": sid, "language": item.language, "status": outcome.status, "queue": queue,
                        "fallback": outcome.fallback_used, "latency_ms": outcome.latency_ms,
                        "error": outcome.error_code, **(usage[0] if usage else {})})
    score = scorer.result()
    latencies = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    print(json.dumps({
        "arm": args.arm, "model": args.model or cfg["local_rules_version"],
        "endpoint": provider.resolve_base_url(args.arm, None),
        "outcomes": outcomes, "median_latency_ms": statistics.median(latencies) if latencies else None,
        "criteria_accuracy": score["criteria_accuracy"], "queue_accuracy": score["screening_queue_accuracy"],
        "unsafe_routes": score["unsafe_signal_routed_to_no_signal_review"],
        "duplicates": duplicate_eval(features, labels, pairs), "records": results,
    }, indent=2))


if __name__ == "__main__":
    main()
