# W10 integration candidate (PR #34): PR 1's test and push-check records

Moved here from PR #34's description, word for word, on 19 Dec 2026 (decision 47): the description had
reached 64,266 of GitHub's 65,536 characters. The first two sections record PR 1 of the integration
candidate, before Codex round 1, at `a18b36c` and `eaadfa1`. The next three record Codex round 1 and
decision 45's items, at `207bcd6` and `114767c`: they moved too, so that the description, with Codex
re-check 1 added, stays under 60,000 characters. The last two, Codex round 1's "What the plan said and
what was built" and "The CI failure: ruled, option A (decision 44)", moved the same day (decision 49), so
that the description stays under 60,000 characters with decision 49's records added. The findings of
every round, and re-check 1's own records, stay in the description.

### Before Codex round 1 (PR 1, at a18b36c)

All runs are local, on invented data, at a18b36c. eaadfa1 changes only ADR text.

**Python.** P2's focused set from docs/W10-REVIEW-FIXES.md (its exact command, five reconciliation tests deselected as there), plus tests/test_w10_a9_checks.py:
`4058 passed, 5 deselected`.
P2 recorded 4,046 on its own line; the 12 new A9 tests account for the difference.

**The 12 server tests of the 16 Dec rerun**, by name:
`PYTHONDONTWRITEBYTECODE=1 ~/.venvs/discharge-313/bin/python -m pytest -p no:cacheprovider -q tests/test_review.py -k 'a_stale_revision_or_hash_is_refused or the_last_document_decision_flips_the_row_in_the_same_transaction or a_rejected_document_is_never_released_and_all_rejected_does_not_flip or after_all_rejected_a_document_can_be_decided_again_and_then_it_flips or after_the_flip_every_decision_is_refused or medicines_change_holds_nonempty_advice_but_keeps_its_text or dose_typed_into_part_b'`
`12 passed, 1192 deselected` (12 passed at e59fd94).

**The interface set of the 16 Dec rerun:**
`npm test -- src/review/pendingChanges.test.tsx src/review/finalNavigation.test.tsx src/review/drafts.test.ts`
`87 passed (87)`.
- It was 85 at e59fd94. P2 adds two lostEdits tests to drafts.test.ts.
- Two tests changed (decision 36): finalNavigation.test.tsx "an unchanged read after a lost final reply stays read-only, remounted = false" and "…, remounted = true". On the merge commit both failed, because they clicked a tab the combined code keeps disabled.

**The six P2 expiry release tests:**
`npx vitest run src/review/gate.test.tsx -t "at expiry cannot start|expires during the identity check"`
`6 passed | 58 skipped`.

**Every SPA test file** (24 files, listed by `git ls-files`): `1222 passed (1222)`.

**Builds and checks:**
- `npx tsc --noEmit` passed.
- `npm run build` passed, with the same >500 kB chunk warning P2 recorded.
- `python src/canary/build_scenarios.py --check`: current (18 scenarios).
- pipeline_version from the checkout: 932a9705…b65b7.

**Red first.**
- combined.test.tsx "a final decision answered 410 ends the job; a returning screen neither waits nor reads" failed on the merge commit 86d865d (2 review GETs, expected 1) and passes after I1.
- The other five combined tests passed on 86d865d: they pin behaviour that was already right. The mutations below are their evidence.

**Mutation checks.** Scratch scripts, not in the repository. Each runs the unmodified files first as a control and restores the source.
- I1, on combined, finalNavigation, pendingChanges and drafts (control 93 passed):
  - M1, discard() before the final-decision release: killed (5 finalNavigation tests);
  - M2, a waiting screen ignores the 410 signal: killed;
  - M3, release never signals a 410: killed;
  - M4, tabs disabled only by a waiting dialog: killed (3 tests);
  - M5, a failed replacement may weaken a hold: killed (2 tests);
  - M6, no life or request re-check after the wait: **survived**, because P2's checkOpen in getReview stops the read on its own;
  - M7, a timed-out decision not set aside as submitted: killed (4 tests).
- I4, on tests/test_w10_a9_checks.py (control 12 passed): all killed. They are:
  - P1, resus not a required block of A (also confirmed against the resus test alone);
  - P2, translation header not required in C;
  - P3, pinned line not required in C;
  - P4, the re-render alters the resus wording;
  - P5, the ledger skips REV# items;
  - P6, the stream mapping filters records;
  - P7, a rejected summary withholds every document.

