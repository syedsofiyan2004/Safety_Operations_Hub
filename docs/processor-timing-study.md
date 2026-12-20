# Manual-versus-assisted processor timing study

The study uses 30 distinct, synthetic reports from frozen heldout-v2. The intake file is
`data/synthetic/timing-study/intake.jsonl`. It contains one record per combination of five
supported languages and six scenarios (complete, missing product, missing patient, no event,
vague event and negated event), shuffled using seed 20261220. Linked duplicate groups and
instruction-like reports are excluded. The existing frozen labels are the facilitator's answer key.

## Prepare an independent study instance

Use the pinned version verified in rehearsal. From the repository root:

```powershell
python scripts/demo/prepare_capstone.py --init --instance study
$env:SOH_RELEASE_BACKEND='safety-ops-hub-backend:capstone-1a558c0'
$env:SOH_RELEASE_FRONTEND='safety-ops-hub-frontend:enterprise-readiness'
docker compose -p soh-study --env-file .local/study/compose.env -f docker-compose.yml -f docker-compose.demo.yml -f docker-compose.release.yml up -d --no-build --pull never
```

The dedicated study instance is prepared at http://127.0.0.1:8083 with the verified enterprise-readiness frontend. Final acceptance rechecked the zero-session baseline ([evidence](evaluation/final-acceptance/study-readiness.json)). Batch 1 already contains all 30
accepted, extracted records, with no quarantines and zero completed or running timing sessions.
For a newly provisioned study instance, upload the file once using `envelope_jsonl`, wait for all
30 records to reconcile and finish extraction, and confirm both completed counts are zero. Accounts are in `.local/study/demo-credentials.txt`. Use distinct processor
accounts, and keep the existing labels and extraction suggestions out of the participant's preparation.
The study must use this dedicated project rather than the demonstration or automated rehearsal data.

## Conduct and score

- Invite actual processors who have not reviewed the selected records. Explain the task, record
  participant pseudonym, language capability and prior application experience, and provide equal
  familiarization using separate practice records before the study.
- Have each processor use **Start next timed task** from Operations. The server selects an unseen
  item and balances arm assignment within each processor. Manual mode hides extraction suggestions;
  assisted mode shows them. Do not pre-open the workbench, select the arm or look at the answer key.
- Follow normal source verification and disposition. Stop timing by submitting the disposition. If
  interrupted or technically blocked, abandon with the real reason. Do not complete automated sessions.
- Aim for 30 completed tasks across at least two processors, with at least 10 per arm. Schedule tasks
  in comparable conditions, ask processors to use supported languages they can read, and record
  interruptions and any deviation. If needed, prepare additional unseen synthetic tasks before
  recruiting more participants. Do not recycle timed items or modify their data.
- Review the inspection pack's `task_timings.csv`, `kpi_metrics.json`, audit/signature registers and
  source records. Independently compare each actual disposition and criteria against the frozen labels,
  report safety misses and disagreement by arm and retain corrections. Record completion, abandonment,
  language and scenario distribution. Compare wall times and foreground times separately, since the
  product switches to foreground time only when both arms have sufficient active measurements.
- The existing KPI reports median reduction and a bootstrap 95% interval when each arm contains at
  least 10 completed sessions. The 40% target requires its lower confidence bound to reach 40%.
  The small sample and individual processor and task effects limit generalization. Report results with
  denominators, quality findings and deviations; avoid claiming production efficiency from this pilot.

## Status and result capture

No human processor has completed this study. Record actual study date, participants, counts,
median times, interval, quality review and conclusion after participation. The existing product
reports `insufficient_sample`, with null reduction and null target status until there is sufficient
completed evidence. Automated browser abandonment checks are excluded from completed samples.
