# Engineering handoff — Safety Operations Hub

## Administrator account management and client naming (21 Dec 2026)

- Added admin-only Users tab and server-side account directory and management endpoints. Create,
  rename, edit display name/role, deactivate/reactivate, reset password and unlock are supported.
  Creation, edit and reset require reason and administrator re-authentication; passwords are stored
  as Argon2 hashes, never returned or recorded in audit. Username, role, access and password changes
  revoke affected sessions. Own admin demotion/deactivation is blocked; incompatible open work
  must be reassigned by a supervisor before access changes. Historical account identities are retained.
- Migrations 0005 and 0006 grant only INSERT and narrow UPDATE privileges on users, keeping existing
  append-only and no-delete controls. No public table/column change or data reset. All non-admin
  roles receive 403 for the directory and management API; supervisor's eligible work-assignee list
  remains available for operational routing.
- Rehearsal initial implementation: 134/134 full backend tests and 15/15 browser tests passed.
  After email-style username support, **25 targeted security/account tests passed** and all
  **15 Playwright workflows passed** in 1.9 min on renamed rehearsal identities. Both Docker
  builds passed. Admin directory/create/edit/deactivate and negative RBAC were exercised in browser;
  credential reset, session revocation, audit, rename and self-access protection were verified in
  backend tests.
- Deployed backend and frontend tags `user-administration-v2` to 8082 and then 8081, retaining
  database volumes and previous release images. Ran the audited rename helper in both instances.
  Presentation has seven accounts with existing IDs and passwords; usernames use
  `@pharmacovigilance.com`. Admin is **Dr. Lukas Brenner**, `admin.lukas@pharmacovigilance.com`.
  Existing processor, reviewer, supervisor and auditor display names remain. Rehearsal also retains
  its inactive synthetic test accounts. The local private credential files were updated and
  previous copies retained. Original 8080 and timing study 8083 were outside this deployment.
- Presentation pre/post baseline: one batch, five cases, eight accepted, one quarantined, zero
  exports, valid audit chain, reachable simulator, fixture mode. Read-only browser check verified
  administrator display name, seven email-style accounts, processor's hidden Users tab and
  HTTP 403. Private pre-cutover DB dump: `.local/capstone/user-admin-precutover-20261221-103155.dump`.
  Current startup pins `user-administration-v2` images. Previous backend/frontend tags
  `capstone-1a558c0` and `enterprise-readiness` remain available for rollback.
- New bootstrap accounts use the same email-style format. Old usernames are retained in historical
  signed records and audit entries. Existing passwords were not changed. Use the current local
  credential file for each environment; never commit passwords or backups.

## Final synthetic acceptance against approved discovery (20 Dec 2026)

- Complete **128 backend tests passed** in 329.18 s (one existing third-party warning), and
  **10 Playwright workflows passed** in 2.2 min. Updated ten actual browser screenshots.
  Production build passed. No reproducible product defect required a fix during this acceptance.
- Ran fresh API/worker/database acceptance cohort `ACC-20261220T182409-572ad3` only on 8082.
  Five native channel adapters covered EN/DE/FR/IT/ES and a complex envelope batch. Six batches,
  **13/13 reconciled**, 12 accepted, 1 quarantined with signed disposition. Twelve records linked
  across nine cases, 48/48 expected criterion statuses, no safety record in no-signal review.
- **7/8** measurable cases triaged within 24 h of day zero (7/7 recent-receipt cases, one deliberate
  15-day-old late receipt; one unknown excluded). Item-level **10/11** within 24 h. Product metrics
  before/after match cohort increases. **7/7** eligible verified clocks on-time simulated ACK;
  rejected export 11 stayed outstanding and retry was accepted. Case 29 pre-deadline 24 h alert,
  escalation within 12 h and signed workflow evidence; case 32 independent changed-symptom follow-up
  clock; cross-language duplicate confirmed with day zero intact. No auto-exclusion.
- All five roles exercised real read (200) and prohibited action (403); audit chain and case/inspection
  ZIP manifest hashes verified. Full backend suite covers controlled clocks, all frozen duplicate
  datasets, failure/retry, configuration governance and privacy. Frozen v2 remains 60/62 (96.8%)
  offline, 60/60 precision, accepted database 60/60 eligible; final fresh reruns are post-hoc.
- [Final acceptance report](evaluation/final-acceptance/README.md) provides denominators, actual
  cohort JSON, screenshots and [end-to-end workflow diagram](evaluation/final-acceptance-workflow.md).
  The 24-hour target is not met across the intentional stress cohort; on-time simulated target met.
  Clinical validation, approved provider terms, real SafetyOne/E2B(R3) and production performance
  remain outside these results.