**Not run here:**
- the full Python suite (some tests read folders this session cannot);
- cfn-lint 1.61.0 (~/venv-cfnlint), run by Claude in Cowork on `git show` copies of the three templates at eaadfa1 with --non-zero-exit-code error: exit 0; 6 W3002 and 6 W3005 warnings, the same as at c042fc9.
- a real browser, AWS or Bedrock.

These run in CI and on Shina's machine.

### Checks before the push at eaadfa1 (PR 1)

1. `git rev-parse --verify -q 'feat/agentic-pipeline^{commit}'` printed c042fc9464b256981a43e9e861e09aca6b7bbdbb.
2. `git diff --name-only feat/agentic-pipeline..HEAD -- <the files below>` printed exactly these 73 files:
   CLAUDE.md, README.md, docs/W10-REVIEW-FIXES.md, docs/adr/ADR-013-review-gate.md, docs/adr/ADR-015-ledger-recovery.md, docs/adr/README.md, infra/template.yaml, infra/web-template.yaml, src/canary/app.py, src/generate/README.md, src/generate/pipeline/assemble.py, src/generate/pipeline/orchestrate.py, src/generate/pipeline/render.py, src/generate/pipeline/route.py, src/generate/pipeline/safety_net.py, src/generate/pipeline/validate.py, src/generate/review_app.py, src/generate/review_render.py, src/ledger/app.py, src/status/app.py, tests/conftest.py, tests/test_canary.py, tests/test_handler_source.py, tests/test_ledger_recovery.py, tests/test_release_integrity.py, tests/test_review.py, tests/test_review_accounting.py, tests/test_review_blocks.py, tests/test_review_messages.py, tests/test_review_provenance.py, tests/test_review_render.py, tests/test_review_values.py, tests/test_status.py, tests/test_w10_a9_checks.py, tests/test_worker.py, ui-spa/README.md, ui-spa/src/App.tsx, ui-spa/src/amplify-config.ts, ui-spa/src/api.ts, ui-spa/src/components/GenerateForm.tsx, ui-spa/src/components/JobStatus.tsx, ui-spa/src/components/generate.test.tsx, ui-spa/src/deadline.ts, ui-spa/src/deadlines.test.tsx, ui-spa/src/review/AdviceUnit.tsx, ui-spa/src/review/DocumentPanel.tsx, ui-spa/src/review/MedicinesUnit.tsx, ui-spa/src/review/ReviewScreen.tsx, ui-spa/src/review/UnsentText.tsx, ui-spa/src/review/codex1.test.tsx, ui-spa/src/review/combined.test.tsx, ui-spa/src/review/corrections.test.tsx, ui-spa/src/review/drafts.test.ts, ui-spa/src/review/drafts.ts, ui-spa/src/review/finalNavigation.test.tsx, ui-spa/src/review/gate.test.tsx, ui-spa/src/review/hidden.ts, ui-spa/src/review/integrity.test.tsx, ui-spa/src/review/messages.json, ui-spa/src/review/pendingChanges.test.tsx, ui-spa/src/review/recheck1.test.tsx, ui-spa/src/review/recheck2.test.tsx, ui-spa/src/review/release.ts, ui-spa/src/review/review.test.tsx, ui-spa/src/review/text.ts, ui-spa/src/review/types.ts, ui-spa/src/review/validate.ts, ui-spa/src/review/values.test.tsx, ui-spa/src/session.test.tsx, ui-spa/src/session.tsx, ui-spa/src/test/harness.tsx, ui-spa/src/test/session.ts, ui-spa/src/test/setup.ts.
3. `git diff --quiet feat/agentic-pipeline..HEAD -- . ':(exclude)<each of the 73>'` exited 0.

Also checked:
- **The alarm block** (AlertsKey, AlertsTopic, AlertsTopicPolicy, from the "As in the eval stack (ADR-011)" comment to AlertsEmailSubscription) is byte-identical:
  - origin/main, lines 1609–1662: sha256 6576551ef5e249d49706b3d30e0ba32661e0d5b01adbb04aafda5be930aa4cdb. The same hash at 50ea301 and at 2bd7a7c.
  - this branch, lines 1951–2004: sha256 6576551ef5e249d49706b3d30e0ba32661e0d5b01adbb04aafda5be930aa4cdb.
