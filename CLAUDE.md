# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.
`AGENTS.md` is a symlink to this file, so Codex reads the same rules.

## a) What this is

The AI Discharge Summary Assistant turns ward-round notes into three drafts for a clinician to
review and sign: a discharge summary, a GP letter and a patient version. v1 is live on `main`.
The v2.1 pipeline rebuild (ADR-009) is on `feat/agentic-pipeline` and is not live; there is no
switch between the two.

## b) Architecture

```
Browser (React SPA, Cognito sign-in)
  -> CloudFront (stack discharge-web)
       default path             -> private S3 SPA bucket (OAC)
       /generate, /generations/* -> the HTTP API (same origin, no CORS)
  -> API Gateway HTTP API, native Cognito JWT authoriser
       POST /generate           -> dispatcher Lambda (src/dispatcher)
       GET  /generations/{id}   -> status Lambda (src/status)
       GET, POST /generations/{id}/review -> review Lambda (src/generate/review_app.py;
                                   this branch only, ADR-013)
  -> dispatcher: writes a pending audit row and an idempotency receipt,
     async-invokes the worker, returns 202 + job_id
  -> worker Lambda (src/generate) -> Bedrock
```

Where data lives:

- **Generated outputs:** the DynamoDB results table (`<stack>-results`), 24-hour TTL. Never S3.
  On this branch the same item also holds the review gate's working state (the clinician's
  edits and each unit's decision), under the same TTL.
- **Audit:** the DynamoDB audit table (`<stack>-audit`) is hash-only: SHA-256 hashes and
  metadata, no clinical text. Its stream feeds the ledger Lambda (`src/ledger`). On this branch
  it also holds one `REV#` item per review decision (ADR-013): hashes, fixed words and counts.
- **Ledger:** an S3 bucket with Object Lock (WORM) holds a copy of every audit change.
- **Step traces:** the DynamoDB traces table (`<stack>-traces`) holds the pipeline's step
  traces. It has a TTL and is never served to the SPA.
- **S3:** three buckets. The live system has two, the WORM ledger and the SPA bucket. The
  `discharge-eval` stack has the third, the eval bucket, which holds synthetic eval runs only.
- All three tables and the ledger bucket are encrypted with one KMS customer-managed key.

Infrastructure:

- Plain CloudFormation. No SAM transform, no Terraform. `infra/samconfig.toml` is not used by CI.
- `infra/eval-template.yaml` is the `discharge-eval` stack (ADR-011): the WS7 scheduled
  re-evaluation, a Fargate task in its own VPC with its own bucket, key, alert topic and alarms.
  It is deployed by hand from `docs/WS7-RUNBOOK.md`, never by CI, and holds no permission on any
  resource of the live stack. It was deployed by hand on 28 Nov 2026 from `b44d8ac`; both schedules are DISABLED.
- `infra/template.yaml` is the `discharge-audit` stack. `infra/web-template.yaml` is the
  `discharge-web` stack. CI deploys only `discharge-audit`; `discharge-web` is deployed by hand.
- Region `eu-west-2`. The one exception is the CloudFront viewer certificate (ACM, `us-east-1`).
- Model: `anthropic.claude-sonnet-4-6`, on-demand in `eu-west-2`. No `eu.` or `global.` prefix.
  The worker's IAM policy allows that one foundation-model ARN only.

On this branch the worker runs the ADR-009 pipeline. The step order is written in one place,
`src/generate/pipeline/orchestrate.py`, and the run is fail-closed: the first failure fails the
job and no draft is released. Step 7v (`verify_patient`, ADR-010) is in the registry but is not
run. `src/generate/README.md` describes the worker and the review function. The review function
is packaged from `src/generate/` but is its own Lambda with its own role; `review_app.py`,
`review_render.py` and `review_record.py` are outside the `pipeline` package, so a change to
them does not move `pipeline_version`. `src/canary` replays synthetic scenarios
through the deployed path on a schedule. `evals/` holds the eval and scoring scripts.

## c) Stack

