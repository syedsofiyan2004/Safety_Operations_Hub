# Engineering handoff — Safety Operations Hub

Living note for the next implementer. Prefer this over rediscovering intent from chat.
Details of behaviour and limits live in `README.md`, `docs/architecture.md`, `docs/traceability.csv`, and `docs/validation-and-limitations.md`.

## Current state (phase: safety-critical workflow integrity)

| Item | Value |
|---|---|
| Repo | local + `origin` → `https://github.com/syedsofiyan2004/Safety_Operations_Hub.git` |
| Scope complete | R01–R15 PASS; R16 PARTIAL; integrity phase added |
| Backend tests | **74 passed** (`docker compose --profile test run --rm tests`) |
| Frontend build | passed (`tsc` + `vite build` in Docker image) |
| Playwright | **2 passed** (Edge, live stack) |
| Data | synthetic only; fixture extraction default (`local-rules-v2`) |

### Startup

```powershell
python scripts/init_env.py
docker compose up -d --build
# UI http://127.0.0.1:8080 — passwords in .local/demo-credentials.txt (gitignored)
```

### What this phase added

1. **Export integrity** — `gateway/service.assert_export_current` revalidates revision, readiness blockers, content hash and release signature on release, submit and worker transmit. Case revision / regenerate supersedes non-accepted exports and cancels queued attempts. Historical `ImportAttempt` ACKs are retained. Completion only applies to clocks listed in `export.covered_clocks`.
2. **Independent obligations** — `cases.export_blockers` blocks generate/release/transmit while pending follow-up decisions, unknown/awaiting clocks, unresolved receipts or essential fields remain. Follow-up decisions freeze `assessment_snapshot`, `receipt_snapshot`, rule/config versions. Follow-up clocks use that frozen assessment context.
3. **Quarantine** — CSV missing `synthetic` marker quarantined (no default-true). Null bytes / unsupported language quarantined. Leaving quarantine requires signed `quarantine_disposition` with `authorised_disposition` or `recover_for_reprocessing`.
4. **Alerts / queue** — Resolved alerts reopen when the condition recurs (`alert_reopened`). Import failures escalate. Cases with unfinished clocks after `import_accepted` stay on the work queue; quarantine `awaiting_reprocess` stays visible.
5. **Signatures / evidence** — `sign(..., decision=)` binds a canonical decision payload into `content_hash`; payload stored on `signatures.decision_payload`. DB triggers block mutation of intake/quarantine source evidence columns.

Migration: `0002` (decision_payload, covered_clocks, quarantine signature fields, follow-up snapshots, evidence triggers).

### Prior phase (still true)

- Local-first Compose stack; SafetyOne is a **simulator** (not E2B(R3) / not a regulator ACK).
- Lexicon-v2 closed the 12 held-out AE misses post-hoc (disclosed in `docs/evaluation.md`).
- External LLM comparison not run (invalid Anthropic key). `approved` mode remains fail-closed.

### Key files touched this phase

- `backend/app/gateway/service.py`, `cases.py`, `signatures.py`, `alerts.py`, `work.py`
- `backend/app/intake/{service,adapters}.py`, `routers/{intake,cases}.py`, `clocks.py`, `models.py`
- `backend/alembic/versions/0002_workflow_integrity.py`
- `backend/tests/test_workflow_integrity.py` (+ updates to `test_intake.py`)
- UI: `Gateway.tsx`, `Intake.tsx`, `CaseDetail.tsx`, `components.tsx`

### Unresolved / next priorities

1. Background import job with progress (sync upload still ~300s proxy-bound) — main R16 gap.
2. External_dev comparison once a valid provider key/base URL is available.
3. New separately frozen held-out set before further extraction generalisation claims.
4. Evidence-pack export + accessibility audit (R16).
5. No paired human timing — do not claim effort reduction.

### Decisions and rationale

- **Cancel vs delete** queued stale imports: cancel with reason, keep the row (audit + history).
- **covered_clocks on export**: makes initial vs follow-up completion independent without inventing a second gateway message type.
- **Decision hash wraps base hash**: verification signatures without a decision payload stay revision-hash-only; clinical/disposition/release signatures always pass `decision=`.
- **Evidence triggers allow status updates**: only immutable columns are protected so triage/disposition still works.