- Actual participant timing study 8083 has 30 accepted and extracted tasks, no cases, zero completed
  manual or assisted tasks, zero running and `insufficient_sample`. Updated only its frontend to
  the same verified `enterprise-readiness` image. [Study readiness](evaluation/final-acceptance/study-readiness.json)
  and participant protocol updated. Human 40% effort target remains unmeasured.
- Original application and presentation databases were not targeted by acceptance requests or
  tests. Only rehearsal records and disposable rehearsal test DB were used; 8083 study was read-only
  checked apart from frontend image replacement. Original/presentation container image IDs and
  start timestamps remained unchanged. Rehearsal remains available with retained acceptance evidence.

## Enterprise usability release and presentation deployment (20 Dec 2026)

- Addressed the high-impact findings in `ENTERPRISE_USABILITY_REVIEW_2026-12-20.txt`.
  Assisted values remain editable drafts. Create and link require an explicit review acknowledgement
  for each of the four criteria, with a non-empty exact quote for present criteria. Editing status
  or evidence invalidates its confirmation; create also requires case-field confirmation. New item
  versions or extraction runs reset the draft acknowledgement. Manual timing still hides suggestions.
  This is a frontend interaction gate; existing server-side evidence checks, revision checks,
  attribution, signatures and clinical controls remain authoritative.
- Case review links scope gateway by case ID or exact export ID, returning to the case, with
  global simulator history and fault-injection controls reserved for the all-cases view. Completed
  clocks display the historical due time and completion evidence without live countdowns; timestamps
  use date-aware Zurich GMT offsets.
- Personal alert badge navigates directly to the personal alert panel after the overview and queue
  load. Duplicate review now searches case/intake/source/candidate references, sorts by score or age
  and paginates eight candidates at a time. This bounds rendered records using the existing list
  endpoint; server retrieval remains unchanged. Six downloadable synthetic adapter examples,
  metadata guidance and extension warnings assist import; malformed records remain quarantineable.
  Evidence sticks alongside desktop review and is available inline on narrower layouts. Extraction
  cards distinguish run provenance from the current local engine.
- **10 Playwright workflows passed (1.1 min)** on rehearsal 8082; tests include review acknowledgement
  invalidation for edited evidence, case-specific ACK and return links, completed-clock display,
  personal alerts, duplicate pagination and all six downloads. All six generated sample files parsed
  as one valid envelope using the actual six adapters without import. **60 targeted backend
  regressions passed in 70.99 s** (one existing Starlette/httpx warning), including clocks, signatures,
  import/quarantine, simulated retries and timing. Production Docker TypeScript/Vite build passed.
- Deployed frontend only to presentation 8081 via release override with `--no-deps --no-build
  --pull never`, using the verified `safety-ops-hub-frontend:enterprise-readiness` image
  (`e1c7285b3a20`). Baseline before and after: one batch, five cases, eight accepted, one quarantined,
  zero exports, valid audit chain, simulator reachable, fixture mode. Read-only browser smoke
  verified sign-in, Operations, scoped empty gateway and return to case. Backend, worker, simulator
  and DB image IDs and startup timestamps matched pre-cutover. 8080/8083 were not targeted.
  Retained previous frontend `capstone-rollback-0f67796` (`9bdd1a8230a4`) and existing private
  presentation backup. Updated release and startup instructions to pin current image on resume.
- No human effort result was fabricated. Independent UX/clinical validation remains pending.
  A dedicated severity-only filter across all pages would need a server filter or broader retrieval;
  personal alert navigation was prioritized. Login orientation and expanded audit discoverability
  remain lower-priority follow-ups.

## Focused UI readiness improvements (20 Dec 2026)

- Addressed the read-only review in `UI_READINESS_REVIEW_2026-12-20.txt`. Operations now shows
  dashes and an explicit loading state until the overview is available. The as-of timestamp and
  refresh status identify the snapshot; a failed refresh hides stale counts and reconciliation
  claims. Queue, alerts and metrics have independent error/retry states and distinguish loaded
  empty results from unavailable data. Alert summary errors no longer imply an all-clear.
- Balanced the eight counters into four columns at normal desktop widths and two at narrow widths.
  Queue pages now contain ten rows and use normal document scrolling. Alerts appear before
  reconciliation/measurements, with a jump link. Secondary text is larger. The compact environment
  strip identifies the local instance with synthetic-only and simulator/unvalidated status visible;
  expandable details retain the E2B(R3) and GxP limitations.
- Case review shows the next action, responsible role and current export blockers alongside the
  review path. Medical seriousness, expectedness, causality and follow-up significance require
  explicit choices; duplicate decisions also start blank. Core server permissions, signatures,
  clinical and date rules, source linkage and handoff controls are unchanged.
