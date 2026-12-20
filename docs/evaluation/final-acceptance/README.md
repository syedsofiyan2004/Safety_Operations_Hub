# Final synthetic acceptance evidence — 20 December 2026

**Verdict:** The approved synthetic pilot workflow passed functional acceptance in the isolated
rehearsal stack. The four client performance targets are assessed separately below. The final
client discovery approval covers five languages and channels, conservative human review, original
company receipt, independently assessed follow-ups, proactive reporting risk and escalation,
attributable and signed actions, controlled changes, and simulated SafetyOne import.
The discovery transcript stays outside product Git history.

## Release and test scope

- Backend image `capstone-1a558c0`, frontend `enterprise-readiness` (source commit `b353578`),
  rehearsal port 8082 in offline fixture extraction mode.
- The fresh cohort script [acceptance_rehearsal.py](../../../scripts/demo/acceptance_rehearsal.py)
  targets only rehearsal and creates unique synthetic source IDs. Each run adds evidence to retained
  data. It does not reset the application tables. The disposable rehearsal `soh_test` database
  was used for backend regression tests, with its normal schema-reset fixture.
- **128/128 backend tests passed** in 329.18 seconds, with one existing Starlette/httpx
  deprecation warning. **10/10 Playwright workflows passed** in 2.2 minutes, including intake,
  medical verification, gateway, assignment, audit, provider configuration, responsive layouts,
  loading and failure recovery, and timing workflow abandonment. The production frontend build
  passed. No reproducible product defect was found that required a code change in this acceptance run.
- Browser automation adds synthetic cases and signed test actions to rehearsal. No test traffic
  was directed to the original application (8080) or presentation (8081); their existing container
  image IDs and startup times were checked. All 10 application screenshots in
  [docs/screenshots](../../screenshots) were refreshed from the actual browser run.

## Fresh cohort

Run ID **ACC-20261220T182409-572ad3**. Five single-record batches used actual email EML, call
transcript, CRM CSV, social vendor JSON and sales CSV adapters, with English, German, French,
Italian and Spanish reports respectively. A sixth JSONL batch supplied seven additional accepted
records and a malformed-language row. The twelve accepted records formed nine cases and one
human-confirmed duplicate pair. Automated actions were explicitly identified as synthetic acceptance
in disposition and medical rationale. The full persisted measurements and record IDs are in
[cohort-results.json](cohort-results.json).

| Acceptance check | Observed result |
|---|---|
| Intake and reconciliation | 13/13 accounted for; 12 accepted, 1 quarantined; 6/6 batches reconciled |
| Source preservation | Five native-adapter narratives and original company receipt times matched; source IDs, channels and languages verified |
| Minimum criteria extraction | 48/48 expected criterion statuses (12 records, 4 criteria each); no safety records routed to no-signal review |
| Missing product and split criteria | Case 30 initially awaiting criteria, moved day zero to receipt of completing source; no original receipt overwritten |
| Duplicate | Cross-channel/language candidate confirmed by human-role API action; two retained sources, initial day zero preserved |
| Unknown receipt | Case 31 no due time, export attempt returned HTTP 409; excluded from hour-level measurement |
| Follow-up | Case 32: initial German rash non-serious; Spanish hospitalization changed seriousness; independently verified follow-up due date and ACK; initial has no pilot rule |
| Pre-deadline alert | Case 29: prebreach_24h created before due; escalated within 12 h, supervisor acknowledgement recorded |
| Human decisions and signatures | Processor verification, medical assessment, follow-up significance, quarantine disposition and supervisor release exercised |
| Simulator handoff | Seven eligible verified clocks, seven on-time simulated ACKs, zero late or outstanding in cohort |
| XML rejection/retry | Export 11: rejected then accepted; verified clock remained open after rejection; final ACK echoed payload hash |
| Role permissions | All 5 roles: allowed read HTTP 200 and restricted action HTTP 403. Admin/auditor audit read also succeeded |
| Audit/inspection | Chain valid; case and inspection ZIP manifests verified by SHA-256 |
| Auto-exclusion | 0 in product measurement before and after cohort |

The complete suites add controlled-clock escalation, duplicate and follow-up regressions, provider
privacy/fallback, immutable evidence, exact-byte manifest verification, governed change approval,
signature and revision invalidation, malformed intake recovery, retry and network-error semantics.
The cohort verifies actual API/worker/database behavior on the running stack; it does not imply that
the demo adapter formats are the client's production export contracts.

## Client targets — measured denominators and limits