- Python 3.13 Lambdas (arm64), `boto3`; tests with `pytest` and hand-rolled AWS mocks
  (`tests/conftest.py`)
- React 18 + Vite + TypeScript SPA with Amplify Auth (`ui-spa/`); its tests with Vitest, jsdom
  and Testing Library
- The eval stack only: ECS on Fargate (arm64), ECR, a VPC, SSM Parameter Store; a container
  image built from the `Dockerfile`
- AWS: Bedrock, Lambda, API Gateway (HTTP API), Cognito, DynamoDB (+ Streams), S3, KMS,
  CloudFront, Route 53, ACM, EventBridge Scheduler, CloudWatch, SNS, CloudFormation
- GitHub Actions with OIDC (no stored AWS keys)

## d) Test commands

Use Python 3.13 (the `discharge-313` environment).

- Full suite: `PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider -q`
- One file or one test: add `tests/test_dispatcher.py` or `tests/test_dispatcher.py::test_name`
- CI also runs: `python src/canary/build_scenarios.py --check`
- CI also runs: `cfn-lint --non-zero-exit-code error infra/template.yaml infra/web-template.yaml infra/eval-template.yaml`
- The SPA, in `ui-spa/` (Node 22): `npm test` (`vitest run`; one file: `npx vitest run
  src/review/gate.test.tsx`) and `npm run build`. CI runs `npm ci`, then both. Run mode only:
  no watch, no `--ui`, no `--api`, no browser mode. A locked session cannot reach the npm
  registry, so Shina runs any install.
- The SPA's fixtures are built from the real review function. After a deliberate change to
  the review API, write them again with
  `REVIEW_FIXTURES_WRITE=1 python -m pytest -p no:cacheprovider -q tests/test_review_view_fixtures.py`.
- The review screen and the review function agree on one number: `CONTRACT` in `src/generate/review_app.py`, and
  `contract` under `rules` in `ui-spa/src/review/messages.json` (ADR-013, "The version check"). Raise the number, in
  both homes and in the same commit, with any change to what the view, a request or a refusal holds or means.
  `tests/test_review_view_fixtures.py` asks for it when a shape changes, and says how. It cannot see a change of
  meaning.

The full suite cannot pass inside a locked Claude session, because some tests read
`evals/runs/` and that folder is blocked. That is expected. Claude runs focused tests only: the
tests for what changed. Say exactly which tests you ran and the result. The full suite runs in
CI and on Shina's machine. Never report a test as passed unless you ran it.

## e) Branch and PR rules

- The base branch is `feat/agentic-pipeline`.
- Never commit to, push to, or open a PR against `main`. A push to `main` that changes more than
  docs runs the tests and, if they pass, redeploys the live stack, unless its newest commit
  carries the skip-ci marker (section (h2)).
- One task = one branch named `task/<short-name>` = one PR into `feat/agentic-pipeline`.
- Plan first and wait for Shina's "approved" before you write code.
- Small commits. Never force-push. Never merge; Shina does every merge.
- The PR description says: what changed and why; how it was tested (commands and results);
  which docs were updated; risks; and "What to learn from this" in two or three plain
  sentences. Link the Notion task. `.github/pull_request_template.md` has the headings.

## f) Docs rule