- Intake shows expected adapter format, why import is unavailable, empty-file feedback and queued
  status. Case list/workbench, gateway and audit/signatures use retryable resource feedback.
  Duplicate cards label their original rule version separately from the current matcher and describe
  the score as weighted evidence. Rehearsal API confirmed current `dup-rules-v3`, threshold 0.5,
  67 open v3 candidates and 25 open v2 candidates; persisted historical provenance is expected.
- Production TypeScript/Vite and Docker build passed. Final **8 Playwright tests passed in 58.8 s**
  on 8082, including delayed overview and injected 503s for overview/metrics/alerts, successful
  retry, failure after a loaded snapshot, disabled upload guidance, explicit medical decisions,
  actual historical duplicate labels, 1024 px counter layout and 390 px navigation/overflow.
  Core intake-to-ACK, assignments, quarantine, RBAC, audit and governed configuration also passed.
  **54 targeted backend regressions passed in 42.45 s** (one existing Starlette/httpx warning);
  these ran on rehearsal's disposable test DB. Audit-chain verification passed after browser tests.
- Rehearsal frontend only was updated to `safety-ops-hub-frontend:ui-readiness`
  (image SHA prefix `aecbbc7e86fe`); backend remains `capstone-1a558c0`. The original application
  (8080), presentation (8081) and study (8083) remain on their previous images. No volumes or existing
  records were deleted. Automated browser workflows added synthetic rehearsal evidence. Use the
  release override and this frontend tag to resume rehearsal, or the existing rollback frontend tag
  to restore the earlier visual version. Presentation UI rollout remains separate.
- Updated the user guide. Formal accessibility certification and independent clinical/UX UAT remain
  outstanding; the checks here cover selected keyboard-accessible controls, loading states and
  responsive viewports.

## Presentation cutover and rehearsal readiness (20 Dec 2026)

- 8081: deployed backend/worker/simulator image safety-ops-hub-backend:capstone-1a558c0 and frontend safety-ops-hub-frontend:capstone-rollback-0f67796 using the release override, --no-build and --pull never; restarted frontend.
- Pre- and post-cutover baseline check: 1 batch, 5 cases, 8 accepted, 1 quarantined, 0 exports, valid audit chain, reachable simulator and fixture mode. Signed-in Operations reports local-rules-v4.
- Private backup: .local/capstone/backup-20261220-184736.dump and .local/capstone/simulator-20261220-184736. Retain volumes and rollback image safety-ops-hub-backend:capstone-rollback-0f67796.
- 8082 was resumed using the release override and candidate tags on retained volumes. DB healthy, migration exited, app services started. Browser sign-in and Operations loaded synthetic data, local-rules-v4 and the local simulator.
- Rehearsal clean-baseline check failed its one-batch/five-case assertion because the rehearsal already contained records; do not reseed. Interactive UAT has not been performed. No commands targeted 8080 or 8083.

Living note for the next implementer. Prefer this over rediscovering intent from chat.
Details of behaviour and limits live in `README.md`, `docs/architecture.md`, `docs/user-guide.md`,
`docs/traceability.csv`, and `docs/validation-and-limitations.md`.

## Release rehearsal and processor study preparation (20 Dec 2026)

- Built the candidate backend from `1a558c0` using a separate image tag. The unchanged frontend image
  was reused. The original 8080 and capstone 8081 applications retain their existing images and data.
- Repeated the 12,600-row load in rehearsal’s disposable test database: **12,600/12,600 reconciled**,
  12,411 extracted, 128 exact repeats, 61 quarantined, zero pending or auto-excluded. Ingest 208.04 s,
  extraction 220.33 s, slower than the previous run; other rehearsal activity ran concurrently.
- All **6 Playwright workflows passed in 47.5 s** and **63 targeted backend regressions passed**
  in 105.11 s (one existing Starlette/httpx warning). API walkthrough passed simulated ACK, duplicate
  decision, human linkage, evidence hashes and audit chain. An explicitly changed-symptom follow-up
  (rash to hospitalization) retained the initial receipt and created its independent provisional clock.
- Rehearsal metrics show 2/14 cases and 2/23 items triaged within 24 hours, and 4/5 verified due clocks
  with on-time simulated ACK (one pending not due). Dates deliberately include delayed/overdue synthetic
  records. These results are not human performance measurements.
- Study project `soh-study` at http://127.0.0.1:8083 has 30 accepted and extracted synthetic reports,
  zero timed sessions, and no cases. The [study protocol](processor-timing-study.md) provides the
  participant procedure, source file, quality review and KPI interpretation. The human effort target
  remains unverified and the product reports `insufficient_sample`.
