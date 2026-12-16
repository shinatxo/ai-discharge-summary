# ADR-014 · Validate protected facts before parallel composition

## Status

**Proposed · 16 December 2026 · Synthetic development and testing only**

Shina Oguntoye, CSO, approved [design decisions D1–D5][decisions] on
16 December following the [15 December review][reviewed] of the ADR-009
integration at [c042fc9][base]. The decision numbers here refer to this design
and are independent of the evaluation rubric.

Implementation requires separate authorisation. Keep this proposed ADR and
its index entry with the future implementation PR into `feat/agentic-pipeline`.
This proposal changes no runtime, prompt, scorer, pipeline version, hazard
rating or release status. INC-2026-001 and INC-2026-002 remain open under
the [synthetic demonstration restrictions][notice].

## Context

The [incident evidence and corrective actions][actions] identify failures of
source attribution and of preserving the intended use of a value. The
observations came from the released configuration. There is no incident
reproduction on the development pipeline in this review.

[Step 3][verify] can verify a quote even when the associated assertion
misinterprets the source. It cannot show that all required information was
extracted. [ADR-012](ADR-012-5a-failsafe.md) preserves and marks entries
that fail certain checks. A mark cannot establish support for a value.

[The coordinator][order] starts 5a and 6 together. Step 6 writes A and B
in one call. By the time a check inside 5a detects a problem, both parts
may already contain it. Step 7 can also start before 5a completes.
[ADR-013](ADR-013-review-gate.md) provides review and edit controls after
generation. A protected claim can still be contradicted in other prose.

## Decision

Preserve ADR-009 parallelism for independent work. Insert two mandatory
code checks, with no additional model calls. The checks apply to every
generation in scope, including the evaluation path.

### D1 · Validate source support and coverage

Derive the required facts independently from the original source. Bind each
protected claim to its subject, role, exact evidence, polarity, time,
conditions, quantities, qualifiers and permitted sections. Verify what was
extracted and what was omitted. A positional ID or a matching citation alone
cannot establish support. Preserve established, absent, uncertain and
excluded states separately.

Cover diagnoses, history, investigations, medication reconciliation,
conditional instructions, follow-up intervals and responsibilities, GP
actions and their rationales in all applicable parts. Retain existing
contradiction, resuscitation and safety-net controls. For every interruption,
require explicit support for carrying forward historical details. A previous
value on its own cannot authorise a new instruction.

### D2 · Restrict confirmations to identified gaps

Permit a review task with a null value only where the underlying plan is
supported and one of these gaps exists.

- Reconcile unclear continuation of documented historical use.
- Ask the prescriber to confirm each missing dose or frequency for an
  authorised restart.
- Request confirmation of an unidentified responsible prescriber without
  assigning one.
- Confirm responsibility for arranging a documented follow-up and reviewing
  its result separately.

Keep the task clinician-facing. Never suggest a value, convert a request
into a patient instruction or infer a fact from undocumented history.
An omission of required source information must fail validation.

### D3 · Require both checks and stop on failure

| Point in the pipeline | Required behaviour |
|---|---|
| 03a, immediately after 03 | Register `validate_protected_facts` as a code step in the serial phase. Bind the dispatch and guard digests, physical line index, flags, grouped facts and rule version. Check D1 and D2. Require success before 03b, 04, 05b or any submission of 5a or 6. |
| Parallel 5a and 6 | Use only the validated plan and permitted evidence for each task. Keep protected values out of free composition. Reserve typed references for code rendering. Steps 6 and 7 receive neither notes nor quotes. |
| 06a, after both workers succeed | Register `validate_composition` as a code step. Retain structural checks. Check reconciliation against the plan, then A and B separately against both. Require success before submitting 7 or 8a, even if both workers finished together. |
| 7, 8a and 8b | Give 7 checked A prose only. Recheck protected spans, conditions, omissions, duplicates, conflicting restatements, confirmation state and source and plan hashes at assembly. Preserve the existing safety-net checks. C must add no facts to A. |