- **No skip marker** in any commit message from c042fc9 to HEAD.
- **docs/WS4-RELEASE-LOG.md and docs/WS4-CSO-DECISION-LOG.md** are not on the branch.
- **Unchanged since c042fc9:** the six scorer files, the R1 paths, docs/WS4-HAZARD-LOG.md and docs/WS4-SAFETY-CASE.md.
- `git diff --check feat/agentic-pipeline..HEAD -- src tests ui-spa docs/adr` is clean.
- **Synthetic-data scan** of everything the push publishes, at eaadfa1: the added lines of the 73 files (4,512, counted in that session by a scratch script, not reproducible from the repository), and all 23 commit messages after c042fc9, including the merge 86d865d's.
  - The first run was at a18b36c, before eaadfa1 was committed. It read 22 messages, the merge's among them, because its `git log` had no `--no-merges`. It did not read eaadfa1's message or its four changed ADR lines, so the scan was run again at eaadfa1.
  - Searched for NHS-number, postcode, email, phone, titled-name, date-of-birth and record-number patterns, and hospital or ward names.
  - Hits, all false positives and the same in both runs: an epoch timestamp in a TTL test, two pytest decorators and the noreply co-author line.
  - The test data are invented, as each fixture file says. A pattern scan cannot prove absence; nothing else was found.

### Decision 45's items (at 114767c)

Decision 45's commits change the SPA, two test files (tests/test_review_messages.py and tests/test_review_provenance.py) and two docs. They change no server or pipeline source, so the run at 207bcd6 below stands for that source, and pipeline_version is unchanged.

**Python, the focused set.** Every test file was searched for each path these commits change: messages.json, ADR-013, ui-spa/README.md and the two test files. The search found 13 test files, plus tests/test_review_view_fixtures.py, which builds from messages.json through tests/build_review_views.py.
- The 14 files: test_dispatcher, test_handler_source, test_meds_wording_scorer, test_pipeline_assemble, test_pipeline_render, test_review, test_review_blocks, test_review_messages, test_review_provenance, test_review_render, test_review_template, test_review_values, test_review_view_fixtures and test_status (the first 13 name ADR-013 or messages.json).
- None reads a protected folder: one docstring names them.
- They ran in the working tree, in alphabetical order: `3524 passed in 38.28s`.
- The view's shape did not change: the fixtures build the same.

**The SPA, at 114767c:**
- `npm test`: 26 files, `1256 passed (1256)`.
- `npx tsc --noEmit`: passed.
- `npm run build`: passed, with the same chunk warning.

**Mutations** (a scratch script, in a git-archive copy of ui-spa at 114767c with node_modules linked in, each after a passing unmutated control): all 5 caught.
- I1, the not-found sentence never shown (MedicinesUnit.tsx).
- I2, a refusal asks for a fresh decision only when its screen has gone (ReviewScreen.tsx).
- I2, the Dismiss control beside a refusal sentence is an alert too (DocumentPanel.tsx).
- I3, H5 not shown (DocumentPanel.tsx).
- I3, the advice left out of the rule again (drafts.ts).

### Codex round 1 (at 207bcd6)

All runs are local and use invented data only. Each finding's red commit has its counts in its commit message, measured on that commit (also given under "Codex round 1" above).

