# Architecture decision records

## Where each ADR lives

| ADR | Decision | Where |
|-----|----------|-------|
| ADR-001 | Foundation model: Claude on Amazon Bedrock | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-002 | DynamoDB audit-log schema (hash-only, immutable) | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-003 | Region strategy: single-region eu-west-2 | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-004 | Front door: HTTP API (v2) + Cognito JWT authoriser | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-005 | Async `202 + poll` pattern with client-supplied idempotency | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-006 | Static SPA delivery: one CloudFront distribution, two origins | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-007 | Retention and expiry of generation records | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-008 | The serverless substitution | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-009 | The agentic pipeline: named steps, step traces, a review-gate seam, a branch-isolated build | [`docs/ADR-phase1.md`](../ADR-phase1.md) |
| ADR-010 | The step 7v verifier | Not committed (see below) |
| ADR-011 | WS7: scheduled re-evaluation and drift alarms (Proposed, 16 Nov 2026) | [`ADR-011-ws7-scheduled-eval.md`](ADR-011-ws7-scheduled-eval.md) |
| ADR-012 | Step 5a fail-safe: an unsupported change tag or "documented" basis is marked unverified (Accepted, 3 Dec 2026) | [`ADR-012-5a-failsafe.md`](ADR-012-5a-failsafe.md) |
| ADR-013 | The clinician review gate: five gated units, a write-once `REV#` record per decision, hand edits re-rendered by code (Accepted, 4 Dec 2026) | [`ADR-013-review-gate.md`](ADR-013-review-gate.md) |
| ADR-014 | Validate protected facts before parallel composition and recheck the outputs before patient composition (Proposed, 16 Dec 2026) | [`ADR-014-protected-facts.md`](ADR-014-protected-facts.md) |

ADR-001 to ADR-009 stay where they are in `docs/ADR-phase1.md`. They are not moved or copied
into this folder.

**ADR-010 is taken.** It is the step 7v verifier, built 4–5 Nov 2026, stopped at its dev gate
and not adopted. Its text is a local draft at `docs/_local/ADR-010-DRAFT.md`. It is not
committed, and `docs/_local/` cannot be read from a locked Claude or Codex session.

**ADR-011 is the WS7 design** and nothing else. It is a design with Status: Proposed. Slice 1, the
offline comparator, is built, and so are parts 1 to 4, part 5a and part 6 of slice 2 (the client
wrapper and the reservation; the claim, the ledger, the match check and the run manifest; the
follow-ups from the reviews of PR #4 and PR #6; the run summary and the candidate baseline; the
entrypoint's scheduled run and Thursday check, with the comparator call and publishing; the
image changes: the commit as a build argument, `evals/calibration` kept out, and a default
command of the nine WS7 test files). Part 5b (the manual modes and the resolve command) is not
built. Of slice 3, the stack's template (`infra/eval-template.yaml`), the hand-deploy runbook
(`docs/WS7-RUNBOOK.md`) and the guarded push script are written and tested offline. No image has
been pushed to a registry; nothing is deployed or run.

**CSO rulings are not ADRs.** Each is a row in [`docs/WS4-CSO-DECISION-LOG.md`](../WS4-CSO-DECISION-LOG.md).

## Adding a new ADR

- ADR-012 through ADR-014 are taken. New decisions take **ADR-015 onward**.
- One decision per file, in this folder: `docs/adr/ADR-015-<short-name>.md`.
- Each file has four sections: **Status**, **Context**, **Decision**, **Consequences**.
- Add a row to the table above in the same PR.
- The ADR goes in the same PR as the code it describes.