- Rehearsal image rollback/redeploy retained 17 cases, 13 batches and audit integrity. Governed rules
  metadata synchronization passed. A frontend restart is needed after backend replacement to refresh
  nginx upstream. The [presentation release runbook](presentation-release.md) includes image tags,
  backup, maintenance-window rollout and rollback. Cutover is prepared; the presentation is untouched. Rehearsal services are stopped with volumes retained,
  and the study instance remains running.
- [Detailed rehearsal results](evaluation/rehearsal-1a558c0/README.md) include measured JSON evidence.

## Multilingual extraction and duplicate improvement (20 Dec 2026)

- Implemented `local-rules-v4`, `lexicon-v3` and `dup-rules-v3` with shared source-preserving
  normalization, six additional event concepts, explicit patient descriptions/initials and qualified
  reporter cues. Added scoped negation and explicit episode/identity conflicts. The threshold and
  positive weights remain unchanged. Removed the SQL candidate recency cap and verified retrieval
  past 2,000 intervening records. No embedding service, dependency or database migration was added.
- Final frozen v2 scoring: **60/62 recall (96.8%)**, **60/60 precision**, all **15/15 tokenless** pairs,
  **0/20** hard-negative candidates, **0/320** unsafe no-signal routes, **94/94** urgent flags. The two
  remaining offline misses involve unsupported Portuguese sources. Real API ingestion quarantines
  12 unsupported rows and has 60 eligible pairs: **60/60** persisted candidates versus 52/60 before.
- Separately authored fresh v3/v4 datasets were frozen before evaluation in `a90a2bd` / `ab4c905`.
  Final database outcomes are **19/20 recall and 19/19 precision** (v3), **12/12 and 12/12** (v4),
  with zero candidates among their 20 / 618 labeled negatives. These final reruns are post-hoc:
  first-run v3 had seven labeled false positives, and untouched v4 initially had only 8/12 recall
  with three false positives. Those failures informed denial, episode and identity safeguards.
  The results meet point targets on these synthetic samples, not independent clinical validation.
- Accepted v2 uncertain routing fell from **303/363 to 60/363**. Patient/reporter criterion accuracy
  rose from **54.5% / 47.9% to 98.1% / 100%** on accepted records. Source quotes, schema validation,
  conservative unknown-event routing (denial of one symptom does not establish global absence), independent deadline alerts and human decisions are retained.
- A bounded 11-record Bedrock comparison produced worse reporter/queue accuracy than revised rules
  (8/11 vs 11/11 reporter, 8/11 vs 9/11 queue). Kept deterministic normalization as the default.
  Ollama's previously interrupted CPU comparison provided no demonstrated benefit and was not rerun.
- Full evidence, first-run limitations, baseline-code comparisons, transport adaptation for v3 receipt
  references and reproduction commands are in [the evaluation note](evaluation/terminology-v3/README.md).
  Database tests exercise upload, extraction, stored match keys, SQL blocking, candidate decisions and
  their audit events. No automatic case creation or merging occurs.
- Validation: full backend suite **128 passed**; production frontend build passed. Evaluation manifests
  are checked in the database suite. Existing privacy, audit, human-review and reporting-clock
  regressions remain passing. No browser workflow was run against the preserved application data.
- Both running applications and their databases, including the isolated capstone instance, remain
  unchanged. No containers were rebuilt/restarted and no active configuration or historical candidate
  decision was rewritten. For rollout, use governed rules-version approval and the existing audited
  extraction-rerun workflow. Demo fixture images remain the previously rehearsed versions.

## Capstone demonstration readiness (20 Dec 2026)

The presentation instance is ready at **http://127.0.0.1:8081**. Use the detailed
[capstone runbook](capstone-demonstration.md) for startup, role journeys and recovery.

- Added a Compose demonstration override using existing images and services. The `soh-capstone`
  project owns independent PostgreSQL/simulator volumes, accounts and ignored local configuration.
  The original `safety-ops-hub` project and its data stay on port 8080. Rehearsal uses the separate
  `soh-rehearsal` project on port 8082. No original volumes were removed or rebound.
- Clean presentation baseline: one nine-row batch spanning all five channel labels, eight accepted,
  one malformed row quarantined, five cases (IDs 1-5), zero exports and no accumulated browser test
  records. Relative times were generated on 20 December. Case 4 is due at that day's Zurich end-of-day;
  it will age naturally. Baseline decisions are explicitly labeled automated synthetic preparation.
- `prepare_capstone.py --init` creates separate ignored env values without overwriting existing files.
  Preparation refuses to reseed a populated instance. `--check` waits up to 60 seconds for API readiness
  and checks baseline identity/counts, fixture mode, audit integrity and simulator reachability.
- Offline startup and full down/up recovery passed with `--no-build --pull never`, without deleting
  volumes. Baseline data and credentials survived. The worker has only the internal network, no
  provider keys, and an actual TCP egress attempt was blocked. Ollama and AWS are unnecessary.
