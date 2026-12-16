# Engineering handoff — Safety Operations Hub

Living note for the next implementer. Prefer this over rediscovering intent from chat.
Details of behaviour and limits live in `README.md`, `docs/architecture.md`, `docs/user-guide.md`,
`docs/traceability.csv`, and `docs/validation-and-limitations.md`.

## Current state (phase: operational workflows)

| Item | Value |
|---|---|
| Repo | local + `origin` → `https://github.com/syedsofiyan2004/Safety_Operations_Hub.git` |
| Scope | R01–R15 PASS; R16 PARTIAL (no evidence-pack export, no accessibility audit) |
| Backend tests | **93 passed** (`docker compose --profile test run --rm tests`, ~90 s) |
| Frontend | `tsc --noEmit` clean; production build passed in the Docker image |
| Playwright | **3 passed** against the rebuilt live stack (core path, RBAC, operations workflow) |
| Load test | 12,600 / 12,600 rows reconciled through the background import path |
| Migration | `0003_operational_workflows` applied by the `migrate` service |
| Data | synthetic only; fixture extraction default (`local-rules-v2`) |

### Startup

```powershell
python scripts/init_env.py
docker compose up -d --build
# UI http://127.0.0.1:8080 — passwords in .local/demo-credentials.txt (gitignored)
```

## What this phase completed

1. **Background batch import** (`intake/service.py`). Upload validates and stores the file
   (`intake_batches.source_bytes`, protected by trigger), returns `queued` in ~0.1 s, and the worker
   (`run_import_jobs`) imports it in 250-row chunks, committing each chunk. Every row runs in its own
   SAVEPOINT, so a row that fails to store is quarantined (`row_processing_error`) instead of aborting
   the batch. A batch-level fault marks the batch `failed`, raises a critical supervisor alert, and
   `POST /batches/{id}/retry` (reason required, audited) resumes from `rows_processed`. The UI polls
   progress every 2 s while a batch is active. `import_batch` (enqueue + inline) remains for the CLI.
2. **Malformed intake records** (`intake/adapters.py`). Now quarantined with specific codes instead of
   crashing a batch: non-text language/narrative/timestamps, boolean/object source IDs, source IDs
   over 128 chars, NUL bytes (raw or decoded), unpaired surrogates, deep JSON nesting
   (`RecursionError`), CSV extra columns / short rows / oversized fields (remainder kept as one
   record), unparseable e-mail. Raw text that PostgreSQL cannot store is escaped visibly; the original
   bytes' hash is kept in `raw_sha256`. Extraction also isolates failures per item.
3. **Quarantine recovery** (`recover_quarantine`, `POST /quarantine/{id}/recover`). Signed
   (`quarantine_recovery`) recovery either creates a new intake item from a corrected record
   (re-validated by the same envelope rules, `synthetic=true` required, evidence reference required
   for a receipt time, source-ID clash → 409) or links the row to an existing item. The raw row is
   never changed; provenance is `intake_items.recovered_from_quarantine_id` /
   `intake_quarantine.recovered_item_id`.
4. **Work assignment** (`assignments.py`, `POST /api/work/assign`). Owners on intake items, cases and
   quarantine rows. Eligible users claim unowned work or release their own; supervisors assign anyone
   eligible; reassigning someone else's work needs a reason. Audited as `work_assigned`. A new case is
   owned by its creator. Assignment is advisory — it routes alerts but does not lock actions.
5. **Searchable, paginated queues**. `Page` dependency (`paging.py`) with totals in
   `X-Total-Count`, so list bodies stay arrays. Search/filter on intake items, quarantine, cases, the
   work queue (`work.filter_queue`: text, risk, kind, owner, action role) and alerts.
6. **Proactive alerts and escalation** (`alerts.py`). Alerts carry the owner (`alerts.assignee_id`) and
   follow reassignment. At-risk work with no owner escalates to supervisors 24 h before due. New
   batch alerts: failed (critical), stalled >30 min, completed-but-unreconciled. A failed import stays
   alerted while an automatic retry is pending. `GET /api/alerts/summary` drives a header chip that
   refreshes every 30 s; the Operations page has *For me / Escalated / All active / Resolved* views.
7. **Independent reporting clocks** (`cases.compute_clock_set`). Each valid assessment is attributed
   to the segment it was made on (initial, or the latest linked follow-up). The initial clock uses the
   latest initial-segment assessment; a follow-up clock uses the latest assessment in its own segment,
   else the decision snapshot. Fixes two defects: a non-serious reassessment after a follow-up hid a
   due initial report, and a serious follow-up created a false initial overdue. Linking a follow-up no
   longer flips a verified/no-rule initial clock to provisional. `basis.assessment_source` and
   `assessment_revision` explain each clock in the UI.
8. **Export signature integrity** (`gateway/service.py`). `release_signature_valid` now requires meaning
   `export_release`, record type/id = this export, matching revision, a decision payload equal to
   `_release_decision(exp)` and the bound hash (payload-less signatures rejected). Before release and
   every transmission, `_content_problems` parses the stored XML and checks message ID, case ref,
   revision, revision hash and assessment signature ID against the live case, and compares
   `covered_clocks` with the live active clock set.
9. **Reliable simulator handoff**. `run_transmissions` (worker) commits `sending` before the HTTP call
   and records the outcome in a new transaction — no locks held during I/O. Interrupted sends are
   resent after 60 s with the same idempotency key; the simulator replays the original outcome, so a
   message is imported once. The gateway sends `x-payload-sha256`; the simulator rejects mismatches
   (`SIM-INT-001`) and echoes the hash; an ACK without the matching echo is treated as an error.
   Network/5xx errors auto-retry at 1, 5, 15 min (then stop; manual retry still possible); rejections
   never auto-retry; a manual submit brings a scheduled retry forward. `sending` attempts are no longer
   cancelled on supersede; an ACK that arrives after the case changed is recorded
   (`import_accepted_after_supersede`) but completes no clock.

