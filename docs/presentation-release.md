# Presentation release preparation

## Current account administration release (21 Dec 2026)

The verified backend and frontend both use the local tag `user-administration-v2`. Resume with
these tags using the capstone runbook and release override. Migrations 0005/0006 only grant narrow
user-column privileges; historic account IDs, case data and signatures are preserved. The seven
accounts were renamed through audited admin operations and existing passwords retained. Read the
updated private credential file. Previous images `capstone-1a558c0` and `enterprise-readiness` and
the pre-cutover DB backup are retained. If rollback is needed, retain volumes and account IDs,
set both previous tags and recreate `backend worker simulator frontend` with `up -d --no-deps
--no-build --pull never`, then restart frontend. Keep the current migration container and schema
revision because the older migration image cannot recognize 0006. An older API does not contain
the admin-only directory restriction, so use only as a temporary recovery measure. Do not restore the database merely to
rollback code. Account renames remain valid with the prior login implementation.

## Current frontend-only release (20 Dec 2026)

Presentation and rehearsal now use `safety-ops-hub-frontend:enterprise-readiness` (image
`e1c7285b3a20`) with backend `capstone-1a558c0`. For a normal resume use the updated capstone
runbook. To roll back only the presentation frontend, set the following tags and run:

```powershell
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:capstone-1a558c0'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:capstone-rollback-0f67796'
docker compose -p soh-capstone --env-file .local/capstone/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml up -d --no-deps --no-build --pull never frontend
python scripts/demo/prepare_capstone.py --check
```

The previous frontend image `9bdd1a8230a4` is retained. Restore the enterprise-readiness tag to
resume the current release. The backend, worker, database and simulator require no change for a
frontend rollback. Existing baseline data and private backup remain intact. The original 8080 and
study 8083 projects were left on their previous images.

## Historical backend release preparation

Candidate backend `safety-ops-hub-backend:capstone-1a558c0` was built from commit `1a558c0`.
The frontend source is unchanged since the prior demonstration build, and the exact frontend image
was reused in rehearsal. Existing presentation images were retained under local rollback tags:

| Role | Candidate | Rollback |
|---|---|---|
| Backend, worker, simulator, migrate | `safety-ops-hub-backend:capstone-1a558c0` | `safety-ops-hub-backend:capstone-rollback-0f67796` |
| Frontend | `safety-ops-hub-frontend:capstone-rollback-0f67796` | Same image |

Local image IDs: candidate backend `cd5718284f81`, rollback backend `16fdf8f16869`, frontend
`9bdd1a8230a4`. These tags are workstation-local; keep the images available and do not prune them.
The release has no database schema change from 0f67796. Both tags were exercised on rehearsal.
The original application on 8080 and presentation application on 8081 remain on their existing images.

## Rollout during a demonstration maintenance window

Use the existing `soh-capstone` project, env and volumes. Confirm the clean baseline first using
`python scripts/demo/prepare_capstone.py --check`. Finish any ongoing activity and retain a local
backup. The PostgreSQL dump is written in the container and copied locally to avoid PowerShell
binary redirection issues. Store it in the ignored `.local` directory and keep it private.

```powershell
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:capstone-1a558c0'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:capstone-rollback-0f67796'
$compose = @('-p','soh-capstone','--env-file','.local/capstone/compose.env','-f','docker-compose.yml','-f','docker-compose.demo.yml','-f','docker-compose.release.yml')
docker compose @compose stop worker frontend backend simulator
$stamp = Get-Date -Format yyyyMMdd-HHmmss
docker compose @compose exec -T db pg_dump -U soh_owner -d soh -Fc -f /tmp/soh-capstone-before-release.dump
if ($LASTEXITCODE -ne 0) { throw 'Database backup failed' }
docker cp soh-capstone-db-1:/tmp/soh-capstone-before-release.dump ".local/capstone/backup-$stamp.dump"
if ($LASTEXITCODE -ne 0) { throw 'Database backup copy failed' }
docker cp soh-capstone-simulator-1:/data ".local/capstone/simulator-$stamp"
if ($LASTEXITCODE -ne 0) { throw 'Simulator backup copy failed' }
docker compose @compose up -d --no-deps --no-build --pull never backend worker simulator frontend
docker compose @compose restart frontend
python scripts/demo/prepare_capstone.py --check
```

Confirm effective local rules v4 and fixture mode on Operations or `/api/system`. Review the
prepared cases, source evidence, clocks, audit and simulator connectivity. Existing extraction runs
and decisions remain historical evidence. Use normal governance to propose only the version metadata
change, test, approve with the separate supervisor and activate. The rehearsal exercise used dual
synthetic accounts and succeeded. Historical runs can be rerun through the existing audited workflow
when explicitly desired. The presentation baseline does not require bulk reruns.

Record the release tags in the session/runbook before any subsequent restart. Use the same override
and environment variables for later `up` commands, including offline down/up recovery.

## Rollback

Retain the database and simulator volumes. Use the same `$compose` arguments, set the backend tag to
`safety-ops-hub-backend:capstone-rollback-0f67796`, keep the same frontend tag, and execute:

```powershell
docker compose @compose up -d --no-deps --no-build --pull never backend worker simulator frontend
docker compose @compose restart frontend
python scripts/demo/prepare_capstone.py --check
```

Verify the effective rules version is v3. If v4 metadata had been activated, use a governed v3
metadata revision to synchronize it. Rehearsal rollback and redeployment retained 17 cases, 13
batches and an intact audit chain. The effective version correctly reported v3 while configured
metadata remained v4. A frontend restart was required after backend replacement because nginx had
cached the previous upstream address. The database backup is for disaster recovery; ordinary image
rollback requires no database restore. Preserve any new evidence and use a separate recovery project
if a backup must be restored for inspection.