**Python, the focused set.** This round took the set the way the rule says (5 Dec 2026): every file in tests/*.py was searched for each changed path. The search found 77 files.

- **How they ran.** 76 files, in alphabetical order, in a git-archive export of 207bcd6. The export held none of evals/runs, evals/calibration or docs/_local:
  `PYTHONDONTWRITEBYTECODE=1 AWS_EC2_METADATA_DISABLED=true AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null ~/.venvs/discharge-313/bin/python -m pytest -p no:cacheprovider -q -rfEs --tb=line <the 76 files>`
- **Result.** `13 failed, 9404 passed, 177 skipped in 1025.79s` (caffeinated, in the foreground of a background job).
  - All 13 failures are FileNotFoundError on a saved batch file under evals/runs/, which the export does not hold: `test_pipeline_orchestrate.py::test_regeneration_without_rerunning_8a_is_clinical_stale`, `test_score_meds.py::test_real_v1_outputs` (8 cases) and `test_score_safety_net.py::test_real_v07_outputs` (4 cases).
  - Those 13 did not run here. Neither did the 177 skipped, which skip themselves when that folder is absent. CI runs them.
- **Left out:** `tests/test_eval_checks.py`. It matched the search, but it hangs in a locked session (the earlier sessions' record).
- **The 76 files, and why each is in the set:** `test_calibrate_verifier.py` (src/canary/app.py); `test_canary.py` (src/canary/app.py, changed by this PR); `test_cold_eval.py` (src/canary/app.py); `test_eval_scripts.py` (docs/WS7-ENTRYPOINT.md, infra/template.yaml); `test_eval_template.py` (docs/adr/*, infra/template.yaml, infra/web-template.yaml); `test_fake_ddb.py` (pipeline); `test_gate_one_copy.py` (pipeline); `test_gold.py` (pipeline); `test_handler_source.py` (review, changed by this PR); `test_haz03_check.py` (pipeline); `test_ledger_recovery.py` (infra/template.yaml, infra/web-template.yaml, ledger, changed by this PR); `test_make_blind_sheets.py` (pipeline); `test_make_compose_sheets.py` (evals/run_pipeline_eval.py); `test_make_patient_sheets.py` (evals/run_pipeline_eval.py, pipeline); `test_meds_wording.py` (pipeline, review); `test_meds_wording_scorer.py` (pipeline); `test_pipeline_assemble.py` (pipeline, changed by this PR); `test_pipeline_compose.py` (src/canary/app.py, pipeline); `test_pipeline_compose_patient.py` (src/canary/app.py, pipeline); `test_pipeline_guard.py` (src/canary/app.py); `test_pipeline_meaning.py` (src/canary/app.py); `test_pipeline_orchestrate.py` (evals/run_pipeline_eval.py, pipeline, changed by this PR); `test_pipeline_reconcile.py` (src/canary/app.py, pipeline, changed by this PR); `test_pipeline_render.py` (pipeline, review); `test_pipeline_render_patient.py` (pipeline, ledger); `test_pipeline_retrieve.py` (src/canary/app.py); `test_pipeline_route.py` (src/canary/app.py, pipeline); `test_pipeline_safety_net.py` (src/canary/app.py, pipeline); `test_pipeline_validate.py` (src/canary/app.py, pipeline); `test_pipeline_verify_patient.py` (src/canary/app.py, pipeline); `test_pipeline_view.py` (pipeline); `test_r1_check_cases.py` (ledger); `test_r1_freeze.py` (pipeline); `test_r1_go_stop.py` (pipeline, ledger); `test_r1_kf19_report.py` (ledger); `test_r1_locate_cases.py` (ledger); `test_r1_rulings_store.py` (pipeline); `test_release_integrity.py` (pipeline, review, changed by this PR); `test_render_coverage.py` (pipeline); `test_render_offline.py` (pipeline); `test_render_tables_approved.py` (ledger); `test_replay_orchestrate.py` (pipeline); `test_rerun_5b_offline.py` (pipeline); `test_review.py` (pipeline, review, status, changed by this PR); `test_review_accounting.py` (pipeline, review, changed by this PR); `test_review_blocks.py` (pipeline, review, changed by this PR); `test_review_messages.py` (pipeline, review, messages.json, fixtures, changed by this PR); `test_review_provenance.py` (pipeline, review, changed by this PR); `test_review_render.py` (pipeline, review, changed by this PR); `test_review_template.py` (infra/template.yaml, infra/web-template.yaml, pipeline, review, ledger); `test_review_values.py` (docs/adr/*, src/canary/app.py, src/generate/README.md, pipeline, review, messages.json, fixtures, changed by this PR); `test_review_view_fixtures.py` (pipeline, review, fixtures); `test_run_judge.py` (src/canary/app.py); `test_run_pipeline_eval.py` (evals/run_pipeline_eval.py, pipeline); `test_safety_net_gate.py` (pipeline); `test_score_meds.py` (pipeline); `test_score_patient.py` (pipeline); `test_score_safety_net.py` (pipeline); `test_score_step2_advice.py` (pipeline); `test_scorer_w4_baseline.py` (pipeline); `test_status.py` (pipeline, review, status, changed by this PR); `test_template_trace.py` (infra/template.yaml, pipeline); `test_trace_meta_deadline.py` (pipeline); `test_trace_store.py` (pipeline); `test_w10_a9_checks.py` (pipeline, review, ledger, changed by this PR); `test_worked_example.py` (src/generate/README.md, pipeline, changed by this PR); `test_worker.py` (evals/run_pipeline_eval.py, infra/template.yaml, pipeline, status, changed by this PR); `test_ws7_client.py` (evals/run_pipeline_eval.py, src/canary/app.py); `test_ws7_compare.py` (pipeline); `test_ws7_entry.py` (evals/run_pipeline_eval.py, src/canary/app.py, pipeline, ledger); `test_ws7_ledger.py` (evals/run_pipeline_eval.py, src/canary/app.py, ledger); `test_ws7_manifest.py` (src/canary/app.py, pipeline, ledger); `test_ws7_publish.py` (ledger); `test_ws7_reserve.py` (evals/run_pipeline_eval.py, pipeline, ledger, changed by this PR); `test_ws7_store.py` (ledger); `test_ws7_summary.py` (evals/run_pipeline_eval.py, src/canary/app.py, pipeline, ledger).
- **The five reconciliation tests P2's set deselected** read only evals/gold and evals/scenarios. They ran here: 5 passed.

**The worked-example test**, run alone in a git-archive export: 2 passed. The file's other 95 tests need the saved batch, which the export does not hold, and did not run there.

**The SPA, at 207bcd6:**
- `npm test`: 26 files, `1246 passed (1246)`.
- `npx tsc --noEmit`: passed.
- `npm run build`: passed, with the same >500 kB chunk warning.

**Fixtures.** Written again from the review function after findings 6 and 10 (`REVIEW_FIXTURES_WRITE=1 ... tests/test_review_view_fixtures.py`). At the head that file builds them the same: it passed in the focused set.

**Other checks:**
- `python src/canary/build_scenarios.py --check`: current (18 scenarios).
- `git diff --check c042fc9..HEAD` over src, tests, ui-spa, docs, evals/*.py, infra and CLAUDE.md: clean.
- cfn-lint 1.61.0 (~/venv-cfnlint, run by Claude Code at b4a7631 on the three templates, `--non-zero-exit-code error`): exit 0, six W3002 and six W3005, the same as at c042fc9 (run on `git show` copies).
- pipeline_version, computed from the checkout at c195523 and unchanged since: `9f3f35d7fe084424925677372c19f626d53a6d31f48b83c3235c559386195216`.

**Mutation checks.**
- How they ran: a scratch script (not in the repository), one mutation at a time, in a git-archive export of 207bcd6 holding none of the three protected folders, with ui-spa/node_modules linked in.
- Each mutation's replaced text occurs exactly once. The named test runs unmutated first as a control, and must pass. The file is restored from the bytes read before, and its sha256 is checked. "Caught" means the named test failed, by its exit status.
- One mutation (finding 9) was checked by hand: it fails on the assertion (two review reads, one expected).
  - F4: no second ttl check (src/status/app.py): caught.
  - CI: orchestrate keeps its own quote bound (src/generate/pipeline/orchestrate.py): caught.
  - CI: the line-id pattern back to \d (src/generate/pipeline/validate.py): caught.
  - F6: a quote shown whether or not its citation verified (src/generate/review_app.py): caught.
  - F6: a line out of range not left out (src/generate/review_app.py): caught.
  - F10: the duplicate check never worked out again (src/generate/review_app.py): caught.
  - F5: the earlier medication warnings not kept (src/generate/review_render.py): caught.
  - F2: the stored kinds ignored (src/generate/pipeline/assemble.py): caught.
  - F2: classified on the quotes that may leave only (src/generate/pipeline/assemble.py): caught.
  - F3: a citation to a flagged line verifies (src/generate/pipeline/reconcile.py): caught.
  - F3: 5a runs without step 1's flags (src/generate/pipeline/reconcile.py): caught.
  - F7: typed text compared to the letter (ui-spa/src/review/drafts.ts): caught.
  - F8: a copy failure kept by the panel only (ui-spa/src/review/DocumentPanel.tsx): caught.
  - F9: the read checks the expiry only (ui-spa/src/review/ReviewScreen.tsx): caught.
  - F1: an unanswered decision holds nothing (ui-spa/src/review/drafts.ts): caught.
  - F1: a 201 does not clear the hold (ui-spa/src/review/ReviewScreen.tsx): caught.
  - F1: a newer view does not settle an unknown outcome (ui-spa/src/review/ReviewScreen.tsx): caught.
  - F1: a refusal heard by a screen that has gone asks for nothing (ui-spa/src/review/ReviewScreen.tsx): caught.
- Finding 11 has no mutation: it changes documentation only, and no test pins the Description string.

**Synthetic-data scan of round 1.** The scan covered round 1's added lines in src, tests, ui-spa, infra, docs, evals/*.py and CLAUDE.md, and its 25 commit messages. It searched for NHS-number, postcode, email, phone, titled-name, date-of-birth, record-number and hospital or ward patterns. Every hit was a false positive: an epoch ttl in a test, pytest decorators and the co-author line. The data are invented (medicines such as "plorbitide", markers such as "OVERRIDE_DOSE_QQ"). A pattern scan cannot prove absence.

**Not run here:** the full Python suite, the 13 tests and 177 skips above, `tests/test_eval_checks.py`, a real browser, AWS and Bedrock. They run in CI and on Shina's machine.

### Checks before the push (CLAUDE.md (h)), at 114767c

The PR's files are written out in full in the commands (zsh does not split a variable).

1. `git rev-parse --verify -q 'feat/agentic-pipeline^{commit}'` printed c042fc9464b256981a43e9e861e09aca6b7bbdbb (exit 0).
2. `git diff --name-only feat/agentic-pipeline..HEAD -- <the 86 files>` printed exactly these 86 files (exit 0): CLAUDE.md, README.md, docs/W10-REVIEW-FIXES.md, docs/WS7-ENTRYPOINT.md, docs/adr/ADR-011-ws7-scheduled-eval.md, docs/adr/ADR-013-review-gate.md, docs/adr/ADR-015-ledger-recovery.md, docs/adr/README.md, evals/run_pipeline_eval.py, infra/template.yaml, infra/web-template.yaml, src/canary/app.py, src/generate/README.md, src/generate/pipeline/assemble.py, src/generate/pipeline/orchestrate.py, src/generate/pipeline/reconcile.py, src/generate/pipeline/render.py, src/generate/pipeline/route.py, src/generate/pipeline/safety_net.py, src/generate/pipeline/validate.py, src/generate/review_app.py, src/generate/review_render.py, src/ledger/app.py, src/status/app.py, tests/conftest.py, tests/test_canary.py, tests/test_handler_source.py, tests/test_ledger_recovery.py, tests/test_pipeline_assemble.py, tests/test_pipeline_orchestrate.py, tests/test_pipeline_reconcile.py, tests/test_release_integrity.py, tests/test_review.py, tests/test_review_accounting.py, tests/test_review_blocks.py, tests/test_review_messages.py, tests/test_review_provenance.py, tests/test_review_render.py, tests/test_review_values.py, tests/test_status.py, tests/test_w10_a9_checks.py, tests/test_worked_example.py, tests/test_worker.py, tests/test_ws7_reserve.py, ui-spa/README.md, ui-spa/src/App.tsx, ui-spa/src/amplify-config.ts, ui-spa/src/api.ts, ui-spa/src/components/GenerateForm.tsx, ui-spa/src/components/JobStatus.tsx, ui-spa/src/components/generate.test.tsx, ui-spa/src/deadline.ts, ui-spa/src/deadlines.test.tsx, ui-spa/src/review/AdviceUnit.tsx, ui-spa/src/review/DocumentPanel.tsx, ui-spa/src/review/MedicinesUnit.tsx, ui-spa/src/review/ReviewScreen.tsx, ui-spa/src/review/UnsentText.tsx, ui-spa/src/review/codex1.test.tsx, ui-spa/src/review/codexPr34.test.tsx, ui-spa/src/review/combined.test.tsx, ui-spa/src/review/corrections.test.tsx, ui-spa/src/review/drafts.test.ts, ui-spa/src/review/drafts.ts, ui-spa/src/review/finalNavigation.test.tsx, ui-spa/src/review/gate.test.tsx, ui-spa/src/review/hidden.ts, ui-spa/src/review/integrity.test.tsx, ui-spa/src/review/messages.json, ui-spa/src/review/pendingChanges.test.tsx, ui-spa/src/review/recheck1.test.tsx, ui-spa/src/review/recheck2.test.tsx, ui-spa/src/review/release.ts, ui-spa/src/review/review.test.tsx, ui-spa/src/review/text.test.ts, ui-spa/src/review/text.ts, ui-spa/src/review/types.ts, ui-spa/src/review/unanswered.test.tsx, ui-spa/src/review/validate.ts, ui-spa/src/review/values.test.tsx, ui-spa/src/session.test.tsx, ui-spa/src/session.tsx, ui-spa/src/test/fixtures/review-views.json, ui-spa/src/test/harness.tsx, ui-spa/src/test/session.ts, ui-spa/src/test/setup.ts.
3. `git diff --quiet feat/agentic-pipeline..HEAD -- . ':(exclude)<each of the 86>'` exited 0 and printed nothing.

Also checked:
- No commit message from c042fc9 to HEAD contains "skip" or "no ci" in any case: `git log --format=%B feat/agentic-pipeline..HEAD | grep -i -c -E 'skip|no ci'` printed 0.
- The six scorer files, the R1 paths, docs/WS4-HAZARD-LOG.md and docs/WS4-SAFETY-CASE.md are unchanged since c042fc9, and docs/WS4-RELEASE-LOG.md and docs/WS4-CSO-DECISION-LOG.md are not on the branch: `git diff --name-only c042fc9..HEAD -- <those paths, written out>` printed nothing.
- `git diff --check` over the PR's text files is clean (How it was tested).

### What the plan said and what was built

- **Finding 1.** The plan said the record would replace `inFlight` and `finishing`. It sits beside them instead: `finishing` keeps the lock for a final decision, and `inFlight` keeps typed text to set aside on return.
- **Finding 2.** The plan said the worker would store the fact ids of the rows classified flagged. It stores the kind of every row, which also keeps the resuscitation rule's decision.
  - Units without it are a `rerender_mismatch`, not `render_failed` as planned.
  - Its test is in tests/test_review_provenance.py, not a new file.
- **Ruled as built (decision 45, item 4).**
  - F6a is used only for `quote_not_found`, and "(no quote kept)" for every other citation that can be placed but did not verify.
  - The clipboard warning shows with every released document of the generation until a copy works.
  - The one line in evals/run_pipeline_eval.py.
  - The existing tests changed this round, as listed under each finding.
  - Finding 10's first-of-two was in the plan.

### The CI failure: ruled, option A (decision 44)

- **The failing assertion.** `tests/test_worked_example.py::test_frozen_rules_match_the_current_producer` failed at line 639: `validate._LINE_ID` is now `^L[0-9]{3}$`, and the frozen rule is `^L\d{3}$`. Behind it, line 648 fails too: orchestrate no longer has its own `QUOTE_MAX_CHARS`. Every other assertion holds.
- **The commit.** Both differences come from c418253 (the P2 line).
- **What the checker says should happen.** evals/check_worked_example.py says a difference fails the test and prompts a review, and the frozen rules are never updated automatically.
- **Options given.**
  - A: record the reviewed differences in the test;
  - B: put the old pattern text back in the producer;
  - C: a new worked example, which needs Bedrock spend and the author's yes;
  - D: mark the test as an expected failure.
- **The ruling: A (7957f4b).**
  - The test records the two differences by name, dated 18 Dec 2026 (decision 44), and pins each exactly as it now is. Every other comparison stays strict.
  - The frozen rules and RULES_PIPELINE_VERSION do not change: the committed worked example still shows the rules of its own pipeline (d3df2826…).
  - Option C waits for the pipeline baseline batch after the last W10 pipeline PR, as one spend decision.
- **Results.** In a git-archive export: 2 passed. The file's other 95 tests need the saved batch, which the export does not hold, and did not run there; CI runs them.