- In-repo docs are updated in the same PR as the code they describe.
- New architecture decisions get one file each in `docs/adr/` with Status, Context, Decision
  and Consequences. ADR-011 is reserved for the WS7 design; ADR-012 (the 5a fail-safe) and
  ADR-013 (the review gate) are taken; ADR-014 protected facts (PR #31), ADR-015 ledger
  recovery; new decisions ADR-016 onward.
- ADR-001 to ADR-009 stay in `docs/ADR-phase1.md`. See `docs/adr/README.md`.

## g) Data rule

- Synthetic or fully de-identified data only. This repository is public.
- Never real patient data: not in code, tests, fixtures, prompts, logs, commits, PRs or chat.
- Stop and tell Shina if you find real patient data, information that identifies a real
  person, or clinical data whose source you cannot show to be synthetic or fully de-identified.
- Invented fixtures are allowed and expected.
- R1 is stricter: its fixtures and controls must be invented, never copied or adapted from
  saved batch records.

## h) Off limits

- Do not read `evals/runs/`, `evals/calibration/` or `docs/_local/`. A plain `git status` or
  `git ls-files` can print file names from them; exclude the three folders in git commands.
- Do not change the scorer without Shina's explicit approval in that session. WS7 runs it
  unchanged on its batches (decided 17 Nov 2026), so a change would break the baseline comparison.
  - the scorer, frozen at commit `76276c9`. Six files: `evals/score_patient.py`,
    `src/generate/pipeline/meaning.py`, `src/generate/pipeline/compose_patient.py`,
    `tests/test_score_patient.py`, `tests/test_pipeline_meaning.py`,
    `tests/test_pipeline_compose_patient.py`
- R1 was declined on 1 Dec 2026 and never run. Its tooling stays in the repository, unrun and
  unwired: `src/generate/pipeline/render_patient.py`, `src/generate/pipeline/render_tables/`,
  `evals/render_offline.py`, `evals/r1_*.py`, `evals/r1/`, `tests/test_r1_*.py`,
  `tests/r1_fixture.py`. Change it only in a task that names it.
- R1 is declined: do no R1 work.
- The freeze on the rest of `src/generate/pipeline/` ended with R1. `pipeline_version` is a hash
  of the `.py` files directly in that package, its four step prompts and its facts schema
  (`pipeline_version()` in `src/generate/pipeline/orchestrate.py`). The WS7 baseline is keyed by
  it: once a baseline is frozen, a run at another `pipeline_version` has no baseline. A PR that
  changes any file under `src/generate/pipeline/` is a change to the pipeline. Its body says so,
  and says whether `pipeline_version` changes (section (h2)).
- Never run the renderer or the scorer on saved batch records.

### The git rule

From 17 Nov 2026; `-q` added 19 Nov 2026; the start folder and error output added 18 Dec 2026. In a
locked session git sees the protected folders as deleted, so:

- Claude Code is started from `~/Projects/ai-discharge-summary` (decision 40, 18 Dec 2026);
- any git command that can change the working tree (switch, merge, checkout) runs with `-q` and keeps
  its error output out of the session (decision 40, 18 Dec 2026);
- compare commit to commit. One exception (decision 71, 23 Dec 2026): git diff and git status limited to files that are
  each named in full, none of them in a protected folder. Never a folder, a wildcard or no path at all;
- pathspec-limit every git command that lists files;
- stage named paths only (never `git add -A`, `git add .` or `git commit -a`);
- before every push, run and report all three, with the PR's files written out in full (in zsh
  an unquoted variable does not split):

  ```
  (1) git rev-parse --verify -q '<base>^{commit}'
      must succeed
  (2) git diff --name-only <base>..HEAD -- <those files>
      must succeed and print exactly those files
  (3) git diff --quiet <base>..HEAD -- . ':(exclude)<each file>'
      must exit 0 (1 means something else changed, a protected folder
      included: stop and tell Shina; any other status is a failure). It
      prints nothing.
  ```

## h2) Change control for the live stack

Decided by Shina (author/CSO) on 30 Nov 2026. The live stack is `discharge-audit`. It deploys
from `main` through `.github/workflows/ci-cd.yml`. `docs/WS4-RELEASE-LOG.md` on `main` is its
release and patch log (DCB0129 7.3.4), one row per deploy.

