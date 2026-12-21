# Validation status and known limitations

## Status

This is a working prototype built for a synthetic-data pilot. It is **not** a validated
computerised system. No IQ/OQ/PQ, supplier assessment, formal risk assessment, Part 11 / Annex 11
compliance assessment or E2B(R3) conformance testing has been performed, and none is claimed.
Requirement-level evidence is in [traceability.csv](traceability.csv). Latest [final acceptance evidence](evaluation/final-acceptance/README.md) records fresh native-channel workflows, measured targets, actual screenshots and unresolved validation boundaries.

## Test evidence (this repository)

| Suite | Count | Result | Command |
|---|---|---|---|
| Backend (pytest, real PostgreSQL, controlled clock) | 128 | 128 passed | `docker compose --profile test run --rm tests` |
| Frontend type-check and production build | — | passed | `cd frontend; npm ci; npm run build` |
| Browser end-to-end (Playwright, Edge, running stack) | 10 | 10 passed | `cd e2e; npm ci; npx playwright test` |
| Held-out evaluation (360 synthetic records) | — | see [evaluation.md](evaluation.md) | `scripts/heldout/evaluate_heldout.py` |
| Load test (12,600 rows) | — | reconciled; see [evaluation.md](evaluation.md) | `scripts/load/load_test.py` |

The browser test covers: batch import and reconciliation, unknown-receipt warning, triage from
suggestions, case creation, wrong-password signature refusal, processor verification signature,
medical assessment by the medical reviewer, export generation, supervisor release signature,
submission and simulated ACK, clock completion labelled as simulated, and audit-chain verification;
plus server-side RBAC denials. A second browser test covers background import with a malformed row,
signed quarantine recovery with a corrected record, search, claiming work from the queue, and
supervisor reassignment with a reason.

## Known limitations

**Regulatory rules**
- The 15-calendar-day rule for serious unexpected cases, Europe/Zurich calendar days and end-of-day due
  time are client-stated pilot assumptions. Other reporting obligations (non-serious, periodic,
  country-specific, literature, partner agreements) are not modelled.
- Day zero uses the four minimum criteria with human-verified evidence; the definition of "valid case"
  and of company receipt (affiliates, partners, vendors) must be confirmed by PV/QA.

**Extraction**
- Fixture mode uses a deterministic multilingual lexicon (`lexicon-v2`). Known gaps from the first
  held-out pass (French *nausées*, *démangeaisons*; Spanish *picor*) were added post-hoc; see
  `docs/evaluation.md`. Unmatched clinical experience wording now yields `uncertain` (human review)
  rather than `absent` / `no_signal_review`. Explicit no-event cues still yield `absent`. A human
  still disposes of every item; nothing is auto-excluded.
- The external LLM adapter has not been exercised against a live provider in this environment; the
  configured key was rejected. No external-versus-local comparison exists.
- The pseudonymisation gate is pattern-based. It blocks common identifier formats but cannot guarantee
  detection of all personal data in free text; that is why only synthetic data is permitted.

**Duplicates**
- Rules rely on the synthetic token formats. Real reports without stable patient identifiers would need
  different features (initials, age, sex, dates, reporter details) and a new evaluation.

**Signatures and identity**
- Password re-entry only; no second factor, no corporate identity provider, 12-character minimum for administrator-created or reset passwords, no session concurrency limits.
- Clinical, disposition, quarantine and export-release signatures bind a canonical decision payload
  into the content hash (`signatures.decision_payload`).
- Database triggers reject mutation of intake narrative/raw_record/checksum/source_id and quarantine
  raw evidence. Operational columns (status, screening) remain updatable.
- Demo credentials are stored in a local plain-text file for the pilot.

**Gateway**
- `SOH-ICSR-DEMO-1.0` is a demonstrator schema; the simulator's business rules are illustrative. The
  real SafetyOne interface, acknowledgement semantics and E2B(R3) mapping are unknown.
- Exports are blocked when follow-up decisions, unknown receipts or essential fields remain open;
  superseded exports cannot be released, queued or transmitted. Historical simulator ACKs are kept.
  Clock completion is limited to the clocks listed on that export (`covered_clocks`).
- Before release and before every transmission the export XML is cross-checked against the live case
  (message ID, case reference, revision, revision hash, assessment signature) and the covered clocks
  against the live clock set; the release signature must carry the `export_release` meaning for that
  export and the exact decision payload.
- Transmission is two-phase with an idempotency key and a payload hash the simulator must echo. Network
  errors retry automatically (1, 5, 15 minutes, then stop); business rejections never retry
  automatically. An ACK that arrives after the case changed is recorded but completes no clock.

**Clocks**
- Each clock uses the medical assessment made on its own information segment: the initial clock uses the
  latest assessment made before any follow-up was linked; a follow-up clock uses the assessment made after
  that follow-up. A reassessment intended to correct the *initial* seriousness after a follow-up has been
  linked is therefore attributed to the follow-up; correcting an initial assessment at that point needs a
  supervisor-led procedure that is not modelled.

**Operations and scale**
- Batch import runs in the worker (≈73 rows/s, 250-row commits). A failed batch stops, alerts a
  supervisor and resumes from the last committed row on a recorded retry. Only one batch is imported at a
  time.
- Single worker process; no horizontal scaling, backups, monitoring, log retention or disaster recovery.
- Alerts are in-app only (no e-mail, pager or on-call integration); the header shows each user's open
  alert count and is refreshed every 30 s.
- Work assignment is advisory ownership: it routes alerts and escalates unowned at-risk work, but does
  not block other eligible users from acting on an item.
- Processor effort reduction is not measured (requires paired human task timing).
- Accessibility (WCAG) has not been audited; the UI is desktop-first and English-only.

**Data**
- All data is agent-authored synthetic data. The held-out set shares its author with the rules, so the
  evaluation is not independent, and template-based text is much easier than real narratives.

## Suggested validation plan (outline)

1. Confirm the regulatory rule set, day-zero definition and receipt sources with PV and QA; record them as
   approved `clock_rules` configuration.
2. Risk assessment (GAMP 5 category, data-integrity risks) and user requirements traced to tests.
3. Independent, client-labelled test set (de-identified or synthetic but written by PV staff), frozen
   before any tuning; measure screening sensitivity on safety-relevant items as the primary metric.
4. Verify the external LLM provider against the client's EU-hosting, retention and training
   restrictions before enabling `approved` mode; then run a paired comparison with the local rules.
5. Paired manual-versus-assisted task timing with processors to substantiate any effort claim.
6. Integrate corporate identity (SSO with MFA) and confirm signature manifestation with QA.
7. Map the export to the real SafetyOne interface and run E2B(R3) conformance testing if applicable.
8. OQ/PQ on the target infrastructure with backup, restore, monitoring and access reviews.
