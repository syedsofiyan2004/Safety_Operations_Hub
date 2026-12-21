# Capstone demonstration

The clean presentation instance is **http://127.0.0.1:8081**. The verified candidate and rollback
procedure are documented in [presentation release preparation](presentation-release.md). The separate
[processor timing study](processor-timing-study.md) is ready at port 8083. The existing application remains on
port 8080. Rehearsal runs on port 8082 with separate volumes and accounts. Use the correct credentials
file for each instance. Passwords are generated locally and remain in ignored files.

## Start or resume

Run from the repository root with Docker Desktop running. The pinned local images must already exist. The verified backend is `user-administration-v2` and the
frontend is `user-administration-v2`. The commands below reuse those images and never pull or build.
The installed Compose 2.40.3 was used to verify the override syntax.

```powershell
python scripts/demo/prepare_capstone.py --init
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:user-administration-v2'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:user-administration-v2'
docker compose -p soh-capstone --env-file .local/capstone/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml up -d --no-build --pull never
# First preparation only, on the empty instance:
python scripts/demo/prepare_capstone.py
# Before presenting or after restarting, verify the clean baseline:
python scripts/demo/prepare_capstone.py --check
```

Preparation refuses to add another batch to a populated instance. Resume the existing state instead
of reseeding. Database volumes are `soh-capstone_pgdata` and `soh-capstone_simdata`. Credentials and
the fixed baseline map are in `.local/capstone/`. Worker mode is forced to fixture, provider keys are
empty and the worker only joins the internal core network. Ollama and AWS are unnecessary for this demo.

Use `proc.anna@pharmacovigilance.com`, `med.rhea@pharmacovigilance.com` and `sup.lena@pharmacovigilance.com` with passwords from
`.local/capstone/demo-credentials.txt`. `sup.marco@pharmacovigilance.com` is available for independent configuration approval.
Administrator: `admin.lukas@pharmacovigilance.com` (Dr. Lukas Brenner). Existing passwords were retained for the renamed accounts. Keep this file private. To show two roles side by side, use separate browser profiles or private windows.

## Clean starting state

One batch contains nine synthetic source rows, eight accepted and one quarantined. There are exactly
five cases and no exports or simulated submissions at baseline. Five channel labels are represented
in the envelope batch. Narrative times are relative to preparation. Baseline narratives are English.
The separate live upload adds German, French and Italian records. Files use synthetic pseudonyms only.

| Record / case | What to show |
|---|---|
| Case 1, DELAYED + DUPLICATE | 16-day-old company receipt, recent Safety handover, two retained sources and an overdue provisional clock |
| Case 2, INCOMPLETE + COMPLETION | Initial unknown product, later source completes the criteria and determines day zero |
| Case 3, INITIAL + SERIOUS-FOLLOWUP | Non-serious initial assessment and a seriousness-changing follow-up with an independent clock |
| Case 4, NEAR-DUE | Verified serious unexpected case due at the end of the preparation day's Zurich calendar date |
| Case 5, UNKNOWN | Unknown company receipt blocks an invented reporting deadline |
| Quarantine row | Numeric language field preserved for signed recovery |

Baseline decisions are automated synthetic preparation actions, labeled in their audit rationale.
They remain inspectable as evidence of the workflow. The live path below demonstrates new actions.

## Rehearsed presentation sequence (about 12–15 minutes)

1. **Processor, 2 minutes.** Open Operations. Show unknown dates, overdue work, ownership, original company
   receipt and the delayed handover. Open cases 1–3 to explain duplicate source retention and the
   independent reporting clocks. Open Duplicates and record the generated same-patient pair decision.
