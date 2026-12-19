# W10 integration candidate (PR #34): PR 1's test and push-check records

Moved here from PR #34's description, word for word, on 19 Dec 2026 (decision 47): the description had
reached 64,266 of GitHub's 65,536 characters. They record PR 1 of the integration candidate, before Codex
round 1, at `a18b36c` and `eaadfa1`. The later rounds' records stay in the description.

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