Preserve both independently supported sides of a genuine conflict in a
controlled block when safe. Never select a side or generate a dependent action.
Stop if either side cannot be established or the conflict cannot be represented
safely. Block unsupported input classes and unconstrained prose that could
bypass the checks.

Unsupported claims, wrong attribution, ambiguous evidence, missing required
facts, stale input, failed validation, cancellation or deadline expiry fail
the whole generation. Raise fixed-code errors within registered steps. Cancel
pending work, drain and account for in-flight calls, and preserve failure
reporting. No repair prompt, bypass, fallback generation, partial output,
result or review record may follow a failed generation.

### D4 · Preserve clinician decisions and invalidate affected reviews

Keep the ADR-013 decisions for 5a, 5b, A, B and C. Require explicit resolution
of every applicable safety-critical confirmation before an affected document
can be finalised for release. Ordinary acceptance cannot clear a task.
Administrative placeholders retain their existing treatment.

Attribute clinician amendments separately from source-verified facts.
The review function has no access to the original notes. Recheck stored
bindings, protected content and surrounding prose after permitted edits.
If safe correction is unavailable, require a fresh generation or manual
completion. A change to a protected assertion invalidates every dependent
decision, including those for B and C after a relevant A edit, even where
the dependent text is unchanged. Revalidate each affected document and
require a fresh decision. Preserve stale-write and finalisation checks.

### D5 · Keep existing limits

Retain the [worker deadline][deadline] and [request limits][limits].
The 270-second internal ceiling may be shortened by time already spent or
the 30-second reserve within the 300-second Lambda timeout. Keep the
10-second start margin. A 60-second patient request needs at least 70 seconds
remaining. Recheck cancellation and the deadline before scheduling dependent
work. Never skip a check to finish sooner.

## Consequences

- **Evidence still needed.** The [offline exercise][tests] uses ten invented,
  hand-annotated controls and simulated workers. It tests ordering. It does
  not establish independent interpretation of free text, omission detection
  on unrestricted input, rendered fidelity or runtime performance. Validate
  source recognition independently and retain supported positive cases.
- **Runtime and review tests.** Use synthetic wire fixtures with stubbed
  models on the actual coordinator. Prove zero downstream submissions on
  03a rejection, both completion orders, late failure, cancellation, trace
  write failure and simultaneous completion. Test safe conflicts, unresolved
  tasks, substituted values, duplicate prose and stale dependent decisions.
- **Trace and storage.** Explicitly restrict both inputs and outputs of new
  trace records to fixed codes, identifiers, counts, hashes, versions and
  timing. Keep review bindings in versioned results under the existing
  retention controls. Never reconstruct review state from traces.
- **Performance.** Before rollout, review median, 95th and 99th percentile
  generation times, added reconciliation wait, timeouts, cancellations,
  false rejections and unsupported input rates. Defer further targets until
  measured.
- **Evaluation and release.** Apply the same checks to the separate
  [evaluation runner][harness]. Keep deliberate rejection tests outside
  [WS7](ADR-011-ws7-scheduled-eval.md). Version the rules and secure a
  matching baseline for any changed pipeline. Preserve independent clinical
  validation, incident-specific regressions, hazard reassessment and
  separate CSO release review under the [existing criteria][actions].

[decisions]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/evals/ADR-009-INTEGRATION-DESIGN.md#cso-decision-record
[reviewed]: https://github.com/shinatxo/ai-discharge-summary/blob/22b26424ad54f82ae71c19ea2da7d01a7d669a09/evals/ADR-009-INTEGRATION-DESIGN.md
[base]: https://github.com/shinatxo/ai-discharge-summary/commit/c042fc9464b256981a43e9e861e09aca6b7bbdbb
[notice]: https://github.com/shinatxo/ai-discharge-summary/issues/28
[actions]: https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification
[verify]: ../../src/generate/pipeline/validate.py#L1-L23
[order]: ../../src/generate/pipeline/orchestrate.py#L433-L494
[deadline]: ../../src/generate/app.py#L152-L160
[limits]: ../../src/generate/pipeline/orchestrate.py#L89-L97
[tests]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/tests/test_adr009_preflight.py
[harness]: ../../evals/run_pipeline_eval.py#L190-L242