2. **Live intake and triage, 4 minutes.** Import `.local/capstone/live-intake.jsonl` using `envelope_jsonl`.
   Wait for reconciliation and extraction. It contains one German rash report, one French report for
   the same synthetic patient/product/event and one Italian non-safety enquiry. Search for
   `CAPSTONE-LIVE-INITIAL`, verify each suggestion against its source, confirm the four criteria and case fields, then create the case with a reason.
   Record the case reference. Link `CAPSTONE-LIVE-DUPLICATE` as a duplicate source to that case, checking
   the case revision. Confirm the candidate separately if it is still open. Verify/sign the current
   case revision after linking. Exclude the service enquiry only after reviewing it and signing a reason.
3. **Medical reviewer, 2 minutes.** Sign in as `med.rhea@pharmacovigilance.com`. Open the new verified case. Record the synthetic
   medical assessment with a clear synthetic rationale, expectedness and causality, and sign it.
   The live rash records contain no hospitalization evidence. Use a non-serious assessment for that
   path and show its clock outcome. Use prepared case 4 to demonstrate a serious unexpected reporting
   obligation and the corresponding gateway path.
4. **Processor and supervisor, 3 minutes.** Generate XML from the assessed case. Sign in as `sup.lena@pharmacovigilance.com`,
   open Gateway, review the case revision and XML validation, sign release and submit to the simulator.
   Refresh until ACK. Return to the case and show the clock's simulated completion basis. The simulator
   must be in normal mode. Rejections or errors remain outstanding and can be retried from the gateway.
5. **Evidence and governance, 2 minutes.** Download the case evidence pack and inspection pack. Verify
   the audit chain. Show attributable signatures and configuration history. Explain fixture extraction
   and that model configuration changes require testing and independent approval. Avoid activating
   cloud extraction during the demonstration.

The file is uploaded only once. Re-imports are accounted for as exact source repeats. For a second
rehearsal use the separate rehearsal project, not the presentation instance. `--check` intentionally
fails after the live import, because the presentation instance then contains the live session's evidence.

## Recovery

A process restart retains records and audit evidence:

```powershell
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:user-administration-v2'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:user-administration-v2'
docker compose -p soh-capstone --env-file .local/capstone/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml down
docker compose -p soh-capstone --env-file .local/capstone/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml up -d --no-build --pull never
python scripts/demo/prepare_capstone.py --check
```

Use `down` without `-v`. Keep the local env and credentials files with the named volumes. Do not use
normal project reset commands on the demo. For a stopped service, the same `up` command restores it.
If login expires, sign in with the same account and reopen the case reference. If import or extraction
is still running, wait for its reconciliation/status before acting. Keep original receipt evidence when
recovering malformed rows. Inspect failures in the UI before retrying; do not create replacement cases
just because a request response was interrupted.

The current near-due dates age naturally. On a later day the prepared near-due case will become overdue.
Prepare a new separate project/environment for a new baseline if needed, retaining the old volumes and
credentials. Never delete evidence to make a KPI or a deadline look better.

## Isolated rehearsal

Use the same override with `-p soh-rehearsal`, `.local/rehearsal/compose.env` and port 8082:

```powershell
python scripts/demo/prepare_capstone.py --init --instance rehearsal
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:user-administration-v2'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:user-administration-v2'
docker compose -p soh-rehearsal --env-file .local/rehearsal/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml up -d --no-build --pull never
# Initial empty rehearsal only; current rehearsal already has data.
# python scripts/demo/prepare_capstone.py --instance rehearsal
python scripts/demo/verify_demo.py --base-url http://127.0.0.1:8082 --credentials .local/rehearsal/demo-credentials.txt
$env:SOH_BASE_URL = 'http://127.0.0.1:8082'
$env:SOH_DEMO_CREDENTIALS = (Resolve-Path .local/rehearsal/demo-credentials.txt).Path
cd e2e
npx playwright test --timeout=60000
```

The API verification and browser tests add records in rehearsal only. Run preparation only before its
first batch exists. The clean presentation baseline is checked separately. Clear these two process
environment variables before running tests against the original application again.

The latest rehearsal uses the pinned candidate image through `docker-compose.release.yml` as described
in the release preparation note. Rehearsal is running with its volumes retained. Use that override
and tags when resuming rehearsal.
