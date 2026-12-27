# WS4 — Release and Patch Log

**AI Discharge Summary Assistant**
Started **1 December 2026** · Author: Shina Oguntoye · drafted by Claude (Cowork) from the evidence in §4
Produced under **DCB0129 v4.2** as the **Manufacturer**: the release and patch audit trail that
`WS4-SAFETY-CASE.md` §10.3 records as owed under **§7.3.4**.

| Field | Value |
|---|---|
| Health IT System | AI Discharge Summary Assistant |
| What this log covers | **Every deploy to the live stack `discharge-audit` (eu-west-2), by CI or by hand: one row each**, a redeploy of unchanged code included. Development stacks (`discharge-eph-*`, `discharge-eval`) are not released configurations (`WS4-HAZARD-LOG.md` v1.4, header) and are not listed |
| Baseline | The configuration approved with `WS4-HAZARD-LOG.md` and `WS4-SAFETY-CASE.md` **v1.4** (CSO, 27 Sep 2026): commit `3186da4`, stack `UPDATE_COMPLETE` 27 Sep 2026 06:57 UTC. Row 1 |
| Non-conformances | **§7.3.4 stays open.** This log starts the audit trail; whether it closes the non-conformance is the **CSO's decision at the v2.0 re-issue (W11 cut-over)**. §7.3.3 (a safety case report for any modification that changes clinical risk) also stays open |
| Rules | Set by Shina (author/CSO), 30 Nov 2026: §1 |
| Last checked against the CI runs | **27 Dec 2026 16:00 UTC** (after row 14's deploy): 14 deploys from the baseline (row 1) on, all in §3 once row 14 is added |

## 1. How this log is kept

Shina (author/CSO), 30 Nov 2026.

1. **One row per deploy to `discharge-audit`**, by CI or by hand, written from the deploy's own
   evidence: the CI run and its jobs, the stack's events, CloudTrail's `CreateChangeSet` and
   `ExecuteChangeSet` callers, and the live configuration (parameters, Lambda environment, the two
   prompts inside the deployed package by sha256). A deploy that changed nothing clinical still gets
   a row.
2. **Docs never deploy.** A path filter in `ci-cd.yml` (approved by Shina (author/CSO), 1 Dec 2026)
   stops a push to `main` from running the workflow when every file it changes is under `docs/` or is
   a Markdown file outside `src/`. `src/` always runs it: the two live prompts are Markdown files
   there. A push that mixes docs with anything else runs in full and deploys. As a second guard, docs
   still reach `main` only with `[skip ci]` in the newest commit's message: by squash-merge with
   `[skip ci]` in the title, or by a direct docs commit that carries it. A merge commit has its own
   message: `[skip ci]` in a pull request's commits does not reach it (row 12).
3. **A change to clinical behaviour** (the prompts, the model, the pipeline, the review gate, the
   safety-net gate) **has a hazard-log re-assessment entry before it goes live**, and, if it changes
   clinical risk, a safety case addendum (§7.3.3). Its row names both.
4. **The approved v1.4 text is not edited.** Known issues are recorded against it without
   re-scoring (as HAZ-14, 30 Nov 2026) and carried to v2.0 at the W11 cut-over.
5. **At the start of each flagship session**, the `ci-cd.yml` runs on `main` are checked against
   this log, and any deploy not in it is flagged and added from its evidence:

   ```
   gh run list --repo shinatxo/ai-discharge-summary --workflow ci-cd.yml --branch main --limit 20 --json databaseId,event,headSha,createdAt,conclusion
   gh run view <run id> --repo shinatxo/ai-discharge-summary --json jobs
   ```

   A run counts as a deploy when its job "Deploy discharge-audit (OIDC)" ran.

## 2. Columns and shorthand

- **UTC**: the stack's `UPDATE_COMPLETE` time (the change was live from then).
- **Commit**: the head commit of the push that deployed, on `main`.
- **R5**: CloudFormation updated **the five Lambda functions only** (`GenerateFunction`,
  `DispatcherFunction`, `StatusFunction`, `LedgerFunction`, `CanaryFunction`), each with a freshly
  built code package from an **unchanged `src/`**. No other resource changed.
- **Prompts as approved**: `src/generate/system_prompt.md` (system prompt v0.7) sha256
  `a7ec8a5661007b0a69231dd68a1f286013cf23a2192ed7ec16770bc07f3c1e3a` and
  `src/generate/patient_system_prompt.md` sha256
  `32f9767baf648dbe2ca1ad5e46d40ea75ff51890bca0b66ef1c44b96166f8e1b`; the same git blobs at every
  commit on `main` since 20 Sep 2026.
- **Pins as approved**: `ci-cd.yml` passes `ModelId=anthropic.claude-sonnet-4-6`,
  `PatientV2SecondPass=on`, `PromptCaching=on`, `LedgerRetentionDays=183`, `CanaryEnabled=on`,
  `CanaryMaxConcurrency=4`, `Environment=demo`, identical at `3186da4`, `28bf741`, `50ea301` and
  `282f236`; every other parameter keeps its previous value. `infra/template.yaml` was unchanged from
  `3186da4` until `50ea301` (row 13), and changed again at `282f236` (row 14).
- **No release approval recorded**: pushed to `main` by Shina; no procedure for approving a release
  existed (the §7.3.4 non-conformance).

## 3. The log

| # | UTC | Commit | Trigger | What changed | Clinical-risk impact | Re-assessment | Approved by |
|---|---|---|---|---|---|---|---|
| 1 | 2026-09-27 06:57 | `3186da4` | CI run 36301509633, push to `main` (W1 Push 2) | **Baseline.** `AuditKey` (KMS, `Retain`), `LedgerBucket` (S3, 183-day Object Lock), `GenerateFunctionRole` and `DispatcherFunctionRole` (attribute whitelists), and R5. Prompts as approved; pins as approved (this commit pinned `ModelId`, `PromptCaching`, `LedgerRetentionDays`) | Assessed in v1.4 | Done: v1.4 | Shina (author/CSO): v1.4 approval, 27 Sep 2026, recorded in `213417a` at 08:28 UTC, after this deploy |
| 2 | 2026-09-27 08:31 | `213417a` | CI run 36306328097, push: the v1.4 approval commit (docs; `infra/W1_CHANGE_SET_RUNBOOK.md`) | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 3 | 2026-09-28 14:31 | `0faeb69` | CI run 36436432090, push: `ci-cd.yml` only (actions to node24 majors: checkout v7, setup-python v7, configure-aws-credentials v6; runners `ubuntu-24.04`) | R5, built by the new tooling. Prompts and pins as approved | None (deploy tooling only; `src/`, template and pins unchanged) | Not needed | No release approval recorded |
| 4 | 2026-09-30 06:59 | `923097e` | CI run 36680984595, push: docs; `infra/EPHEMERAL_STACK_RUNBOOK.md` | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 5 | 2026-09-30 08:18 | `ce74a01` | CI run 36688766316, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 6 | 2026-10-01 15:12 | `d24eeaa` | CI run 36882217899, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 7 | 2026-10-01 15:18 | `1d6dcd9` | CI run 36883063610, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 8 | 2026-10-02 14:25 | `7ef8f5c` | CI run 37019556783, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 9 | 2026-10-08 14:53 | `280c575` | CI run 37795973358, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 10 | 2026-10-23 14:27 | `2f63275` | CI run 39969630532, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 11 | 2026-11-08 15:56 | `05d13da` | CI run 42497240394, push: docs | R5. Prompts and pins as approved | None | Not needed | No release approval recorded |
| 12 | 2026-11-30 16:06 | `28bf741` | CI run 46457671499, push: **the merge commit of PR #14** (docs only: `README.md`, `docs/MODEL_CARD.md`, `docs/WS2b-DTAC-EVIDENCE-MAP.md`, `docs/WS3-DPIA.md`). **Unplanned**: the PR's commit `45fcf32` carried `[skip ci]`; the merge commit did not | R5 (16:05:53–16:06:27). Prompts as approved, **verified by sha256 inside the live package**. Pins as approved; live model and flags as approved | None | Not needed | Merged by Shina; not approved as a release. Recorded 1 Dec 2026 |
| 13 | 2026-12-17 15:50 | `50ea301` | CI run 50092957961, push to `main`: squash merge of PR #32 | **Alarm email delivery (INC-2026-004).** Added `AlertsKey` (KMS, customer-managed, rotation enabled) and `AlertsTopicPolicy`, both limited to alarms named `discharge-audit-*` (decision 34); `AlertsTopic` moved from `alias/aws/sns` to that key, same ARN; and R5. Subscription and seven alarms unchanged. Prompts and pins as approved | Monitoring only; no clinical behaviour changed. HAZ-14 control 3 restored: forced ALARM on `discharge-audit-dispatcher-errors` at 15:50:38 UTC; alarm history 15:50:38 UTC, "Successfully executed action arn:aws:sns:eu-west-2:061051247394:discharge-audit-alerts"; test alarm email received 15:50 UTC | v1.4 not re-scored; the 30 Nov known issue against HAZ-14 control 3 is resolved. The v2.0 draft keeps HAZ-14 at level 2 until decision 28's other condition (hold frequency measured in A4 and A9) is met. INC-2026-004 closes on this row (decision 24). | Shina (author/CSO): decisions 24, 33 and 34, 17 Dec 2026; deploy approved 17 Dec 2026 15:47 UTC (the merge) |
| 14 | 2026-12-27 15:56 | `282f236` | CI run 52133466294, push to `main`: squash merge of PR #46 | **Usage limits (INC-2026-006).** `GenerateFunction` reserves 5 concurrent executions, which is also its maximum. The API stage sets a limit on `POST /generate`: 1 request a second, with a burst of 5. And R5. Same commit: each action in `ci-cd.yml` pinned to the commit that run 50092957961 used, and one line in `infra/web-template.yaml`, which CI does not deploy. It puts the security headers on the app's own page (`discharge-web`, deployed by hand the same day, 15:59 UTC). Prompts and pins as approved | No clinical behaviour changed. HAZ-14 control 6 is now built. Read back at 15:56 UTC: worker reserved concurrency 5; `POST /generate` burst 5, rate 1; the approved settings unchanged. At 15:57 UTC ten signed-in requests with empty notes were sent together: 1 was refused with 429 and 9 were let through, because AWS treats the request limit as a target. No generation ran | v1.4 not re-scored; the 26 Dec known issue against HAZ-14 control 6 is resolved. CSO re-assessment of HAZ-14 by 31 Jan 2027 stands (GOV-09). INC-2026-006 closes on this row (GOV-10) | Shina (author/CSO): plan approved 27 Dec 2026 (GOV-11); deploy approved 27 Dec 2026 15:39 UTC, merged 15:54 UTC |

Pushes to `main` that did not deploy, so have no row: `744b1e6` and `1691e7a` (30 Nov 2026, the HAZ-14
known issue, both `[skip ci]`); `7fa265d` (1 Dec 2026, this log, `[skip ci]`); the squash merge that
added the path filter, `e0b4dd9` (`[skip ci]`; rule 2); and `74ade44` and `0326904` (15 Dec 2026,
PRs #27 and #29, the incident log v1.1 and its containment record, both docs only and `[skip ci]`).

Before the baseline: CI deployed `76f972f` (20 Sep, 08:49 UTC), `323ea9b` (20 Sep, 11:25) and
`9bcd798` (25 Sep, 12:22; W1 Push 1, the HAZ-19 fix in `src/dispatcher` and `src/status`). v1.4
records these in its header. `9bcd798` is the last change to `src/` on `main`.

## 4. Evidence

Collected 1 Dec 2026 07:40 UTC by a read-only script run by Shina (author/CSO) from his account
(`change-control-evidence-30nov.sh`; its output `change-control-evidence-30nov.txt`, sha256
`748924dea2601f11b55a0e14b977e37429af8f8f8491938e18a7bc7c67f9046e`; both kept in the Cloud Projects
1 folder, outside the repository). It made no change. The account and region were checked first.

- **GitHub:** 15 `ci-cd.yml` runs on `main` since 20 Sep 2026, all `push`, all `success`, each with
  its deploy job run.
- **The stack's events:** 15 update operations since 20 Sep 2026, one per run, each starting within
  a minute of its run's deploy job. Each changed the five functions only, except row 1, as listed.
- **CloudTrail (eu-west-2):** every `CreateChangeSet` and `ExecuteChangeSet` on `discharge-audit`
  since 20 Sep 2026 (15 of each) was made by `assumed-role/GitHubActionsDischargeDeploy` (CI), one
  pair per run; there was no `UpdateStack`. **No deploy by hand in this period.**
- **Git (`main`, commit to commit):** no commit since `3186da4` changed `src/` or
  `infra/template.yaml`; `ci-cd.yml` changed once (row 3), with its pins unchanged.
- **Live configuration, 1 Dec 2026:** `discharge-audit-generate` has `BEDROCK_MODEL_ID=anthropic.claude-sonnet-4-6`,
  `PATIENT_V2_SECOND_PASS=on`, `PROMPT_CACHING=on`; the stack's pinned parameters are as in §2, and
  the others can only have kept their baseline values (the template and the pins did not change, and
  nothing else deployed); the two prompts inside the deployed generate package match the sha256 values
  in §2.
- **Why docs-only pushes replaced all five functions:** every push to `main` runs the deploy job, and
  CloudFormation updated every function each time although `src/` did not change. Most likely each CI
  run builds new code packages, so every function's code reference changes. This is inferred, not
  tested.

**Limits.** CloudTrail covers management events in this region for 90 days, and this window is inside
it. Changes made outside CloudFormation (a function's settings edited directly) are not stack
operations; drift detection was not run, although the live settings above match the approved values.
Only the two prompts were hashed inside the deployed package; for the other files the record rests on
git (`src/` unchanged) and on the package being built from the commit.

## 5. Open

- **The path filter's first real test is the next docs-only push to `main`:** its CI list should
  show no new run for it. Until then the filter is checked only by reading (GitHub documents that the
  last matching pattern decides). If it ever lets a docs-only push run, `[skip ci]` still stops it.
  If it ever stops a code push, the start-of-session check (rule 5) finds a commit with no run.
  The docs-only pushes `74ade44` and `0326904` (15 Dec 2026) started no run, but both also carried
  `[skip ci]`, so the filter alone is still untested.
- **`feat/agentic-pipeline` has its own `ci-cd.yml`.** At the W11 merge into `main`, check that the
  merged file keeps the filter, or the cut-over drops it.
- **Every deploy still replaces all five functions** with packages the CI runner builds and no test
  exercises before they go live. The alarms that would catch a broken deploy have emailed since
  17 Dec 2026 (row 13; the HAZ-14 known issue of 30 Nov 2026 is resolved).
- §7.3.4 and §7.3.3 stay open for the CSO at the v2.0 re-issue.