- Rehearsal passed all **6 Playwright scenarios in 46.6 seconds**, exercising processor intake and
  verification, medical reviewer assessment, supervisor release, simulated ACK, evidence downloads,
  roles, quarantine recovery, assignment and governed configuration. API verification also passed
  signed simulated handoff, duplicate confirmation, independent clocks, evidence ZIP hashes and the
  audit chain. Rehearsal evidence is in ignored `.local/rehearsal/` files. Rehearsal services are
  stopped after validation with their volumes retained; the presentation stack remains running.
- The live upload file `.local/capstone/live-intake.jsonl` is ready but has not been imported into the
  presentation instance. The exact file content was exercised in rehearsal: three accepted records,
  German and French `potential` classifications, an explainable duplicate candidate, and an Italian
  `no_signal_review` enquiry. Human disposition is required. Never infer seriousness from a rash alone;
  use prepared case 4 for the expedited-clock demonstration.
- Recovery rehearsal found a brief nginx/API startup race. Added the helper's bounded health wait and
  fixed the API helper's error formatter to use `Request.get_method()` instead of a nonexistent
  attribute. Re-tested offline cold start and clean-baseline checks successfully.
- No current blocker to the synthetic capstone demonstration. Operational prerequisites are Docker
  Desktop, existing local images and the ignored demo env/credentials files. Full independent clinical,
  compliance, accessibility and duplicate-quality validation remains outside this demonstration.

## Final stabilization (20 Dec 2026)

- Effective extraction status now reports deterministic rules when deployment mode or provider policy
  blocks model inference, and reports the running rules version instead of stale configuration metadata.
  Configured provider/model remain separately visible. Permitted model status means configured for
  inference; connectivity and per-record fallback remain evidenced by actual extraction runs.
- Governance rejects null, arrays, scalars and malformed JSON with inline feedback. Provider controls
  disable until the editor contains an object, and submission retains server-side schema validation and
  independent approval. Added browser regression coverage for invalid editor input and recovery.
- Resource hooks store the response path alongside data, reject stale responses and stop loading for
  disabled/null paths. Case lists distinguish initial load, error and empty results. Production build
  and the full backend suite passed: **118 tests**, one upstream deprecation warning.
- Frozen v2 reevaluation passed manifest checks. Current duplicate recall is **54/62**, precision
  **54/54**, tokenless **7/15**, hard negatives **0/20**. The eight missed labeled pairs all lack a
  shared recognized event concept. Diagnostic pair IDs, scores and reasons are committed in the
  evaluation JSON. Retained the candidate threshold and human decisions; the 95% target remains unmet.
- `python scripts/demo/verify_demo.py` passed against nginx/API in fixture mode, creating batch 24
  (9 rows, 8 accepted, 1 quarantined), cases 18-22, duplicate decision 59 and export 8. It verifies
  incomplete-to-complete criteria, duplicate sources, independent follow-up/initial clocks, unknown
  receipt, serious unexpected assessment, signed release, simulated ACK, case/inspection ZIP manifest
  hashes and audit-chain integrity. IDs describe this local run. All signing actions are explicitly
  labeled automated synthetic demo actions.
- Refreshed startup/demo instructions, traceability and screenshots. Browser suite covers the full
  processor/reviewer/supervisor path, evidence downloads, RBAC, quarantine recovery, assignment,
  timing, responsive navigation, governed provider fields and invalid JSON. Initial browser capture
  overlapped a stack rebuild and interrupted sign-in; repeated on the stable final stack with
  **6/6 browser scenarios passing in 1.0 minute**. The two workspace checks then passed again
  in 17.3 seconds with captures waiting for loaded data. Refreshed screenshots 01-10 are committed.
- Outstanding: independent WCAG/screen-reader audit, independent duplicate evaluation with demographic
  collisions, real timing participants, client provider qualification and the documented procedure for
  correcting an initial medical assessment once follow-ups exist. External model availability and
  performance were not re-probed in this offline stabilization pass.

## Previous iteration (enterprise workspace UX, 18 Dec 2026)

- Reviewed the approved R01-R16 acceptance matrix and scope, then improved the existing React/CSS
  interface without additional packages. Navigation now has a clear active section, a keyboard skip
  link, contextual breadcrumbs and page titles. The restrained teal palette, consistent form spacing,
  readable table headers and contained overflow apply across intake, review, gateway and governance.
- Operations places prioritized work before measurements, with a bounded scroll area, sticky queue
  headers and shortcuts for deadline risks, triage and handoff review. Existing risk filters and
  server ordering still determine the queue. Case review now shows revision verification, medical
  assessment and handoff progress together. Workbench fallback has an explicit review instruction.
