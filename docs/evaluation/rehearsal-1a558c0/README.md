# Rehearsal verification of 1a558c0 (20 December 2026)

The candidate backend was built directly from commit `1a558c0` and tagged separately from the
existing application and presentation images. The existing frontend image was reused because the
multilingual revision changed only backend code. The isolated rehearsal database and the
rehearsal project's `soh_test` database were used for browser/API and load/regression tests,
respectively. Neither the original application nor the presentation project was restarted or tested.

## Results

| Check | Result |
|---|---|
| 12,600-record load | 12,600 accounted for, 12,411 accepted, 128 exact repeats, 61 quarantined |
| Local extraction | 12,411 processed, 0 pending, 0 automatically excluded |
| Ingest | 208.04 s (60.6 rows/s), acknowledgement 0.11–0.22 s |
| Extraction and duplicate generation | 220.33 s (56.3 items/s), 528 candidates |
| Browser workflows | 6 passed in 47.5 s |
| Backend regressions | 63 passed in 105.11 s, one existing Starlette/httpx warning |
| API walkthrough | Batch 10, 8 accepted, 1 quarantined; cases 12–16; duplicate decision 31; export 3 ACK; evidence hashes and audit chain verified |
| Changed-symptom follow-up | Case 14 retained rash initial receipt (13 Dec), new hospitalization receipt (19 Dec) and distinct provisional follow-up deadline (3 Jan) |
| Governed version synchronization | Rehearsal extraction revision 4, version 2 active, both effective/configured local-rules-v4 |
| Image rollback and redeploy | v3 then v4, 17 cases and 13 batches retained; audit verified both ways |

The previous load run took about 173 s for ingestion and 163 s for extraction and generated 2,003
candidates. The current run was slower, while producing fewer candidates under the tighter matcher.
Browser, API, rollback and study preparation activity occurred concurrently, so this workstation
comparison cannot isolate the performance effect of the matcher. Random token collision load data
has no duplicate ground truth; candidate count is not precision or recall. The load test measures
single-worker local processing, not live cloud inference, representative arrival patterns or UI at scale.
The [load JSON](load-test-results.json) contains the per-batch results.

## Operational metrics

The live rehearsal API returned the [measurement snapshot](metrics.json) after browser and API
workflows, including retained prior rehearsal data. Case triage within 24 hours was 2/14 (14.3%),
12 were late and three unknown day-zero cases were excluded. Item triage was 2/23 (8.7%) within 24 h,
21 late, three unknown receipt exclusions. No pending item was past target at the snapshot.
Historical synthetic receipt dates deliberately exercise overdue and delayed handover paths;
these are synthetic operational measurements, not human processing time or service-level attainment.
Of five eligible verified due clocks, four had on-time simulated ACKs and one was pending and not due.
There were zero late simulated ACKs or overdue open verified clocks at that snapshot. The metric
partition and triage denominators reconciled. No item was auto-excluded. The changed-symptom clock
snapshot is [followup.json](followup.json), and confirms human source linkage can preserve an independent
follow-up clock when symptoms differ and a duplicate candidate is not required.

The processor effort KPI showed zero completed manual and assisted sessions, zero participants,
three abandoned automated sessions, `insufficient_sample` and null reduction/target values.
A separate study project on port 8083 now contains 30 accepted synthetic reports, zero timing sessions
and no cases, confirmed in [study-readiness.json](study-readiness.json). See [study protocol](../../processor-timing-study.md). Real participants are required.

## Release preparation

The [presentation rollout/rollback runbook](../../presentation-release.md) retains old image tags,
uses the same named volumes, takes a backup before cutover, and includes a frontend restart to refresh
nginx upstream addresses. The rehearsal rollback discovered a transient 502 until nginx was restarted;
after that, both rollback and redeploy preserved case/batch counts and the audit chain. No presentation
cutover was performed. No new production feature or data migration was needed. Rehearsal services
were stopped after validation, with volumes retained. The study instance remains running.

The regression command after the load test completed was:

```powershell
docker compose -p soh-rehearsal --env-file .local/rehearsal/compose.env -f docker-compose.yml -f docker-compose.demo.yml --profile test run -T --rm --no-deps tests pytest --tb=short --show-capture=no tests/test_clocks.py tests/test_workflow.py tests/test_workflow_integrity.py tests/test_operations.py tests/test_assisted_workflow.py tests/test_alerts.py tests/test_duplicates.py
```

The test suite resets only rehearsal `soh_test`; the load JSON is retained separately.
