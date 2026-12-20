# Multilingual duplicate improvements (20 December 2026)

The changes use versioned local terminology and conservative source-based candidate rules. There are
no new dependencies, model services or database columns. The matching threshold remains **0.5** and
its positive weights are unchanged. Human confirmation and case linkage remain separate audited actions.

## Changes

- `local-rules-v4` / `lexicon-v3` recognize six additional event concepts and common multilingual
  paraphrases. Accent/case normalization retains exact source spans. This is a limited matching
  vocabulary, not MedDRA coding. The tinnitus mappings were checked against
  [MedlinePlus](https://medlineplus.gov/ency/article/003043.htm) and its
  [Spanish terminology](https://medlineplus.gov/spanish/ency/article/003043.htm).
- Shared explicit age/sex parsing and contextual patient initials improve minimum-criteria recognition.
  Qualified healthcare reporter descriptions are recognized as source evidence without inventing
  patient or reporter identity tokens. Human reviewers still establish whether identity is sufficient.
- Negated event mentions do not contribute an affirmed event concept. Mixed affirmative/negative
  mentions remain reviewable. Explicit nonclinical enquiries have an absent-event suggestion instead
  of blanket uncertainty. Unknown symptoms remain uncertain. Policy blocks and provider failures
  continue to use the existing conservative fallback.
- `dup-rules-v3` requires a shared affirmed event even for token matches. Explicit year conflicts,
  differing onset episodes without a follow-up statement, and statements about a different patient
  override otherwise high similarity. The SQL retrieval no longer drops candidates older than 2,000
  same-product records. A 2,003-row database regression verifies the older source is retrieved.

## Measured outcomes

The frozen v2 set is unchanged. All 375 records were scored offline. The current precision safeguards
find **60/62** pairs (96.8%), versus 54/62 before this iteration, at **60/60** precision. All 15 tokenless
pairs are recovered. The two misses involve unsupported Portuguese sources. There are zero candidates
among 20 labeled hard negatives, zero safety signals routed to no-signal review (0/320), and all 94
urgent receipt flags are retained. Wilson recall interval is 0.890–0.991; the point estimate exceeds
the target, while the lower confidence bound does not establish 95% recall.

Real ingestion rejects 12 unsupported-language rows into quarantine. The database comparison therefore
has 363 accepted records and 60 eligible positive pairs, with two pairs unavailable because a source
is quarantined. It finds **60/60**, versus **52/60** with previous code. This denominator differs from
all-record offline scoring. Unsupported rows remain retained and reviewable.

| Database-backed measure | Previous code (0f67796) | Final implementation |
|---|---:|---:|
| v2 accepted-record recall | 52/60 | 60/60 |
| v2 accepted-record precision | 52/52 | 60/60 |
| v2 uncertain records | 303/363 | 60/363 |
| v2 patient status accuracy | 54.5% | 98.1% |
| v2 reporter status accuracy | 47.9% | 100% |
| v3 fresh-set recall | 20/20 | 19/20 |
| v3 labeled-pair precision | 20/28 | 19/19 |
| v3 labeled negative candidates | 8/20 | 0/20 |
| v4 fresh-set recall | 12/12 | 12/12 |
| v4 all-pair precision | 12/33 | 12/12 |
| v4 negative candidates | 21/618 | 0/618 |
| v3 / v4 uncertain records | 30/52 / 30/36 | 5/52 / 4/36 |

The v3 miss is an Italian/Spanish tinnitus pair using `acufene` / `acufenos`, outside the current alias
list. Unknown wording stays uncertain. The 95% point target is met on this sample without relaxing
matching requirements. Extending terminology should continue through reviewed, versioned changes.

## Fresh holdout provenance and limitations

Two datasets were written by a separate agent that did not inspect the implementation, previous data
or evaluation results. v3 (52 records, 20 positive and 20 explicit negative pairs) was frozen in commit
`a90a2bd`; v4 (36 records, all 630 pairs labeled) in `ab4c905`, before their respective evaluations.
Narratives, labels and manifest hashes were never modified after freezing. v3 supplied textual receipt
references; the database harness wraps those references in the required envelope object without changing
narrative text, dates or labels. v2 and v4 use their native envelopes.

Fresh first-run evidence exposed genuine defects. Before the conflict safeguards, v3 had 20 true
positives and 7 labeled false positives (74.1% labeled precision). The untouched v4 first run had
8/12 recall and three false positives (8/11 precision). These results are retained in
`holdout-v4-first-run.json` and this development history. v4 exposed unrecognized paraphrases, a German
postposed denial and an explicit different-patient statement. The final numbers above are **post-hoc
reruns after fixes informed by those findings**. They must not be presented as untouched independent
clinical validation. Separate authorship by another AI agent does not provide clinical independence.

v3 labels specify unlisted pairs as unspecified. Its final 19 predictions are all labeled positives;
no unlabeled predictions remain. The baseline additionally generated 22 unlabeled predictions, whose
correctness is not assumed. v4 labels all unordered pairs and includes observationally indistinguishable
anonymous reports, for which matching correctly abstains.

## Provider comparison

The same bounded 11-record synthetic comparison was run through the existing Bedrock path and revised
rules. Nova Micro had 11 responses, with two evidence-rejection outcomes and median call latency 1.63 s.
Combined model/rules output had reporter status correct on 8/11 and queue correct on 8/11, versus 11/11
and 9/11 with rules alone. Other measured criterion counts tied. Therefore this iteration keeps
local normalization as the preferred path. No report is silently sent to a model. The 11 Bedrock calls
were limited to 1,200 output tokens each, with no retry. Keys remain worker-only and uncommitted.

Ollama's prior measured comparison had five successful CPU responses before its server exited, six
fallbacks and lower combined criterion accuracy. It was not rerun or selected for deployment in this
iteration because there is no demonstrated benefit over the revised rules. Both integrations and
privacy gates remain covered by regression tests.

## Reproduce without touching application data

Use the existing disposable `soh_test` database only. Do not run multiple pytest commands concurrently.

```powershell
docker compose --profile test run -T --rm --no-deps -e SOH_DUP_REPORT_DIR=/reports -v ./docs/evaluation/terminology-v3:/reports tests pytest --tb=short --show-capture=no
docker compose --profile test run -T --rm --no-deps -e PYTHONPATH=/app -e SOH_EVAL_OUT=/docs/evaluation/terminology-v3 -v ./scripts:/scripts:ro -v ./docs:/docs tests python /scripts/heldout/evaluate_heldout_v2.py
```

The database tests drive upload, worker extraction, persisted match features, SQL candidate generation,
manual confirmation and audit evidence. They compare persisted candidates with scoring on the accepted
records, assert no automatic case creation and exercise the retrieval-cap regression. Previous-code
reports under `baseline/` use an export of commit 0f67796 mounted into a test container, with
`SOH_DUP_BASELINE=1` to permit measurement of the known lower baseline. Neither application nor capstone
containers were restarted, rebuilt or reseeded. No active configuration or application data was changed.

For eventual rollout, propose the new rules metadata through governed configuration, review candidate
behavior, and use the existing audited extraction-rerun workflow where needed. Existing candidate
scores, human decisions and historic extraction runs are not silently rewritten by this commit.

## Validation

The final full backend suite passed **128 tests**; the production frontend build also passed. Tests
include provider privacy/fallback, source evidence, audit, human decisions and reporting-clock integrity.
The database evaluation checks frozen manifest hashes. Browser journeys were not run against either
preserved application database. One existing third-party Starlette/httpx deprecation warning remains.