- Governance provides labeled provider and model/profile controls synchronized with the existing
  JSON proposal. Mode restrictions and independent approval requirements are explained there. The
  header displays the effective model or local-rules version. System configuration refreshes every
  15 seconds while visible so activation is reflected without signing in again.
- Fixed stale responses overwriting newer search/filter results, cleared stale records on route/filter
  changes, distinguished initial loading from empty lists, surfaced simulator read errors and handled
  XML-download failures. Gateway polling now includes scheduled retries. Duplicate decision fields
  have accessible names, and Spanish/Italian explicit age/sex descriptors are now recognized by the
  existing conservative matcher. Added a regression for that parsing defect.
- Validation includes the production TypeScript/Vite build and Docker frontend rebuild, 30 passing
  backend tests covering duplicates, extraction safety, timing and evidence packs (one existing
  upstream deprecation warning). Browser scenarios cover intake through signed simulated ACK,
  evidence downloads and audit verification, RBAC, quarantine recovery, assignment, timing, provider
  form editing and six-route narrow viewport checks. The initial workspace locator used an outdated
  tab name and was corrected before its successful standalone rerun. The final full Playwright run
  passed all **5 scenarios in 43.8 seconds**. Desktop and mobile screenshots were captured locally
  in the ignored e2e/test-results directory. The full backend suite was not repeated this iteration.
- Remaining gaps: independent accessibility audit and screen-reader review, real processor timing
  sessions, client provider qualification, an independent duplicate benchmark, and the previously
  documented initial-assessment correction procedure after follow-ups. These UI changes do not
  establish production validation or remove the documented extraction/duplicate recall limitations.

## Previous iteration (Bedrock and local Ollama, 18 Dec 2026)

- Added Bedrock Converse and local Ollama to controlled extraction provider selection. The demo
  deployment runs in fixture mode. Review [provider setup](extraction-providers.md) before switching modes.
- Bedrock uses a bearer API key found in the workspace-level ignored `.env`. The `bedrock-main` CLI
  profile showed `us-east-1`, and both authenticated discovery and inference succeeded there.
  The client hosting, retention and training requirements remain unverified. Bedrock is restricted
  to synthetic development mode in the extraction worker.
- From `us-east-1`, `ListFoundationModels` returned 129 catalog entries and `ListInferenceProfiles`
  returned 106 system profiles and zero application profiles. The [sanitized catalog snapshot](evaluation/bedrock-catalog-us-east-1.json) includes modality, capacity type and profile destination regions. The list indicates
  discovery only. Four IDs were tested with one synthetic Converse call apiece:

  | Model or profile ID | HTTP | Call time | Completion |
  |---|---:|---:|---|
  | `amazon.nova-micro-v1:0` | 200 | 1.58 s | End turn |
  | `amazon.nova-lite-v1:0` | 200 | 1.32 s | End turn |
  | `us.amazon.nova-lite-v1:0` | 200 | 1.29 s | End turn |
  | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | 200 | 1.51 s | 32-token smoke limit reached |

  The catalog also included Nova 2 Lite, Nova Pro, Claude Haiku 5.5, Qwen, Ministral and GPT-OSS
  families. US and Global profiles were visible. Both US profiles tested list us-east-1, us-east-2
  and us-west-2 as possible destinations. Invocation of the remaining entries is unverified.
  In-region Nova Micro is selected for the development comparison on latency and token cost.
- Local hardware is Intel Iris Xe integrated graphics and 15.7 GiB system RAM. Windows reported
  roughly 2 GiB of adapter memory and Ollama reported 100% CPU for the actual 3B model, with a 2.4 GB
  loaded footprint and an 8,192-token context. Ollama 0.40.22 was present. Local Qwen2.5 3B Q4_K_M,
  Qwen2.5 1.5B and Nomic Embed Text were listed, along with a Kimi cloud tag. The installed 3B model
  responded in the initial smoke run. The matched evaluation used the 1.5B model on CPU. Docker
  reached the dedicated loopback Ollama server on port 11435, with cloud disabled in its startup log.
  The model returned five validated responses before the server exited and six reports fell back
  to rules. The follow-up rerun was stopped on request.
- The rebuilt demo stack is in fixture mode. The full backend suite passed **110 tests** with one
  upstream deprecation warning, including provider selection through change control and routing
  restrictions. An earlier overlapping test attempt reset the disposable database and was repeated
  with one test runner. The Docker frontend production build was reused from cache. Playwright was not
  rerun during this provider change.