- Docs never deploy. A push to `main` that changes only docs carries the skip-ci marker in its
  newest commit's message; for a squash merge, that means in its title. A merge commit does not
  inherit the marker from the PR's commits. The marker stops the tests as well as the deploy. So
  a push that changes anything other than docs does not carry it, unless Shina (author/CSO)
  decides otherwise for that push. He did for the paths filter's own merge, `e0b4dd9`, which
  changed `ci-cd.yml` and carried the marker. A paths filter in `ci-cd.yml` on `main` (merged
  1 Dec 2026: PR #15, `e0b4dd9`) also stops docs-only pushes. Markdown under `src/` is not docs.
  The filter keeps every change under `src/`, because the two v1 prompts are Markdown files
  there, so a push that changes either of them runs the tests and, if they pass, deploys.
  `feat/agentic-pipeline` has its own `ci-cd.yml`; at the W11 merge into `main`, the merged file
  must keep the filter.
- A change to clinical behaviour needs a hazard-log re-assessment entry before it goes live, and
  a safety case addendum (DCB0129 7.3.3) if it changes clinical risk. Shina (author/CSO) decides
  both. Clinical behaviour means the two prompts (`src/generate/system_prompt.md` and
  `src/generate/patient_system_prompt.md`), the model, the pipeline, the review gate and the
  safety-net gate. Nothing on `feat/agentic-pipeline` is live until the W11 cut-over.
- The approved v1.4 text of `docs/WS4-HAZARD-LOG.md` and `docs/WS4-SAFETY-CASE.md` is not
  edited. Known issues are recorded against it without re-scoring (as on 30 Nov 2026, when the
  alarm-email defect was recorded on `main` as a known issue against HAZ-14's control 3) and
  carried to v2.0 at the W11 cut-over.

What this means for Claude Code:

- A PR that changes clinical behaviour says so in its body: what changed, and that it needs a
  hazard-log entry before it goes live.
- `docs/WS4-RELEASE-LOG.md` is on `main` only, until the W11 merge. Refer to it by name; do not
  create it on this branch.

## h3) Deletes

Decided by Shina (author/CSO) on 20 and 21 Dec 2026 (decision 51, with decisions 54, 55 and 57),
after decisions 43, 45 and 49. The rule holds whether or not the guard is installed.

- Claude deletes files only with the delete script, and only inside Claude Code's temp folder
  (`/tmp/claude-<uid>`, on Shina's Mac `/private/tmp/claude-501`):
  `~/.venvs/discharge-313/bin/python -I -S '/Library/Application Support/ClaudeCode/discharge-guard/delete.py' PATH...`
  Until it is installed, that means no deletes at all: leave scratch files in place and list them.
- A tracked file goes with plain `git rm`, the one exception. Plain means:
  - written as `git rm` at the start of a command;
  - run from the session's working folder: no `-C` or other git option, no `cd` before it in the
    command;
  - no `-f`, no protected folder, no broad pathspec.

  `tools/delete-guard/README.md` gives the list.
- Shina does any other delete.
- A `git commit` comes first in its command or after `&&` only, never after `;`, `||`, `&`, `|`
  or a bare line break. That holds inside `sh -c`, `eval`, `$( )` and heredocs fed to a shell
  too.
- A commit message that names rm, rmdir, unlink, srm, shred, trash or rimraf is refused in `-m`.
  Write it with the Write tool to a file in Claude Code's temp folder, then run `git commit -F`
  with that file's path.
- The delete guard (`tools/delete-guard/`, a managed-settings hook that Shina installs) refuses the
  forms its README lists. It is there to stop habit slips in ordinary commands (decision 57). It
  acts in sessions whose project folder or working folder is inside
  `~/Projects/ai-discharge-summary` or `~/Projects/ai-discharge-review`, worktrees inside them
  included.
  - It cannot catch what its README lists under "What it cannot catch". The rule holds there all
    the same.
  - A refusal is never routed around: not with another tool, a script, a wrapper or a subagent.
    Tell Shina instead.
- If the venv's Python is missing or broken, the guard refuses every Bash and Monitor call in every
  Claude Code session on the Mac (finding 18, accepted). That lasts until the venv is rebuilt or
  uninstall.sh is run. The README gives the recovery and the last resort, which Shina runs in a
  terminal outside Claude Code.

## i) No spend, no deploys

No AWS deploy, no Bedrock call and no command that costs money without Shina's explicit yes in
that session.

## j) End of every session

Finish with a three-line state note that Shina will pass to Cowork:

```
State: planning / building / in review / blocked (on what) / waiting for merge
Next: the single next step and who holds it
PR or branch: the link or name
```
