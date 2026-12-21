# User guide

The banner at the top of every page states the data mode (synthetic only), the extraction mode and
that the gateway is a local simulator. On the local workstation it identifies presentation, rehearsal
or timing study by port. Expand **Environment details** for the demonstrator and validation limits.
Times are shown in Europe/Zurich with the actual GMT offset for the date.

## Operations (everyone)

- **Counters**: overdue, due within 24 h, unknown or unverified dates, uncertain intake, open alerts,
  duplicate candidates. Dashes and a loading message mean counts are unavailable until the overview
  arrives. The as-of timestamp identifies the last successful snapshot, and during a failed refresh
  the counts are hidden with retry feedback. A zero is a measured value.
- **Intake reconciliation**: rows received = accepted + exact source repeats + quarantined. "Auto-excluded
  by system" is always 0.
- **Alerts**: pre-breach (72 h, 24 h), overdue, unknown day zero, unknown receipt, internal triage
  target, failed simulated import, open quarantine. Open alerts are listed first, then by severity and
  due time. Acknowledge with a note; alerts that stay unacknowledged or near breach escalate, and
  escalated alerts can only be acknowledged by a supervisor. Alerts resolve automatically when the
  condition clears. Supervisors can run **Evaluate alerts now**; the worker also evaluates periodically.
- **Prioritised work queue**: unknown dates first, then overdue, due within 24 h, 72 h, on track. Each
  row states the next action, the role it needs and its owner. Search and filter by risk, work type,
  owner (**My work**, **Unassigned**) or "needs my role"; the list shows ten rows per page. Use **Review alerts** to jump to the alert panel.
- **Ownership**: processors (and medical reviewers for cases) can **Claim** unowned work and **Release**
  their own. Supervisors can **Assign…** to anyone eligible; reassigning someone else's work needs a
  reason. Alerts follow the owner. At-risk work with no owner escalates to supervisors 24 h before due.
  A new case is owned by the processor who created it.
- **Alert views**: *For me* (assigned to you, or to your role when unowned), *Escalated*, *All active*,
  *Resolved*. The header shows your open alert count, links directly to personal alerts and refreshes every 30 s.

## Intake & triage (processor, supervisor)

1. **Import a source batch**: choose the adapter (envelope JSONL, e-mail .eml, call transcript text,
   CRM CSV, social-vendor JSON, sales form CSV) and upload a synthetic file. The selected adapter
   displays the expected format and a downloadable synthetic example. The upload control explains missing
   or empty files and warns about a mismatched extension. Malformed rows still reach quarantine. The upload is queued and the
   worker imports it in the background; the batch table shows live progress and then the
   reconciliation. A failed batch shows where it stopped; **Retry import** (with a reason) resumes from
   the last committed row without duplicating earlier rows. Click a batch reference to list its items.
   Unreadable, malformed or conflicting rows go to **Quarantine** with the raw content.
2. **Quarantine**: search, claim, and either sign a **Disposition** (close without intake, or hold for a
   vendor resend) or **Recover**: correct the record (JSON prefilled from the raw row; a receipt time needs
   an evidence reference) to create a new intake item linked to the quarantined row, or link the row to
   an intake item that already holds the report. Recovery needs your signature; the original raw row is
   never changed.
3. **Find items**: search by reference, source ID or narrative text; filter by status, channel and owner.
4. Open an item. The left side shows the verbatim source with highlighted evidence for each
   suggestion, the raw record, and the **company receipt** panel (original value, status, Safety
   handover and import time, which are not used for clocks).
5. If receipt is unknown or ambiguous, use **Correct receipt** with the verified timestamp (ISO 8601
   with offset), an evidence reference and a reason. This creates a history entry and recalculates
   dependent clocks without deleting earlier calculations.
6. Review the **screening** category and the **extraction suggestions**. They are suggestions only.
7. **Human disposition**:
   - **Create case**: review the assisted draft for each minimum criterion (present / absent / uncertain),
     confirm its source evidence and confirm the case fields. Editing a criterion or its evidence
     clears that confirmation. The create and link actions require all four confirmations. Fields must appear in the source.
   - **Link to existing case**: as follow-up (separate follow-up clock if a medical reviewer confirms
     it changes seriousness), duplicate source, or additional information.
   - **Request information**: records the request and reason; the item stays open.
   - **Exclude**: requires a reason and your electronic signature. Only a supervisor can reopen.

## Cases & medical review

- **Next action** identifies the responsible role, current action and any export blockers from the
  case state. Follow the review link to the relevant part of the case.