- See [evaluation](evaluation.md#bedrock-ollama-and-rules-comparison-1718-dec-2026) for measured quality,
  cost and latency. The full offline duplicate rerun recovered 4/15 tokenless pairs and proposed none of
  20 labeled hard negatives. The result is post-hoc. Candidate review and deadline alerts remain separate.

## Previous state (synthetic walkthrough and live verification, 17 Dec 2026)

| Item | Value |
|---|---|
| Repo | local + `origin` → `https://github.com/syedsofiyan2004/Safety_Operations_Hub.git` |
| Scope | R01–R15 PASS; R16 PARTIAL (evidence packs done; WCAG not audited) |
| Backend tests | **104 passed**, one upstream Starlette/httpx deprecation warning |
| Frontend | Docker production build passed (`tsc --noEmit` + Vite) |
| Playwright | **4 passed** against the rebuilt 0004 stack; timing test rechecked after adding its own input |
| Migration | **0004 (head)** verified on the preserved demo database |
| Extraction | fixture default `local-rules-v3`; external dev adapters ready but **no valid key** |
| Data | synthetic only |

### Completed follow-through (17 Dec 2026)

- Added `scripts/demo/seed_demo.py` and its README: stdlib API client via nginx,
  cookie authentication and CSRF, fixture-mode/local-host guard, relative receipt
  dates, unique run IDs, and no credential output. Each run reconciles nine rows
  (eight accepted, one quarantined), builds five cases and checks source/clock outcomes.
  Covers delayed handover, a duplicate source, incomplete criteria completed later,
  non-serious initial assessment then a serious follow-up, a verified case due today,
  and an unknown company receipt. No real timing measurements or exports are seeded.
- Ran the seeder twice successfully: batch 13 / cases 5–9 and batch 16 / cases 11–15.
  The latter run included all final clock assertions. These are local synthetic IDs,
  not fixtures guaranteed on other installations.
- Optional `--update-rules-config` exercised proposal, automated smoke tests,
  separate-demo-account approval and activation. Extraction config ID 4 / version 2
  is active locally and records `local-rules-v3`; the second run skipped it as current.
  Audit rationales explicitly label these automated demo actions. This is not human
  independent QA review or production authorization.
- Rebuilt the Docker stack without removing volumes. Migration 0004 applied;
  `docker compose run --rm --no-deps migrate alembic current` reports `0004 (head)`.
  Backend/worker/simulator/frontend run and the database is healthy. An initial
  `alembic current` in the runtime backend failed because that service deliberately
  has no owner credential; the migration service verification above succeeded.
- Backend suite: `docker compose --profile test run --rm tests`: **104 passed**
  in 103.89 seconds, one upstream deprecation warning.
- Browser suite: `cd e2e; npx playwright test`: **4 passed** in 1.5 minutes.
  Added server-selected timing task/mode visibility/abandonment/metrics coverage;
  extended the full simulated-ACK path to download case and inspection ZIPs.
  Backend tests continue to verify ZIP manifests, hashes and audit evidence.
  Automated browser timing is abandoned with an explicit reason and contributes
  no completed human-effort samples. Screenshots were not refreshed this phase.
- Checked tracked paths and history for private handoff, starter/FDE prompts,
  `.env` and demo credentials: no matches. No external provider was probed.

Remaining work requiring outside input: real processor timing sessions (≥10 per
arm), a valid client-approved provider and its comparison, a new independently
authored held-out set, and PV/QA agreement on initial-assessment corrections after
follow-ups. Other known product gaps remain listed below.

## This phase (AI-assisted pharmacovigilance workflow)

What was done, and where:

1. **Configurable LLM extraction** (`extraction/provider.py`, `extraction/service.py`). Two adapters:
   `anthropic` (`/v1/messages`) and `openai_compatible` (`/chat/completions`). Select with
   `SOH_LLM_PROVIDER`, `SOH_LLM_MODEL`, `SOH_LLM_BASE_URL` (https only), and the key in
   `SOH_LLM_API_KEY` (or the provider-specific variable; worker container only). Extraction is two-phase:
   claim the item, call the provider with **no DB transaction open**, then record the outcome. Every
   external result is anchored to the source text and merged with local rules; a disagreement becomes
   `uncertain`. Timeouts, HTTP errors, invalid output and schema violations fall back to local rules
   (`fallback_used`, visible in the UI and in the audit). Fixture mode and the policy block send no
   network calls; approved mode fails closed while the provider is unverified for the client.
   **No valid key was available**: the Anthropic key is rejected, and the OpenAI probe (one
   user-approved call) returned 401. No further probes were made. The provider is not verified for
   EU hosting, zero retention or no training.
2. **Critical alerts are independent of extraction** (`worker.py`). Alerts run on their own thread
   (`soh-alerts`, every `SOH_ALERT_INTERVAL_SECONDS`, restarted if it dies); extraction has a time budget.
   `test_slow_provider_does_not_delay_alerts` blocks the provider call and asserts the alerts are still created.
3. **Receipt-clock evidence fixes** (`clocks.py`, `screening.py`, `intake/service.py`, `cases.py`).
   - If the Safety handover is earlier than company receipt, day zero conservatively uses the earlier
     point, and export is blocked until the receipt is corrected.
   - Corrections are validated and trigger a re-screen. A correction later than the handover is refused.
   - The raw Safety receipt and its status are preserved.
   - The export blocker for implausible future receipts uses the correct status name.
   - `corrections` is stored as JSONB.
4. **Manual-versus-assisted timing** (`timings.py`, `routers/intake.py`, ItemWorkbench `TimingPanel`).
   - The server assigns each timed task to the manual or assisted arm, balanced per processor.
   - Manual tasks hide all suggestions, screening category and urgency in the item, list, queue and duplicate views.
   - Server wall time runs to disposition; client-reported active time is capped at wall time.
   - Sessions can be abandoned with a reason.
   - The KPI reports `insufficient_sample` until there are 10 tasks per arm, then the reduction with a bootstrap CI.
     The 40% target counts as met only if the CI lower bound is ≥ 40%.
   - **No human sessions have been run.**
5. **KPIs** (`work.metrics`): triage within 24 h at case and item level, with exclusions listed
   explicitly; handover-delay distribution and channel breakdown; duplicate decision precision; auto-exclusions measured
   from signatures; effort KPI. Shown on the Operations page.
6. **Evidence packs** (`evidence.py`):
   - Case pack: `POST /api/cases/{id}/evidence-pack` (any reader).
   - Inspection pack: `POST /api/inspection-pack` (auditor, supervisor or admin).
   - Each is a ZIP with `MANIFEST.json` (per-file SHA-256), a synthetic-data label and an audit chain
     check. Generating one is audited (`evidence_pack_generated`, with the ZIP hash).
   - Download buttons are on Case detail and Governance → Audit.
7. **Held-out v2 and a safety fix.** A new frozen set (committed before evaluation) exposed 107/320
   safety signals routed to `no_signal_review`. The cause was a closed-world "absent" default. `local-rules-v3`
   makes "absent" require an explicit no-event statement. The post-hoc re-runs show 0/320 (v2) and 0/315 (v1)
   at the cost of over-triage. Full disclosure and figures are in `docs/evaluation.md`.

New tests: `test_assisted_workflow.py` (7), `test_extraction.py` (fallback, disagreement, OpenAI adapter,
slow provider), `test_local_rules.py::test_unrecognised_event_without_cue_is_uncertain_not_absent`,
and a new config smoke check ("unrecognised event wording is never marked absent").

### Prior phase open list (first three completed by follow-through above)

- **End-to-end demonstration dataset** (delayed handovers, incomplete then follow-up, duplicates,
  follow-ups changing seriousness, at-risk cases near due, unknown receipts, malformed rows). Not built.
  Planned design: a stdlib host script `scripts/demo/seed_demo.py` that renders scenario definitions
  with times relative to now and drives the real API through nginx (`/api/auth/login` and the
  `x-csrf-token` header). It reads passwords from `.local/demo-credentials.txt` and never prints them.
  Endpoints are listed in `backend/tests/test_workflow.py`.
- `docker compose up -d --build` (applies 0004 to the demo DB), the frontend Docker build, and the
  Playwright re-run. New UI elements need e2e coverage (timing panel, evidence pack buttons, metrics).
- Propose and approve an `extraction` config revision recording `local_rules_version: local-rules-v3`
  through change control. Existing installs still show v2 in the active config; runs record v3.
- External-model comparison on held-out v2 (needs a valid, client-approved key).
- Duplicate detection without shared tokens (0/15 on v2) and recognition of non-token patient and reporter descriptions.

### Startup

```powershell
python scripts/init_env.py
docker compose up -d --build
# UI http://127.0.0.1:8080 — passwords in .local/demo-credentials.txt (gitignored)
```

## Previous phase (operational workflows) completed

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
- R16: WCAG not audited; English-only UI.
- The limited synthetic development comparison above is complete. Both held-out sets share their author with the rules. The timing study
  exists, but no sessions have been run, so there is no effort-reduction claim. The XML is a demonstrator contract,
  not E2B(R3). The simulator ACK is not a regulatory acknowledgement.
- `local-rules-v3` over-triages non-safety items (54/55 on v2) until a verified model or a broader
  no-event lexicon reduces it.

## Next priorities

1. Run real timing sessions with processors (at least 10 per arm) to measure the effort reduction against the 40% target.
2. Verify client provider requirements and compare on an independently authored held-out set.
3. Agree with PV/QA how an initial assessment is corrected after follow-ups exist.
4. Improve duplicate recall without shared tokens, using human-confirmed candidates only. Also a WCAG pass.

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
