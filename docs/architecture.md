# Architecture

## Components (Docker Compose)

| Service | Image / runtime | Networks | Purpose |
|---|---|---|---|
| `db` | postgres:17-alpine | core | System of record. Owner role `soh_owner` (migrations only); runtime role `soh_app` (least privilege). |
| `migrate` | backend image | core | One-shot: Alembic migration, demo users, baseline configuration. Writes demo credentials to `.local/`. |
| `backend` | backend image, uvicorn | core | REST API under `/api`. Session cookie + CSRF, server-side RBAC. |
| `worker` | backend image | core, egress | Durable DB-backed loop: extraction jobs, queued simulator imports, alert evaluation. Only service with the LLM key and outbound network. |
| `simulator` | backend image, uvicorn | core | Local SafetyOne import simulator (SQLite volume). |
| `frontend` | nginx-unprivileged | core, edge | Static React build; proxies `/api` to backend; published on `127.0.0.1:8080` only. |

`core` is an internal network (no internet). `egress` is attached to the worker only.

## Data flow

```
source files ──► adapter (5 formats) ──► import_batch ──► intake_items │ intake_source_repeats │ intake_quarantine
                                              │ reconciliation: received = accepted + exact repeats + quarantined
                                              ▼
                                   worker: extraction (rules | local Ollama | cloud development) ──► extraction_runs (exact config revision)
                                              │ evidence anchoring, schema rejects clinical fields
                                              ▼
                                   screening category (suggestion) + duplicate candidates (local, explainable)
                                              ▼
              processor triage: create case / link / request info / exclude (reason + signature)
                                              ▼
           case_revisions (content-hashed) ─► reporting_clocks (deterministic, versioned rules; history kept)
                                              ▼
       processor verification (signature) ─► medical assessment (reviewer only, signature) ─► export (XSD)
                                              ▼
              supervisor release (signature) ─► worker submit ─► simulator ACK / rejection ─► retry
```

Every state change writes an `audit_events` row in the same transaction.

## Key design decisions

**Day zero.** For each minimum criterion (patient, reporter, suspect product, adverse event) the
system takes the earliest company receipt among sources where a human verified that criterion as
present. Day zero is the latest of those four per-criterion receipts. Safety handover time and import
time are stored but never used. Date-only receipt is used conservatively as the start of that calendar
day. Unknown, offset-ambiguous, unparseable or future receipt on any contributing source gives
`unknown_start` and an urgent alert, never an invented date. Corrections are recorded with evidence and
reason, create a new case revision, and supersede (not overwrite) earlier clock calculations.

**Pilot rule.** The 15-calendar-day clock applies only after a medical reviewer assesses the case as
serious and unexpected. Before that it is shown as `provisional` (conservative exposure). Calendar
dates are taken in Europe/Zurich and the due time is the end of the due day. The rule set is versioned
configuration (`clock_rules`) under change control.

**Follow-up clock.** A source linked as follow-up gets its own receipt-based clock once a medical
reviewer signs that it changes seriousness. The initial clock is preserved.

**Signatures.** Re-authentication with the user's password, a stated meaning, and binding to record
type, id, revision and content hash. Clinical, disposition, quarantine and export-release signatures
also bind a canonical `decision_payload` into the hash. Any later revision makes earlier signatures
non-applicable and requires new ones; the UI and API show `applies_to_current_revision`.

**Export readiness.** `export_blockers` refuses generate/release/submit/transmit while follow-up
decisions, unknown receipts, awaiting criteria or essential fields remain. Non-accepted exports are
superseded on case revision; the worker revalidates and cancels stale queued attempts. ACK history is
append-only. An accepted import completes only the clocks listed in `export.covered_clocks`.

**Audit.** Append-only table, hash-chained (`prev_hash` → `hash`), serialised with a transaction-scoped
advisory lock, written in the business transaction. Runtime role has INSERT/SELECT only; a trigger
rejects UPDATE, DELETE and TRUNCATE for every role (including the owner). `GET /api/audit/verify`
recomputes the chain.

**Concurrency.** Optimistic versions (`expected_version` / `expected_revision`) checked under
`SELECT … FOR UPDATE`; the worker claims jobs with `FOR UPDATE SKIP LOCKED`.

**Duplicate candidates.** `dup-rules-v1`: weighted signals (same patient token, reporter, product, event
concept, event date; conflicts subtract). Blocking on indexed columns (same patient, or same product
and reporter) is provably lossless at the 0.5 threshold (unit-tested). Humans confirm, reject or defer;
nothing is merged, deleted or closed, and links never reset clocks.

**Gateway.** `SOH-ICSR-DEMO-1.0` is a demonstrator XML contract with its own XSD, generated only from
a verified and assessed current revision, parsed safely (defusedxml/lxml without network or entities).
Release is a supervisor signature bound to the export hash. The simulator applies XSD and business
rules, is idempotent per message, and supports fault injection (`reject_next`, `error_next`). An
accepted simulated import marks clocks complete with basis `simulated_import_ack`.

**Change control.** Extraction settings (prompt/model/schema/rules versions), clock rules and alert
policy are versioned `config_revisions`: propose → automated regression suite → independent signed
approval (proposer ≠ approver) → activation. Rollback is a new proposal through the same path.
Extraction runs and clocks record the exact configuration revision used.

## Main tables

`users`, `sessions`, `intake_batches`, `intake_items`, `intake_source_repeats`, `intake_quarantine`,
`receipt_corrections`, `extraction_runs`, `cases`, `case_revisions`, `case_sources`,
`medical_assessments`, `followup_decisions`, `reporting_clocks`, `alerts`, `duplicate_candidates`,
`exports`, `import_attempts`, `signatures`, `audit_events`, `config_revisions`.

Append-only (runtime INSERT/SELECT, triggers block mutation): `audit_events`, `signatures`,
`case_revisions`, `medical_assessments`, `followup_decisions`, `receipt_corrections`, `case_sources`,
`intake_source_repeats`, `extraction_runs`.

Immutable source evidence (UPDATE of narrative/raw_record/checksum/source_id blocked by trigger):
`intake_items`. Quarantine raw/error columns similarly protected; status/resolution remain updatable.