- **Reporting clocks**: initial and follow-up clocks with day zero, the source that established each
  criterion, due date and due time (end of the due day in Europe/Zurich), rule version and status
  (`awaiting_criteria`, `unknown_start`, `provisional`, `verified`, `no_pilot_rule`). Superseded
  calculations stay in the clock history. Completed clocks retain their historical due time and
  completion evidence without a live countdown. Each clock states which medical assessment governs it.
  The initial clock uses the assessment of the initial report, a follow-up clock the assessment made after
  that follow-up, so a later reassessment never changes an earlier obligation.
- **Revise** (processor): change fields or criteria evidence with a reason. Every change creates a new
  revision; earlier signatures no longer apply.
- **Processor verification**: sign the current revision (password re-entry).
- **Medical assessment** (medical reviewer only, after verification): seriousness and criteria,
  expectedness, causality, rationale, signature. The three judgments require explicit selections.
  Medical reviewers default to the
  "verified, awaiting assessment" list.
- **Follow-up significance** (medical reviewer): for each follow-up, decide whether it changes
  seriousness, with rationale and signature.
- **Generate export** (processor, once assessed): creates XML for the current revision and validates
  it against the demonstrator XSD.

## Duplicates

Each candidate shows both sources side by side, the score, the signals and the algorithm version
that generated it. The current threshold and matcher version are separately displayed. A historical
candidate retains its original provenance; the score is weighted evidence rather than a probability.
Search case, intake, source or #candidate references and sort by score or candidate age; eight candidates
are shown per page. Record
**Same case**, **Not the same case** or **Defer** with a reason. Confirming does not merge anything;
link the newer source to the case from its triage page.

## SafetyOne gateway (simulator)

- Case detail opens the gateway scoped to that case. An export reference opens only the matching export,
  with a return link and a link to all cases. Case-specific views show matching attempts and ACKs.
  Global simulator activity and fault-injection controls are on the all-cases gateway.
- **Release…** (supervisor): signature bound to the export hash; refused if the case changed since the
  export was generated.
- **Submit to simulator** / **Retry simulated import**: queued for the worker. Accepted imports show the
  simulator ACK id and confirm the payload hash the simulator received; rejected or failed ones show
  errors, stay outstanding, raise an alert and can be retried. Outages (network or 5xx) retry
  automatically after 1, 5 and 15 minutes; **Retry now** brings a scheduled retry forward. Business-rule
  rejections are never retried automatically. Before release and every send, the export is re-checked
  against the live case and clocks; any mismatch blocks it.
- **Simulator status**: received imports and fault injection (`normal`, `reject_next`, `error_next`)
  for testing rejection and retry paths.

## Audit & governance

- **Audit trail** (auditor, supervisor, admin): filter by actor, action, entity, reference and time;
  expand before/after values; **Verify chain integrity** recomputes the hash chain.
- **Signatures**: every signature with meaning, record, revision and content hash.
- **Configuration control**: propose a change (JSON validated against a strict schema) → **Run regression
  tests** → independent supervisor **Sign approval** (not the proposer) → **Activate**. Superseded
  versions offer **Propose rollback**, which follows the same path.
- **Users** (administrator only): view/search the account directory, add accounts with an email-style
  username (such as `proc.anna@pharmacovigilance.com`), set display name and role, edit access,
  deactivate/reactivate, reset passwords and unlock with a reason. Creation, edits and resets require
  the administrator's password and a reason. New passwords require at least 12 characters and are
  never redisplayed. Username, role, active-state and password changes revoke the affected sessions.
  Existing account IDs, cases, source evidence and signed audit history are retained. Reassign open
  incompatible work through the supervisor before changing access. Administrators cannot remove
  their own administrator status.


## Extraction status and configuration

The header shows the provider/model permitted by the deployment policy. A blocked model selection
shows deterministic rules. Governance → System lists configured provider/model separately from the
permitted inference status. A configured model is not a live health check. Review the outcome and
fallback reason in each intake item's extraction panel before acting on suggestions.

In Configuration control, use the labeled provider and model fields or the JSON editor. JSON must be
an object. Invalid input displays an inline message and disables provider editing until corrected.
Proposals still require schema validation, regression checks and independent signed approval.

## Refreshed walkthrough images

See [Operations](screenshots/01-operations-queue.png), [triage](screenshots/02-triage-workbench.png),
[medical review](screenshots/03-case-after-medical-assessment.png),
[simulated handoff](screenshots/04-gateway-simulated-ack.png),
[audit evidence](screenshots/05-audit-chain-verified.png),
[governed extraction](screenshots/08-governed-extraction.png),
[duplicate review](screenshots/09-duplicate-review.png) and
[mobile workspace](screenshots/10-mobile-workspace.png).