## Validation actually run (16 Dec 2026)

| Check | Result |
|---|---|
| Backend suite | 93 passed (74 pre-existing, 19 new in `tests/test_operations.py`, 1 integrity test replaced by 2) |
| Playwright | 3 passed; screenshots refreshed in `docs/screenshots/` (06 quarantine recovery, 07 assignment) |
| Load test | 3 × ~4,200 rows: upload ack 0.11–0.15 s; background ingest 173 s (≈73 rows/s, was 107 synchronous); extraction 163 s (≈76 items/s); 12,411 accepted / 128 repeats / 61 quarantined; reconciled |
| Migration | `docker compose up -d --build` applied 0003 on the existing demo database; data preserved |

Synthetic scenarios covered by the new tests: chunked import with progress; batch fault, supervisor
alert and resume without duplicate rows; ten malformed JSONL variants and four malformed CSV variants
in one batch; corrected-record and existing-item recovery including wrong password, missing evidence,
still-invalid correction and source-ID clash; assignment rules for each role; pagination totals and
wildcard escaping; owner-routed alerts and unowned escalation; both clock-independence directions;
release-signature substitution and decision tampering; XML and clock-coverage tampering; payload hash
mismatch; idempotent replay; crash between send and record; outage auto-retry with backoff; unconfirmed
ACK with retry cap; manual retry-now.

Behaviour change to note: `test_independent_followup_clock_not_completed_by_initial_only_export` relied
on tampering `covered_clocks`, which is now refused. It was replaced by
`test_export_with_tampered_clock_coverage_cannot_be_released` and
`test_followup_after_accepted_handoff_keeps_its_own_open_clock` (real follow-up after ACK).

## Key files this phase

- Backend: `intake/{service,adapters}.py`, `assignments.py` (new), `paging.py` (new), `alerts.py`,
  `work.py`, `cases.py`, `gateway/service.py`, `extraction/service.py`, `worker.py`, `security.py`,
  `signatures.py`, `serial.py`, `config.py`, `models.py`, `routers/{intake,ops,cases}.py`
- Simulator: `backend/simulator/main.py` (adds `payload_sha256` column to its SQLite log on start)
- Migration: `backend/alembic/versions/0003_operational_workflows.py` (with downgrade)
- Tests: `backend/tests/test_operations.py` (new), `conftest.py` (`upload` drives the import worker),
  `test_workflow_integrity.py`
- Frontend: `Assign.tsx` (new), `api.ts` (`getPage`, `withParams`), `hooks.ts` (`usePaged`,
  `usePolling`), `components.tsx` (`Pager`, `Progress`), pages `Intake`, `Operations`, `Cases`,
  `CaseDetail`, `Gateway`, `App.tsx`, `styles.css`
- E2E: `e2e/tests/helpers.ts` (shared login/upload/search), `operations.spec.ts` (new)
- Load: `scripts/load/load_test.py` uses `enqueue_batch` + `run_import_jobs`

## Outstanding gaps

- **Initial-assessment correction after a follow-up**: a reassessment made once a follow-up is linked is
  attributed to that follow-up. Correcting the initial seriousness at that point needs a defined,
  supervisor-led procedure (not modelled).
- Assignment does not restrict who may act; there is no workload balancing or SLA per user.
- One batch is imported at a time; ingest throughput fell to ≈73 rows/s for per-row isolation.
- Alerts are in-app only; no e-mail/pager.
- R16: no evidence-pack export; WCAG not audited; English-only UI.
- Unchanged from earlier phases: no external LLM comparison (no valid key); held-out set shares its
  author with the rules; no paired human timing (no effort-reduction claim); demonstrator XML contract,
  not E2B(R3); simulator ACK is not a regulatory acknowledgement.

## Next priorities

1. Agree with PV/QA how an initial assessment is corrected after follow-ups exist, then implement it as an
   explicit, signed "applies to initial report" assessment scope.
2. Evidence-pack export (case + sources + signatures + audit extract + clock basis) and a WCAG pass — the
   remaining R16 items.
3. External-provider comparison once a verified provider key/base URL is available; then a new,
   independently authored held-out set before any further extraction claims.
4. Paired manual-versus-assisted timing with processors to substantiate (or not) effort reduction.
5. If volumes grow: parallel batch workers (the `SKIP LOCKED` claim already allows it) and bulk insert
   for clean rows with savepoints only on failure.

## Decisions and rationale

- **Totals in headers, bodies stay arrays**: no client or test had to change shape for pagination.
- **Per-row savepoints over pre-validation only**: database-level failures (encoding, length, triggers)
  cannot all be predicted; isolation guarantees "no silent loss" at a measured throughput cost.
- **Stored source bytes**: lets the worker resume and re-verify by hash after a crash; protected by a
  trigger once written.
- **Segment attribution instead of per-assessment scope field**: no schema or UI change for reviewers;
  the limitation above is documented rather than hidden.
- **Two-phase send with idempotent replay**: avoids holding row locks across network calls and makes
  crash recovery safe without a message broker.
- **Do not cancel in-flight sends on supersede**: losing a real simulator outcome is worse than
  recording an ACK for a superseded export, which completes nothing.
- Earlier decisions still apply: cancel-not-delete for stale attempts; `covered_clocks` on exports;
  decision hash wraps base hash; evidence triggers protect only immutable columns.
