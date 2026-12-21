# W10 review fixes and verification

**15 December 2026 · Local implementation · W11 cut-over on hold**

Base `c042fc9` on `feat/agentic-pipeline`. These five branches are stacked in the
order below. Review each increment against its predecessor. The last branch
contains all five increments. The target for eventual PRs remains
`feat/agentic-pipeline`. There has been no push, merge or deployment.

**18 December 2026.** Later on 15 December, `task/w10-release-blockers` gained three
commits (`c0e023a`, `5f9eda2`, `e59fd94`) that the branches below do not contain. The
integration candidate `task/w10-integration` combines both lines without rewriting
either: a fast-forward to `e59fd94`, then a merge of `task/w10-delivery-controls`
(CSO decision 35). It goes to `feat/agentic-pipeline` as one PR.

| Order | Local branch | Last code or documentation commit in the increment | Scope |
| --- | --- | --- | --- |
| 1 | `task/w10-release-blockers` | `9a069ae` | All five blockers and clipboard failure handling |
| 2 | `task/w10-review-safety` | `87e42e3` | Status, canary, expiry at the server, wording and citation handling |
| 3 | `task/w10-edit-timeout` | `e2a0825` | Audit line counts and section attribution |
| 4 | `task/w10-spa-followups` | `786f13b` | Expiry, retries, deadlines, editing and partial release |
| 5 | `task/w10-delivery-controls` | `5ecbbb1` before this note | Audit stream recovery, alarms and HTML headers |

## What to check

| Finding | Expected behaviour | Where to check |
| --- | --- | --- |
| 1 | Change a continued dose without changing the GP letter's words. GP approval clears. Existing advice stays readable and needs another check. Saving identical content preserves current approvals. | `test_review.py`, [ADR-013 §6](adr/ADR-013-review-gate.md) |
| 2 | A token copied into prose cannot create a second medicines list or advice block. | `test_release_integrity.py` |
| 3 | A last confirmation or rejection cannot silently finish review over another open change. | `pendingChanges.test.tsx` |
| 4 | A different signed-in subject cannot reuse an open review. Only a checked print action arms the print stylesheet. | `session.test.tsx`, `gate.test.tsx` |
| 5 | Direction controls that can reverse digits must be corrected. Affected fixed text closes review. Ordinary scripts remain usable. | `test_release_integrity.py`, `integrity.test.tsx` |
| 6 | A normal status poll has no document text. The owner can request labelled originals explicitly. Old tabs with already loaded text must be closed. | `test_status.py`, `test_canary.py`, `test_worker.py` |
| 7 | Expiry withholds the response even after a transaction and clears local content across job switches. A late 410 can follow a committed decision. | `test_review.py`, `deadlines.test.tsx` |
| 8–10 | A clinician's override does not claim to come from notes. Malformed or flagged citations cannot expand the displayed evidence. Raw and normalised quote limits agree. Unlocatable quotes are withheld. | `test_review_provenance.py`, `test_review.py` |
| 11–13 | A failed copy warns about old clipboard contents. A new 202 uses the latest press time. A restored marked dose can be checked on the correct row. | `gate.test.tsx`, `recheck1.test.tsx`, `corrections.test.tsx` |
| 14 | A dense comparison cannot create an unbounded browser table. The audit summary handles repeated lines and ignores headings inside protected content. | `drafts.test.ts`, `test_review_accounting.py` |
| 15–17 | Warnings describe the draft. Refusals clear when the relevant advice changes. The 60-entry and 60,000-character boundaries work. Stalled requests time out without resending decisions. | `corrections.test.tsx`, `deadlines.test.tsx`, [screen guide](../ui-spa/README.md) |
| 18–19 | Exhausted batches have a recovery destination and alarms. The same security policy applies to HTML and the API. | `test_ledger_recovery.py`, [ADR-015 and runbook](adr/ADR-015-ledger-recovery.md) |
| 20 | A rejection withholds that document. Warn when the GP letter could be released without the summary and its list. | `corrections.test.tsx` |

## Local evidence

Focused synthetic checks on the combined code passed **4,046 Python tests** with
five reconciliation cases deliberately deselected. **1,199 SPA tests** passed
in 22 files. Counts are for the final combined runs, without adding earlier
reruns. The production build passed with a warning about a JavaScript chunk
over 500 kB. The 18 bundled canary scenarios matched their synthetic inputs.
No complete Python suite, saved batch, scorer, cloud request or browser run
was used for this verification.

These counts were taken on the five increments above, before the three later
blocker commits were combined with them. They are not counts for
`task/w10-integration`. That PR's description gives its own focused runs.

Reproduce from the development checkout with Python 3.13, the existing SPA
dependencies and a local CloudFormation linter. The brace expansions below
work in zsh and Bash.

