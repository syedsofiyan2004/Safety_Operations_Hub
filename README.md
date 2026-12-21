# Safety Operations Hub (local pilot)

A local-first pharmacovigilance intake and case-preparation pilot for a simulated specialty-pharma
client (Basel). It imports adverse-event reports from five channels in five languages, keeps every
received row accounted for, suggests evidence-anchored minimum criteria, and supports human triage,
day-zero tracking, medical assessment, electronic signatures, audit, change control and a reviewed
XML handoff to a **local SafetyOne import simulator**.

> **Synthetic data only. Prototype, not a validated GxP system.** No Part 11 certification, E2B(R3)
> conformance or regulatory submission is claimed. The 15-calendar-day rule is a client-stated pilot
> assumption, not a complete regulatory rulebook. See [docs/validation-and-limitations.md](docs/validation-and-limitations.md).

## What the system does and does not decide

| Decided by people (in the product, signed and audited) | Done by the system |
|---|---|
| Exclusion of an intake item (reason and signature) | Import, reconciliation, quarantine of unreadable rows |
| Case creation, linking, verification (signature) | Conservative screening category (a suggestion, never an exclusion) |
| Seriousness, expectedness, causality (medical reviewer only, signature) | Evidence-anchored extraction suggestions |
| Whether a follow-up changes seriousness (medical reviewer, signature) | Deterministic day-zero and due-date calculation from verified criteria and company receipt |
| Duplicate confirmation or rejection | Explainable local duplicate candidates |
| Export release (supervisor signature) and configuration approval (independent supervisor signature) | Alerts, escalation, XML generation and XSD validation |

For the capstone presentation with isolated data and offline startup, follow the
[demonstration runbook](docs/capstone-demonstration.md).

## Quick start

Requirements: Docker Desktop (Compose v2) and Python 3.10+ for the one-time environment script.

```powershell
python scripts/init_env.py          # writes .env with random local DB passwords (fixture mode)
docker compose up -d --build        # db, migrate+seed, backend, worker, simulator, frontend
```

Confirm Docker Desktop is running before starting. Existing installs retain their database and active
controlled configuration. For the offline demonstration, set `SOH_EXTRACTION_MODE=fixture` in the
repo-local ignored `.env` before starting the stack. Provider setup is in
[extraction providers](docs/extraction-providers.md).

Run `python scripts/demo/verify_demo.py` after startup to create and verify a fresh synthetic
walkthrough through the real API, including signed simulator handoff and ZIP evidence hashes.
It adds records with unique source IDs and prints only synthetic references and validation results.

Open http://127.0.0.1:8080. Demo accounts and their generated passwords are written to
`.local/demo-credentials.txt` (git-ignored) on first start.

| Account | Role |
|---|---|
| `proc.anna@pharmacovigilance.com`, `proc.ben@pharmacovigilance.com` | Case processor |
| `med.rhea@pharmacovigilance.com` | Medical reviewer |
| `sup.lena@pharmacovigilance.com`, `sup.marco@pharmacovigilance.com` | Supervisor (two, so configuration approval can be independent) |
| `admin.lukas@pharmacovigilance.com` | Administrator (Dr. Lukas Brenner) |
| `audit.ida@pharmacovigilance.com` | Auditor (read-only) |

Load the synthetic sample batches (development envelope file plus one file per channel adapter):

```powershell
docker compose cp data/synthetic/development/inputs/intake-development.jsonl backend:/tmp/dev.jsonl
docker compose cp data/synthetic/adapters backend:/tmp/adapters
docker compose exec backend python -m app.cli import-file /tmp/dev.jsonl envelope_jsonl
docker compose exec backend python -m app.cli import-file /tmp/adapters/crm-export.csv crm_csv
```

Or upload them in the UI under **Intake & triage → Import a source batch**.

For a complete walkthrough with receipts relative to today, run
`python scripts/demo/seed_demo.py`. It creates five synthetic cases covering delayed
handover, duplicates, completion of missing criteria, a serious follow-up, a case
due today and an unknown receipt, plus one quarantined row. See
[demo instructions](scripts/demo/README.md) for the optional controlled rules-version update.

Reset all local data: `docker compose down -v` (removes only this project's volumes).

## Extraction modes

| `SOH_EXTRACTION_MODE` | Behaviour |
|---|---|
| `fixture` (default) | Deterministic local rules (`local-rules-v4` on a new build). No AI inference, no network. |
| `external_dev` | Anthropic, OpenAI-compatible APIs or Bedrock for synthetic development. Pseudonymised payload, fail-closed identifier gate and local-rules fallback. |
| `local_ollama` | Local host Ollama with schema-constrained JSON and the same evidence checks. Selecting a cloud provider in this mode falls back to rules. |
| `approved` | Fails closed (no external call) unless `SOH_LLM_PROVIDER_VERIFIED_FOR_CLIENT` is set after verification of EU hosting, retention and training terms. |

Only the `worker` container receives provider API keys and is attached to an egress network.
See [provider setup and bounded evaluation](docs/extraction-providers.md) for model selection, Ollama setup
and the Bedrock credentials and region settings.

## Tests

```powershell
docker compose --profile test run --rm tests                 # backend tests (pytest)
cd frontend; npm ci; npm run build                           # type-check and production build
cd e2e; npm ci; npx playwright test                          # browser workflows against the running stack (uses local Edge)
```

Evaluation and load scripts (results are in [docs/evaluation.md](docs/evaluation.md)):

```powershell
docker compose --profile test run --rm --no-deps -e PYTHONPATH=/app -v ./scripts:/scripts:ro -v ./docs:/docs tests python /scripts/heldout/evaluate_heldout.py
docker compose --profile test run --rm --no-deps -e PYTHONPATH=/app -v ./scripts:/scripts:ro -v ./docs:/docs tests python /scripts/load/load_test.py
```

## Repository layout

```
backend/app/            FastAPI application (routers, domain services, extraction, gateway, audit)
backend/simulator/      Local SafetyOne import simulator (SQLite, XSD + business rules, ACK/reject)
backend/alembic/        Database schema, least-privilege grants, append-only triggers
backend/tests/          Backend test suite
frontend/               React + TypeScript UI served by nginx (proxies /api)
e2e/                    Playwright browser tests
data/synthetic/         Development fixtures, adapter samples, frozen held-out set (inputs and labels separate)
scripts/                Environment setup, held-out generator/evaluator, load test
docs/                   Architecture, user guide, security, evaluation, validation, traceability
```

## Documentation

- [Architecture](docs/architecture.md)
- [User guide](docs/user-guide.md)
- [Security and data protection](docs/security.md)
- [Evaluation and load results](docs/evaluation.md)
- [Validation status and known limitations](docs/validation-and-limitations.md)
- [Requirement traceability](docs/traceability.csv)
- [AI-assisted development disclosure](docs/ai-assisted-development.md)

Refresh the application screenshots against the running fixture stack from `e2e` with
`$env:SOH_CAPTURE='1'; npx playwright test`. Images are written to `docs/screenshots`.
The tests read generated demo passwords from the ignored credentials file.
