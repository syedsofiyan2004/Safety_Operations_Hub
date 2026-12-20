# Synthetic walkthrough dataset

For the clean capstone presentation instance, use the
[isolated demonstration runbook](../../docs/capstone-demonstration.md).
The commands below add to the regular development instance.

Start the fixture-mode stack, then run from the repository root:

```powershell
python scripts/demo/seed_demo.py
# Optional: exercise controlled v3 metadata update with separate demo accounts
python scripts/demo/seed_demo.py --update-rules-config
# Inspect generated synthetic records without logging in or importing anything
python scripts/demo/seed_demo.py --render-only
```

The script uses Python's standard library and the real nginx API at
`http://127.0.0.1:8080`. Passwords are consumed in memory from the git-ignored
`.local/demo-credentials.txt`; they are never printed. Only local HTTP targets and
fixture extraction are supported. No provider key is used. All generated sources
are marked synthetic. Times are relative to the run, in UTC; pilot clocks still
use the configured Europe/Zurich calendar.

| Source suffix | Walkthrough outcome |
|---|---|
| DELAYED + DUPLICATE | Company receipt 16 days ago, Safety receipt one hour ago; two retained sources in one overdue provisional case |
| INCOMPLETE + COMPLETION | Unknown product initially leaves the case awaiting criteria; later source completes criteria and starts day zero |
| INITIAL + SERIOUS-FOLLOWUP | Signed non-serious initial assessment; later hospitalisation and signed follow-up decision produce an independent provisional follow-up clock |
| NEAR-DUE | Receipt 15 days ago; verified serious unexpected case due at the end of today's local calendar day |
| UNKNOWN | Unknown company receipt; no fabricated due date |
| MALFORMED | Numeric language value; quarantined and retained for recovery |

One run imports nine rows, reconciles eight accepted and one quarantined, and
creates five cases. The script checks reconciliation and clock/source outcomes
and prints only a synthetic label, run ID and record IDs. Medical decisions and
the optional separate-account config approval are **automated demo actions**,
explicitly labelled in their audit rationale; they are not human clinical or QA
approval. No timing sessions or exports are created by the seed script.

Each run gets new source IDs and adds records without deleting existing data.
`--run-id` can supply a unique alphanumeric ID of up to 32 characters. Do not reuse
an ID: source repeat protection would prevent a fresh walkthrough. Failures can
leave a partially completed batch/workflow; inspect it in Intake before retrying
with a new run ID. No automatic cleanup or rollback of evidence is attempted.

The config option copies the active extraction content, changes only
`local_rules_version`, runs smoke tests, approves with the other demo supervisor,
and activates through the normal endpoints. It skips the change if the running rules version is already active. This exercises the prototype's controls; deployment approval still needs
real responsible people.