| Target | Result | Assessment |
|---|---|---|
| 100% on-time expedited submissions | 7/7 on-time **simulated** ACKs (100%) | Synthetic cohort point target met; actual regulatory submission unverified |
| Every potential case triaged within 24 hours of day zero | 7/8 measurable cases (87.5%); 1 unknown excluded. Recent-receipt measurable cases 7/7; intentionally delayed case 1/1 late | Overall target not met in the stress cohort; a 15-day pre-Safety delay cannot be repaired by intake automation |
| Processor effort reduction ≥40% | 0 manual / 0 assisted human completed tasks | Insufficient sample, no reduction claimed |
| Duplicate retrieval ≥95% | Existing frozen v2 60/62 (96.8%), precision 60/60; accepted native database 60/60 eligible; final fresh v3 19/20 and v4 12/12 | Synthetic point estimates meet target; final fresh reruns were post-hoc after fixes and no independent clinical generalization is established |

Item-level triage was **10/11** within 24 h (90.9%), one late and one unknown receipt excluded.
The deliberate late item was received roughly 360 hours before its processing; other measurable
items took approximately 0.51–3.01 hours from generated company receipt to automated disposition.
This is elapsed synthetic workflow time and not measured human effort. The actual global Operations
before/after snapshot increased measured cases from 20 to 28 and within-24h cases from 8 to 15;
known-receipt items from 29 to 40 and within-24h items from 8 to 18. Eligible clocks increased
11→18, on-time simulated ACKs 10→17, with one pre-existing open pending-not-due clock in both.
The cohort differences match the directly calculated persisted outcomes. Global totals include
historical rehearsal scenarios and should not be presented as a new clinical sample.

The cohort positive duplicate was found (1/1). This small functional test is not an additional
recall benchmark. The detailed frozen/fresh evidence, first-run failures, unsupported language
quarantine and confidence intervals remain in [multilingual evaluation](../terminology-v3/README.md).
The latest full suite also exercises all three database-backed datasets including difficult negatives.

## Participant study ready

The separate study project at **http://127.0.0.1:8083** has the same verified frontend as presentation
and all 30 synthetic reports. Read-only confirmation after frontend replacement shows one reconciled
batch, no cases, zero completed manual or assisted sessions, zero running sessions and
**insufficient_sample**. See [study readiness JSON](study-readiness.json) and the
[participant protocol](../../processor-timing-study.md). Regression suites check instrument behavior
and arithmetic against synthetic test fixtures, not human performance. The rehearsal browser test
abandoned its automated task with a reason, and completed no study tasks.

## Screenshots and workflow

- [Rejection followed by simulated ACK](rejection-retry-ack.png) — actual export 11 attempts.
- [Independent follow-up clocks](independent-followup-clocks.png) — actual case 32.
- [Operations measurements](operations-measurements.png) — accumulated rehearsal metrics, not cohort-only.
- [Study readiness](study-ready.png) — zero completed participant tasks.
- [End-to-end workflow diagram](../final-acceptance-workflow.md).
- [Complete screenshot set](../../screenshots) — actual signed-in walkthrough, quarantine, governance,
  duplicate and narrow workspace views.

## Reproduce

Use repository root, current pinned rehearsal image tags, and existing rehearsal credentials.
Run the backend and browser suites on separate rehearsal databases; avoid concurrent pytest runs.
The acceptance script manipulates the rehearsal fault simulator, so run it after browser tests.

```powershell
docker compose -p soh-rehearsal --env-file .local/rehearsal/compose.env -f docker-compose.yml -f docker-compose.demo.yml --profile test run -T --rm --no-deps tests pytest --tb=short --show-capture=no
$env:SOH_BASE_URL='http://127.0.0.1:8082'
$env:SOH_DEMO_CREDENTIALS=(Resolve-Path .local/rehearsal/demo-credentials.txt).Path
$env:SOH_CAPTURE='1'
Push-Location e2e
npx playwright test --timeout=90000
Pop-Location
python scripts/demo/acceptance_rehearsal.py
npm run build --prefix frontend
```

The near-due scenario uses a company receipt 15 days in the past relative to the current date.
Allow time to finish before Zurich end-of-day; the simulator must start in normal mode. Replays add
new synthetic records and replace the cohort results JSON; preserve historical evidence if another
run is needed. No client production data, approved provider, live SafetyOne access or regulatory
submission are included.

## Outstanding acceptance boundaries

The client pilot scope is functionally exercised. Formal GxP/Part 11 validation, approved-provider
residency/retention verification, real source contracts and E2B(R3)/SafetyOne interface validation,
independently clinician-labelled extraction/duplicate validation, real processor timing and production
service performance remain pending. A synthetic point estimate alone cannot establish production
target attainment. No actual clinical decisions or regulatory submissions were performed.
