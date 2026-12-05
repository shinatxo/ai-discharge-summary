# CI/CD pipeline

`.github/workflows/ci-cd.yml` runs on every push to `main`, on every pull request into `main`
or `feat/agentic-pipeline`, and on manual runs:

- **`test` job** (always) — installs `pytest` + `boto3` + `cfn-lint`, runs the Python tests
  in `tests/` (they mock AWS, so no credentials are needed), checks the canary scenario bundle
  is current, and lints the three CloudFormation templates. It then sets up Node 22
  (`actions/setup-node`) and, in `ui-spa/`, runs `npm ci` (exactly what `package-lock.json`
  pins), `npm test` (`vitest run`: run mode only, no watch, no UI, no API server) and
  `npm run build` (the type-check of the app and its tests, then the bundle). This is the
  gate. The SPA steps were added with the review gate (W10, ADR-013); the job builds the SPA
  and does not deploy it (`discharge-web` is deployed by hand).
- **`deploy` job** (only on a push to `main`, and only if `test` passed) — assumes an AWS
  role via **OIDC** (short-lived credentials, no stored keys) and `package` + `deploy`s the
  `discharge-audit` stack.

The `test` job works immediately with no setup. The `deploy` job needs the two one-time
steps below.

## One-time setup for the deploy job

### 1. Create the OIDC deploy role

```bash
aws cloudformation deploy \
  --template-file infra/cicd-oidc-role.yaml \
  --stack-name discharge-cicd \
  --capabilities CAPABILITY_NAMED_IAM \
  --region eu-west-2
```

This creates `GitHubActionsDischargeDeploy`, trusted only by workflows in
`shinatxo/ai-discharge-summary` (via the GitHub OIDC provider your portfolio-site pipeline
already set up). Its ARN already matches the `role-to-assume` in the workflow.

> If the account has no GitHub OIDC provider yet, create it first (provider URL
> `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`), then deploy
> the role.

### 2. Set the alert-email repo variable

The deploy passes `AlertEmail` to the stack. Store it as an Actions **variable** (not a
secret — it's just an address), replacing `<alert-email>` with the real address when you run
the command:

```bash
gh variable set ALERT_EMAIL --repo shinatxo/ai-discharge-summary --body "<alert-email>"
```

(or GitHub → repo → Settings → Secrets and variables → Actions → Variables → New variable).

That's it. Push to `main`: the gate runs, and on green the stack deploys with no long-lived
keys anywhere.

## Status badge

Add to the top of `README.md` (already included):

```markdown
[![CI/CD](https://github.com/shinatxo/ai-discharge-summary/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/shinatxo/ai-discharge-summary/actions/workflows/ci-cd.yml)
```

## Honest notes / scope

- **The deploy role is deliberately broad.** CloudFormation must manage ~20 resources across
  Lambda, DynamoDB, KMS, S3, Cognito, API Gateway, EventBridge Scheduler, SNS, CloudWatch and
  Logs, so a per-resource least-privilege policy would be large and brittle. The controls that
  make this acceptable for a demo account: the **OIDC trust scopes assumption to this one
  repo**, permissions are **bounded to eu-west-2 / us-east-1** via `aws:RequestedRegion`, and
  IAM actions are scoped to the stack's `discharge-audit-*` role prefix. Tightening to
  per-resource ARNs is a documented future hardening — consistent with this project's habit of
  naming what isn't done rather than hiding it.
- **CD covers the `discharge-audit` stack only.** The `discharge-web` (CloudFront + custom
  domain) stack is intentionally deployed by hand: it changes rarely, needs the us-east-1 cert
  ARN + Route 53 zone id as inputs, and CloudFront propagation makes fast iteration pointless.
  See [`infra/WAVE4_DEPLOY.md`](../infra/WAVE4_DEPLOY.md).
- **Pull requests run the gate but never deploy** — the `deploy` job is `if`-guarded to direct
  pushes to `main`, so a fork PR can't trigger a deploy.
