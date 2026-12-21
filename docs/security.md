# Security and data protection

These are product controls for a local, synthetic-data pilot. They are not a validated security
boundary for production use and have not been independently penetration-tested.

## Data handling

- Synthetic data only. Import rejects envelope rows without `"synthetic": true` (quarantined, not lost).
- No real patient, reporter or client data in code, tests, logs, fixtures or Git.
- Technical logs carry identifiers and outcomes only (item ref, run id, status), never narratives or
  credentials. A test asserts no narrative text reaches logs in fixture mode.
- The generic 500 handler logs only the exception type and returns a generic message.
- `.env`, `.local/` (demo credentials) and generated load data are git-ignored. `scripts/init_env.py`
  generates random database passwords and never writes an API key.

## External extraction (development only)

- Only the worker receives inference credentials or connects to an inference endpoint.
- Bedrock accepts the Bedrock bearer key at the AWS runtime endpoint built from the deployment region.
  Bedrock inference requires synthetic intake and `external_dev` mode.
- `local_ollama` accepts only the configured loopback or Docker host endpoint and checks for a
  locally installed model before sending a report. Start the local server with `OLLAMA_NO_CLOUD=1`.
  A local inference failure goes to deterministic rules.
- Payload minimisation: the narrative only (no source metadata), `P-SYN-*` / `R-SYN-*` tokens replaced
  by `[PATIENT_n]` / `[REPORTER_n]` and restored locally after validation.
- Fail-closed identifier gate: e-mail addresses, phone numbers, long numeric identifiers, IBANs, URLs,
  date-of-birth cues, honorific + name and name labels block the call (`policy_blocked`); the item
  remains visible for manual extraction.
- Strict output schema (`extra="forbid"`): a model response containing seriousness, causality,
  exclusion or deadline fields is rejected. Evidence must match a source span, and a structured value must
  occur inside its own evidence quote.
- `approved` mode makes no external call unless `SOH_LLM_PROVIDER_VERIFIED_FOR_CLIENT` is set. A
  configured key is not evidence of EU hosting, zero retention, no training or client authorisation.
- Untrusted instructions inside reports are treated as data; tests cover injected text.

## Authentication, sessions and signatures

- Unique accounts, Argon2id password hashes, random per-installation demo passwords.
- Session cookie `HttpOnly`, `SameSite=Strict`, 8-hour expiry, server-side revocation on logout, username/role/state change and password reset.
- CSRF: double-submit token (`soh_csrf` cookie and `x-csrf-token` header) on every state-changing call.
- Account lockout after 5 failed logins or re-authentications; unlock by an administrator with a reason.
- Electronic signatures require password re-entry and are bound to record type, id, revision, content
  hash, meaning, signer and time. A failed re-authentication returns 403 (the session stays valid).

## Authorisation (server-side)

| Permission | processor | medical_reviewer | supervisor | admin | auditor |
|---|:-:|:-:|:-:|:-:|:-:|
| Read operational data | ✓ | ✓ | ✓ | ✓ | ✓ |
| Import, triage, link, exclude, correct receipt, edit/verify case, decide duplicates, generate export, submit import | ✓ | | ✓ | | |
| Medical assessment, follow-up significance | | ✓ | | | |
| Release export | | | ✓ | | |
| Acknowledge alert | ✓ | ✓ | ✓ | | |
| Escalated alert acknowledgement | | | ✓ | | |
| Evaluate alerts, simulator fault injection | | | ✓ | ✓ | |
| Propose / test / activate configuration | | | ✓ | ✓ | |
| Approve configuration (not own proposal) | | | ✓ | | |
| Read audit trail and signatures | | | ✓ | ✓ | ✓ |
| View account directory, create/edit/deactivate/reactivate, reset passwords, unlock users | | | | ✓ | |
| Reopen excluded item | | | ✓ | | |

Every denial returns 403 and is audited. Administrator account changes require password re-entry
and a reason. Passwords and hashes are omitted from directory responses and audit events. Supervisor
assignment retains its operational eligible-owner list; login identities and historical evidence are separate.

## Database

- Runtime role `soh_app`: no DDL, no DELETE anywhere, INSERT/SELECT only on append-only tables,
  column-level UPDATE on `users.failed_attempts`, username, display name, role, active state and password hash,
  and INSERT on users (migrations 0005/0006). No account deletion. Owner role used for migrations only.
- Triggers reject UPDATE/DELETE/TRUNCATE on append-only tables for every role.
- Partial unique index: one active configuration per key.

## Web

- nginx: CSP `default-src 'self'` (no inline script), `X-Frame-Options: DENY`, `nosniff`,
  `Referrer-Policy: no-referrer`, published on `127.0.0.1` only.
- Upload limits: 5 MB, 20,000 rows per batch.
- XML: generated with lxml, parsed with defusedxml (no entities, no network); XSD validation.

## Dependencies and licences

Backend (Python, pinned with hashes in `backend/requirements.lock`, installed with `--require-hashes`):

| Package | Version | Licence |
|---|---|---|
| fastapi | 0.168.1 | MIT |
| starlette (via fastapi) | 1.10.0 | BSD-3-Clause |
| uvicorn | 0.58.0 | BSD-3-Clause |
| sqlalchemy | 2.1.10 | MIT |
| pg8000 | 1.31.8 | BSD-3-Clause (chosen over psycopg, which is LGPL) |
| alembic | 1.20.1 | MIT |
| pydantic / pydantic-settings | 2.14.4 / 2.16.4 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| lxml | 6.2.1 | BSD-3-Clause |
| defusedxml | 0.7.1 | PSF-2.0 |
| httpx | 0.29.0 | BSD-3-Clause |
| python-multipart | 0.0.34 | Apache-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| opentelemetry-api (transitive via fastapi; no SDK/exporter installed, `OTEL_SDK_DISABLED=true`) | 1.46.1 | Apache-2.0 |
| pytest (test image only) | 9.2.0 | MIT |

Frontend and e2e (npm, `package-lock.json`):

| Package | Version | Licence |
|---|---|---|
| react / react-dom | 19.3.1 | MIT |
| react-router-dom | 7.18.7 | MIT |
| vite | 8.4.4 | MIT |
| @vitejs/plugin-react | 6.3.1 | MIT |
| typescript | 7.0.2 | Apache-2.0 |
| @types/react / @types/react-dom | 19.3.4 / 19.3.0 | MIT |
| @playwright/test (e2e only) | 1.66.0 | Apache-2.0 |

Container base images: `python:3.12-slim`, `postgres:17-alpine` (PostgreSQL licence),
`node:24-alpine` (build stage only), `nginxinc/nginx-unprivileged:1.29-alpine` (BSD-2-Clause).

No copyleft (GPL/AGPL/LGPL/SSPL) package is a direct dependency. Transitive licences were not
exhaustively audited; run a licence scanner before any distribution.