```sh
env -u REVIEW_FIXTURES_WRITE AWS_EC2_METADATA_DISABLED=true \
  AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null \
  PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  ~/.venvs/discharge-313/bin/python -B -m pytest -p no:cacheprovider -q --tb=short --disable-warnings \
  tests/test_review{,_blocks,_values,_view_fixtures,_render,_template,_messages}.py \
  tests/test_{dispatcher,status,worker,handler_source,meds_wording,pipeline_render,pipeline_assemble,fake_ddb,pipeline_reconcile}.py \
  --deselect tests/test_pipeline_reconcile.py::test_tags_cover_every_gold_tag \
  --deselect tests/test_pipeline_reconcile.py::test_m02_phrases_are_in_the_prompt_and_clear_of_the_scenarios \
  --deselect tests/test_pipeline_reconcile.py::test_gold_built_entries_only_the_generic_continuation_cases_are_marked \
  --deselect tests/test_pipeline_reconcile.py::test_gold_built_entries_score_identically_on_d4_before_and_after \
  --deselect tests/test_pipeline_reconcile.py::test_known_limit_a_drug_written_under_another_name_than_the_notes_is_marked \
  tests/test_release_integrity.py \
  tests/test_canary.py \
  tests/test_review_provenance.py \
  tests/test_pipeline_{validate,safety_net,route}.py \
  tests/test_pipeline_orchestrate.py::test_scrub_rules \
  tests/test_pipeline_orchestrate.py::test_oversized_quotes_with_invalid_line_ids_are_cleared_everywhere \
  tests/test_pipeline_orchestrate.py::test_verify_cite_clears_an_oversized_quote_and_keeps_the_structural_reason \
  tests/test_pipeline_orchestrate.py::test_verify_cite_quote_too_long_path_unchanged \
  tests/test_review_accounting.py \
  tests/test_ledger_recovery.py

~/.venvs/discharge-313/bin/python -B src/canary/build_scenarios.py --check
(cd ui-spa && npm_config_offline=true npm test)
(cd ui-spa && npm_config_offline=true npm run build)
cfn-lint --non-zero-exit-code error infra/template.yaml infra/web-template.yaml
```

Both modified templates passed the error threshold with packaging and redundant
dependency warnings. The three-template CI command also includes
`infra/eval-template.yaml`. The local linter bundled with SAM (1.51.1) reported
E3002 at line 666 on that unchanged file. The original commit reproduced the
same error. [AWS documents the EvaluationWindow property](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-cloudwatch-alarm.html).
Recheck with the CI version. The eval stack was left alone.

One isolated run of `tests/test_review_accounting.py --durations=5` took
0.19 seconds for the 38,000-character alternating-line case and 0.08 seconds
for a review round trip with 50,000 extra blank lines. Use these as regression
examples. The deployed Lambda still needs a timing check.

## Before cut-over

- Review the changed clinical wording and [approval policy](adr/ADR-013-review-gate.md).
  Shina, as CSO, owns the hazard-log reassessment and any safety case addendum.
  The approved WS4 texts remain unchanged.
- The first two branches change the pipeline. The combined `pipeline_version` is
  `932a9705645b960f17329ebac71b59c6b7a20679f6598cfb718ee3ca2f6b65b7`. Codex round 1 on
  PR #34 changes it again, to
  `9f3f35d7fe084424925677372c19f626d53a6d31f48b83c3235c559386195216` (ADR-013), and
  Codex re-check 1 (re-check 3, a contradiction's kind decided on step 2's output) to
  `0112cca0ed270c7fbf8ca2a153221898c1b55d98a10709b6d4ab39e58c5a83db`, and Codex re-check 2
  (finding 5, a `contradiction_kinds` key that is not a map is bad_input) to
  `83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`.
  An earlier WS7 baseline does not apply automatically. The frozen scorer files
  are unchanged. Invalid templates can now render differently.
- Check real account switching, background expiry, clipboard denial, print
  preview and reload after cut-over with synthetic data. The client clock
  matters. Manual copying of visible text and previous exports remain outside
  the release controls.
- Exercise the failure destination, alarm delivery and selective recovery on
  approved isolated resources. The proposal adds a private recovery bucket,
  30-day lifecycle, separate notification key, metrics and alarms. These have
  a cost if deployed. The ledger and recovery bucket share the audit key.
  Confirm a monitored subscriber before relying on alerts.

## What to learn from this

A letter can have exactly the same text after a dose change. Compare the
inputs the clinician approved as well as the document hash. For a timed-out
save, inspect what is recorded before deciding whether any further action is
needed. A missing response cannot tell you whether the transaction committed.
