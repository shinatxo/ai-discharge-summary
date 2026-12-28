# 🩺 AI Discharge Summary Assistant

> [!WARNING]
> **Known clinical safety issues · Updated 28 December 2026 · Synthetic demonstrations only**
>
> Evaluation of the released configuration identified safety-critical generation failures, logged as **INC-2026-001**, **INC-2026-002** and **INC-2026-005**, all linked to **HAZ-06**. INC-2026-005 is the October 2026 test run, where the medicines check failed in 15 of 90 outputs. **INC-2026-007**, linked to **HAZ-19**, is a fault in the app's page: it doesn't show when a draft was made, and a page left open keeps showing a draft after its 24-hour limit. All four remain open pending corrective action and verification. **Clinical use is withheld.**
>
> Disclose these limitations before each demonstration. Use synthetic data only. Never use drafts for clinical decisions or copy them into a patient record. See [pinned notice #28](https://github.com/shinatxo/ai-discharge-summary/issues/28), the [incident log](docs/WS4-SAFETY-INCIDENT-LOG.md) and the [safety-case addendum](docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md).

[![CI/CD](https://github.com/shinatxo/ai-discharge-summary/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/shinatxo/ai-discharge-summary/actions/workflows/ci-cd.yml)

This prototype turns synthetic ward-round notes into three drafts for review — a structured discharge summary, a GP letter and a plain-English patient version.

**Live:** [discharge.shinaoguntoye.dev](https://discharge.shinaoguntoye.dev) · **Status:** deployed on AWS, fully serverless · **All data synthetic** · **Not a medical device** (see [Disclaimer](#disclaimer)).

The prototype records hashes in an audit log, preserves changes in a tamper-evident WORM ledger and runs a nightly synthetic canary. These checks track system behaviour. A reviewer still needs to compare each draft with its source. Alarm emails were undelivered until a fix went live on 17 Dec 2026 (HAZ-14, below).

> ⚠️ The live link is Cognito-protected with no public self-signup (it's a clinical tool with an audit trail), so it shows a sign-in wall — demo access on request. The full system is in this repo and the [architecture](#architecture) below.

## Demo

![Demo — paste ward-round notes, get a structured discharge summary, GP letter, and patient version](docs/demo.gif)

*Sign in → paste ward-round notes → asynchronous generation → three structured drafts (discharge summary, GP letter, patient version). The ~73-second generation wait is trimmed.*

## Results

- **18** synthetic scenarios in the canary corpus. **S19** is a separate incident regression case.
- **68** unit tests in the current test suite.
- **Cold evaluation** — Earlier runs passed 11/11 expansion cases and 5/5 targeted v0.6 checks. In October 2026, all 18 cases were run five times each on v0.7. **The safety-net gate passed 89 of 90 outputs, and the [safety case](docs/WS4-SAFETY-CASE.md#123-the-conditions-that-would-change-this-statement) needs all 90. Drug reconciliation failed in 15 of 90** ([run log](evals/EVAL_RESULTS.md#5-run-log)). On 15 December 2026, **all three v0.7 replays of S19 failed** under the revised D4 criterion. The [run record](evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md) preserves the original scores and the subsequent clinical review.
- **Patient-version reading age** — Flesch–Kincaid 2.3–6.2 in earlier runs and 5.6–7.3 for S19 (target ≤ 8).
- **~73 s** average end-to-end generation (asynchronous — not bound by API Gateway's 30 s cap).
- **Synthetic canary:** a 3-scenario smoke run nightly, all 18 as a weekly regression. ~85% success on the full run; the remainder was Bedrock on-demand quota throttling (recorded at 5 req/min in June; the quota reads **25 req/min** as of 24 Sep 2026 — baseline to be re-measured), *not* generation errors — by design, and watched by CloudWatch alarms (their emails have been delivered since 17 Dec 2026, after a known issue — HAZ-14, see [Observability](#observability--a-canary-that-caught-a-real-bug)).
- **Cost:** ~£43/month at demo volume (AWS Cost Explorer actual) — **~99% Bedrock inference**; the rest of the stack runs within free tier. Full breakdown + optimisation: [`docs/COST.md`](docs/COST.md).

---

## Architecture

![Architecture diagram](docs/architecture.svg)

<details>
<summary>Mermaid source (editable) — <code>docs/architecture.mmd</code></summary>

See [`docs/architecture.mmd`](docs/architecture.mmd) for the editable Mermaid version of the diagram above.
</details>

Everything is **serverless** and — except the one component AWS forces into us-east-1 — runs in **eu-west-2 (London)** for UK data residency. The build was done as plain CloudFormation ([`infra/`](infra/)) in thin, independently-deployed slices.

## Why this exists

Junior doctors spend a large share of their day on discharge paperwork, and poor summaries are a well-recognised handover risk — they delay GP follow-up and are associated with readmissions. That is a description of *the problem*, and deliberately not a claim about this tool: there is no outcome evidence for it and there won't be without a real-world study ([Model Card](docs/MODEL_CARD.md) §7).

The prototype explores how closely three generated drafts follow the same synthetic source. It uses Cognito for authentication, customer-managed KMS keys for encryption and an audit log that records hashes and metadata.

## What it produces

From one block of free-text notes, three outputs:

1. **Structured discharge summary** — diagnosis, investigations, treatment, resuscitation status, reconciled medications, follow-up, GP actions.
2. **GP letter** — a brief clinician-to-clinician handover mirroring the medication changes and GP actions (the highest-harm interface).
3. **Patient-friendly version** — plain English at Flesch–Kincaid grade ≤ 8, with safety-net advice; audience-shifted for parents/carers in paediatrics, and flagged for translation when the patient does not speak English.

The prompt asks the model to flag missing information as **“Not documented”**. The model can still omit information or add unsupported content. **Compare all three drafts with the synthetic source.** The application displays the drafts for review but [does not enforce sign-off](#honest-status--whats-not-done).

## How it works

**Edge & auth.** The React SPA is served from a private S3 bucket via **CloudFront** (Origin Access Control; the bucket is never public) on the custom domain, with TLS from an **ACM** certificate. The browser signs in against a **Cognito** user pool and calls the API on the *same origin* (CloudFront routes `/generate` and `/generations/*` to the API), so there's no CORS preflight. API Gateway's native **JWT authoriser** verifies the Cognito IdToken (signature, issuer, audience, expiry) *before* any Lambda runs — invalid tokens get a 401 with no cold start spent. The handler reads the user's identity from the *verified* JWT claim, never from the request body, closing the obvious spoofing hole in the audit log.

**Async generation (202 + poll).** Bedrock generation can take ~50–80s, well past API Gateway's hard 30s integration cap. So `POST /generate` hits a **dispatcher Lambda** that writes a pending audit row + a client-supplied **idempotency** receipt atomically (`TransactWriteItems`), asynchronously invokes the **generate worker**, and returns `202 + {job_id}` in under a second. The client polls a **status Lambda** (`GET /generations/{id}`) until the job is terminal. A retried POST with the same `Idempotency-Key` returns the same `job_id` without re-firing the worker — no double-billed Bedrock calls.

**Generation + Patient v2.** The worker calls **Bedrock** (Claude Sonnet 4.6, on-demand in eu-west-2) and splits the output into three parts. With [Patient v2](#patient-v2--defence-in-depth-against-helpful-hallucination) enabled, the worker uses the unreviewed first draft of PART A to regenerate PART C. The outputs go to a transient `ResultsTable` (24h TTL). The audit table holds hashes and metadata.

**Tamper-evident audit.** The **AuditTable** is write-once, KMS-CMK-encrypted, and stores only **SHA-256 hashes** of inputs/outputs plus metadata — never PHI. Its DynamoDB stream feeds a **ledger Lambda** that copies every change event into an **S3 Object Lock (WORM)** bucket, where it cannot be altered or deleted within its retention window — making the "immutable audit log" claim provable, not aspirational. *(Two gaps in that claim today — see [what's not done](#honest-status--whats-not-done).)*

## Patient v2 — defence in depth against "helpful hallucination"

An independent clinician review flagged a subtle failure: the patient leaflet had added *standard-of-care* stoma safety-netting (high-output / no-output / blockage red flags) that was clinically sound but **not in the ward-round notes**. Sound advice the responsible clinician didn't document is still a hallucinated instruction to the patient.

Two controls aim to reduce this risk.

- **Prompt v0.6** introduced a rule against adding advice. The [five targeted cold evaluations](evals/EVAL_RESULTS.md#3-summary-results-table) passed that specific rule on v0.6. They do not establish performance on other cases or versions.
- **Patient v2a** uses the generated summary as the only source material for the [second pass](src/generate/app.py#L317-L334). Errors in the summary can carry over. The model can also add unsupported information or change the meaning when it rephrases a condition. See the [design](docs/PATIENT_V2_DESIGN.md).

## Observability — a canary that caught a real bug

A scheduled **canary Lambda** ([`src/canary/`](src/canary/)) replays evaluation scenarios through the *live, deployed path* on two EventBridge schedules: a **3-scenario smoke set nightly at 02:00** (`S14,S16,S18` — the known failure modes) and the **full 18-scenario regression weekly, Mondays at 03:00** (Europe/London). Running the full set nightly was the pre-optimisation behaviour; the split is Lever 1 of [`docs/COST_OPTIMISATION_GUIDE.md`](docs/COST_OPTIMISATION_GUIDE.md) and is restored by setting `CanaryNightlyScenarios=''`. It authenticates as a dedicated synthetic user and drives the same Cognito → API → worker → Bedrock flow a clinician would. It emits **CloudWatch custom metrics** (success rate, latency, throttles, plus a "did the canary even run" heartbeat) that **7 CloudWatch alarms** watch, notifying an **SNS** email topic. **Known issue, resolved 17 Dec 2026:** until then the alarms evaluated but sent no email, because the topic used the AWS-managed SNS key, which CloudWatch cannot use. The topic now uses a customer-managed key that CloudWatch can use, and a test alarm email was received on 17 Dec 2026 ([`docs/WS4-RELEASE-LOG.md`](docs/WS4-RELEASE-LOG.md) row 13; INC-2026-004 closed) — see HAZ-14 in [`docs/WS4-HAZARD-LOG.md`](docs/WS4-HAZARD-LOG.md). The success-rate alarm is a **percentage** threshold (`CanarySuccessThresholdPct`), so it tracks the observed baseline — roughly 15–16/18 on the weekly full run — rather than an idealised 100%, and survives the change in nightly scenario count.

It earned its keep on night one. Two findings the synthetic traffic surfaced that ordinary unit tests could not:

1. **A latent worker-timeout bug.** Firing all 18 scenarios exposed that the generate worker's Lambda timeout was **60s — too short** for a Patient-v2 two-call generation (which the cold-eval clocked at 52–83s). Longer scenarios were killed mid-generation, leaving the job row stuck `pending`. The async 202/poll design means the worker has no API-gateway cap, so the fix was simply raising its timeout to **240s** — but the canary is what made the latent problem visible before it bit a real user.
2. **A self-inflicted Bedrock throttling pattern.** Eighteen simultaneous generations saturated the account's on-demand quota. The canary was reshaped to a **bounded-concurrency sliding window** (representative of real traffic, with a one-time retry on throttles) — which also informs a sensible quota-increase request. Design: [`docs/WAVE3_SYNTHETIC_TRAFFIC_DESIGN.md`](docs/WAVE3_SYNTHETIC_TRAFFIC_DESIGN.md).

That's the point of observability: it doesn't just make traffic, it catches problems your tests don't.

## How it's evaluated

The [rubric](evals/EVAL_RESULTS.md#2-scoring-rubric) covers omission, hallucination, resuscitation-status accuracy, drug reconciliation and patient-version reading age. The middle three dimensions have auto-fail rules. The original 18 synthetic scenarios include adversarial cases. S19 is a separate cold regression case.

This repo deliberately documents what **didn't** work — a portfolio that only shows green ticks isn't credible:

- **A real failure, fixed and verified.** On an adversarial case, an *independent* model with no access to the answer key produced an English-only leaflet for a Polish-speaking patient. Root cause: no prompt rule for non-English speakers. Fix: a translation/interpreter rule; the leaflet now leads with "FOR TRANSLATION — do not hand to the patient untranslated." A complete **failure → fix → verify** loop.
- **The evaluation caught errors in its own answer key.** Run cold (no gold in context), the disciplined model disagreed with five reference answers that Claude had drafted — and the *model* was right (the gold had invented a resuscitation status and asserted unfounded "None known" allergies). The eval auditing its own answer key is itself evidence the safety rules work.
- **Independent clinician review (Run 4).** Eleven specialty-matched review packs went to practising doctors; one returned substantive feedback (the "added-advice" finding above), which drove the Patient v2 work. The portfolio narrative is kept honest: *asked 11, 1 responded, here's what they said and how it was addressed* — not a claim of full clinician coverage.

See the [rubric and run log](evals/EVAL_RESULTS.md). The [cold runner](evals/run_cold_eval.py) sends Markdown fences when they surround the source notes. The S19 replay used a separate input file and verified the submitted bytes against the incident hash.

## Governance & residency

Governance is treated as a first-class deliverable, not an afterthought:

- [`docs/MODEL_CARD.md`](docs/MODEL_CARD.md) — intended use, out-of-scope, model details, safety behaviours, evaluation, known limitations.
- [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) — STRIDE plus AI-specific threats (prompt injection, hallucination, automation bias, gold-error, model drift).
- [`docs/ADR-phase1.md`](docs/ADR-phase1.md) — the architecture decision records (model choice, audit-log schema, region/residency, async pattern, SPA delivery).

**Residency:** all inference and all data at rest stay in **eu-west-2 (UK)**. The one deliberate exception is the **ACM certificate in us-east-1**, because CloudFront reads viewer certs only from there — a documented, defensible boundary rather than an accident.

## Tech stack

`Amazon Bedrock` (Claude Sonnet 4.6) · `Lambda` · `API Gateway (HTTP API)` · `Cognito` · `DynamoDB` (+ Streams) · `S3` (Object Lock / WORM, OAC) · `KMS` (CMK) · `CloudFront` · `Route 53` · `ACM` · `EventBridge Scheduler` · `CloudWatch` · `SNS` · `CloudFormation` (plain) · `GitHub Actions` (OIDC, no stored keys) · `Python 3.13` · `React + Vite + Amplify Auth`

The [CI workflow](.github/workflows/ci-cd.yml) checks tests, the canary corpus and infrastructure templates. Deployment runs on qualifying pushes to `main`. Documentation-only pushes are excluded under the [release procedure](docs/WS4-RELEASE-LOG.md).

## Repository layout

| Path | What it is |
|------|------------|
| [`infra/`](infra/) | All IaC — `template.yaml` (the `discharge-audit` stack), `web-template.yaml` (the `discharge-web` CloudFront stack), plus deploy/bootstrap runbooks |
| [`src/generate/`](src/generate/) | Bedrock worker (+ Patient v2 second pass) and the canonical/packaged system prompt |
| [`src/dispatcher/`](src/dispatcher/), [`src/status/`](src/status/) | The async 202/poll front + poll Lambdas |
| [`src/ledger/`](src/ledger/) | DynamoDB-stream → S3 WORM ledger consumer |
| [`src/canary/`](src/canary/) | The synthetic-traffic canary + bundled scenarios |
| [`docs/`](docs/) | ADRs, model card, threat model, design notes, and this diagram (`architecture.svg` / `.mmd`) |
| [`evals/`](evals/) | Synthetic scenarios, run log (`EVAL_RESULTS.md`), and the cold-eval harness |
| [`tests/`](tests/) | 68 unit tests across the Lambdas (idempotency, anti-spoof, retry-safety, cross-user 404, the canary scorer) — run in ~0.1s |
| [`ui-spa/`](ui-spa/) | The React + Vite SPA (Amplify Auth) |

## Honest status — what's not done

- **Bedrock on-demand quota** reads 25 requests/min (24 Sep 2026; it was 5 in June). The canary still runs at bounded concurrency (4); its success baseline needs re-measuring at the new quota — see [`docs/BEDROCK_QUOTA.md`](docs/BEDROCK_QUOTA.md).
- **Deferred hardening:** a CloudFront WAF and access logging are scoped but not yet deployed.
- **Patient v2b** — regenerating the leaflet from the clinician-*edited* summary via a review-gated endpoint — is the documented follow-on to v2a.
- **The clinician review-gate UI** — an explicit sign-off that flips `draft → reviewed` (and a visible reading-level indicator) — is designed but not yet wired into the deployed SPA, which currently renders the three drafts for review without capturing the sign-off.
- **Clinical safety position** *(added 18 Sep 2026; counts updated to safety case v1.4, 30 Nov 2026)*: the DCB0129 safety case ([`docs/WS4-SAFETY-CASE.md`](docs/WS4-SAFETY-CASE.md)) finds the system **safe as a synthetic-data demonstration and NOT released for clinical use** — two residuals at Unacceptable, 19 of 24 hazards Open, three non-conformances against the standard (four at v1.0; one closed 27 Sep 2026). The review gate above is the main reason; it is scheduled after the agentic rebuild (Dec 2026).
- **Write-once is only partly enforced at the IAM layer** *(updated 30 Nov 2026; this line still described the pre-27 Sep state)*. Since the W1 change set (27 Sep 2026), `dynamodb:Attributes` whitelists limit which audit fields an `UpdateItem` can touch, so a hash or user ID cannot be rewritten. Value transitions are enforced in code, not IAM, and the worker keeps `PutItem` for the legacy smoke-test path (removed at the W11 cut-over), which can overwrite a whole row. Overwrites are therefore **detected, not prevented**: the stream copies old and new images to the WORM ledger, retained for **183 days in Governance mode** (pinned in CI; the template default is 1). Compliance mode is required for any real deployment ([`docs/WS3-DPIA.md`](docs/WS3-DPIA.md) Annex C.3 and R-04).
- **Cognito MFA is optional, not enforced**; enforcing it needs a canary sign-in redesign (Jan 2027).

## Privacy notice for clinicians

If you sign in and generate drafts, your use is recorded against your account (never your notes). What is recorded, why, for how long, what it will not be used for, and where this demonstration still falls short: [**`PRIVACY-NOTICE.md`**](PRIVACY-NOTICE.md).

## Reporting a safety concern

If you think an output of this system could have harmed, or could harm, a patient — or you have
found a way it can produce unsafe content — report it. Every report is logged in the
[Safety Incident Management Log](docs/WS4-SAFETY-INCIDENT-LOG.md) and assessed by the Clinical
Safety Officer against the [hazard log](docs/WS4-HAZARD-LOG.md).

- **No personal information in the report:** open a [safety incident issue](https://github.com/shinatxo/ai-discharge-summary/issues/new?template=safety-incident.md).
- **Anything that might identify a person, or that should not be public:** email
  **shinaoguntoye@hotmail.co.uk** with "Safety incident" in the subject.

This system must only ever receive synthetic notes. **If real patient information has been entered,
that is itself a reportable incident** — email, do not open an issue, and do not paste the notes.
The target is to acknowledge reports within **two working days**. The
[incident log](docs/WS4-SAFETY-INCIDENT-LOG.md#5-key-performance-indicators-ig-v32-72)
records performance against that target.

## Disclaimer

This is a portfolio demonstration. It is **not a medical device**, carries no CE/UKCA marking, has no regulatory clearance, and must not be used in clinical care or with real patient data. Every output is a draft requiring review and sign-off by a qualified clinician who remains responsible for the discharge summary.
