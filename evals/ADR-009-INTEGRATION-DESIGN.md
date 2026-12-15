# ADR-009 integration proposal · validate before parallel composition

**15 December 2026 · Design for engineering and CSO review · Synthetic only**

## Status

Proposed against [development revision c042fc9][revision]. This is a review
artifact on draft PR #30. It changes no runtime, prompt, accepted ADR, safety
record, review decision or pipeline version. The [executable example](adr009_preflight.py)
tests scheduling with ten invented controls. It cannot adjudicate free text.
Both incidents remain open under the [existing restrictions][notice].

## Context

The [step 3 verifier][validate] checks quote occurrence. A supported quote
can accompany an unsupported value, and one citation can cover a line with
several statements. Section position supplies a `fact_id`, never authority
for a claim. [Step 6][compose] can see flagged items and generates A and B
in one call. Checking A afterwards cannot protect B within that call.

The [coordinator][order] currently submits 5a and 6 together. Its structural
`_preflight` runs **after** 6 and can start 7 while 5a is still in flight.
Placing validation inside 5a leaves 6 exposed. Waiting until assembly leaves
both composition calls exposed.

## Decision proposed

Retain [ADR-009 parallelism][parallel] for independent work only. Add a
synchronous code step **03a** and a second check when the workers join.
No extra model call, repair prompt, fallback to an older path or partial draft.

```mermaid
flowchart TD
    G["01 guard → 02 extract → 03 verify citations"] --> V{"03a validate source and roles"}
    V -->|reject| X["Fail job · no result or review record"]
    V -->|admit| R["03b retrieve → 04 route → 05b select"]
    R --> M["05a reconcile"]
    R --> C["06 compose A and B with protected slots reserved"]
    M --> J{"06a · Both finished and both outputs valid?"}
    C --> J
    J -->|no| X
    J -->|yes| A["08a assemble and verify A and B"]
    J -->|yes| P["07 rewrite from checked A prose only"]
    P --> F{"08b verify C and all final bindings"}
    A --> F
    F -->|reject| X
    F -->|pass| W["Existing trace, storage and ADR-013 review requirements"]
```

### 1. Make admission a prerequisite for submission

Register `validate_protected_facts` at `03a` as a [JSON code step][registry].
Call it through `r.step` in `_phase_a` immediately after `validate_facts`,
before `retrieve_evidence`. The coordinator can submit the phase itself.
It must await **successful completion** of that phase before submitting
either `reconcile_medications` or `compose_clinical`.

| Boundary | Contract |
|---|---|
| Inputs | Bind the [guard][guard] digest of the exact UTF-8 input, physical line index including blanks, flags, step 3 grouped facts, checks and coverage to this job and the versioned rule set. Independently compare with the dispatch digest. |
| Evidence | Resolve each protected claim to subject, role, polarity, time, condition, exact span and permitted section. Verify the value independently of the extraction. Compare the complete required set against the source, including omissions. Preserve both sides of conflicts. |
| Success | Return a fresh validated facts projection, typed protected slots, confirmation markers, evidence references and source, rule and plan hashes. No raw step 3 object may bypass this output. Hash a canonical versioned representation. Rebuild separate inputs for each consumer. |
| Failure | Raise a fixed-code `StepError` **inside** the registered step. A normal return containing a blocked flag counts as success to [the runner][runner]. Stop before 03b, 04, 05b, 5a, 6, 7 or assembly. Only extraction can already have consumed inference. |

The minimum proposed rule set follows the [corrective actions][actions].

- **Context and attribution.** Keep history, absence, uncertainty and exclusion
  distinct. A supporting observation cannot authorise a diagnosis or an action.
  Require an independent source link for each action and its rationale.
- **Reconciliation.** Bind a change to one subject and the correct time.
  Preserve holds and conditions. A prior amount cannot fill a current slot
  without an explicit source link. Keep both interruptions in scope.
- **Responsibility.** Bind arranging and reviewing separately. Do not promote
  an unassigned task into an assigned one.
- **Missing information.** An explicitly permitted unknown becomes a typed
  confirmation with a null value. A required fact missing from extraction,
  ambiguous binding, unsupported assertion, inconsistency or unclassified
  protected content stops the job. An empty field cannot establish absence.
  Keep existing contradiction, resuscitation and advice controls intact.

**Unresolved dependency.** Step 3 has no independent source-role inventory.
The annotated fixture map supplies one for the experiment only. A runtime
validator needs reviewed recognition rules that identify both required claims
and their evidence from source, including across sections. Never use the
provisional reference, generated prose, a second model or a fixture lookup
as runtime authority. Block unsupported input classes. Do not enable the path
until coverage and false blocks have been evaluated independently.

### 2. Restrict what can be composed, then join

1. Feed 03b, 04 and 05b the validated projection. Preserve the existing
   restricted evidence access of 5a and the [ADR-012 marks][marks]. Keep
   protected values out of 6's free-writing context. Reserve typed references
   for code rendering. Neither 6 nor 7 receives notes or quotes.
2. Require a constrained output for protected sections. Code expands only
   allowed references. Enforce subject, section, multiplicity and per-part
   inclusion, including omissions and negative qualifiers. Preserve the
   existing code-owned blocks. A reference beside arbitrary prose cannot
   authorise that prose. Reject unsupported restatements anywhere in A or B.
   If independent free text cannot be separated reliably, withhold that
   path until a constrained representation exists.
3. Remove the 6-only trigger for 7. Wait for **both** successful results.
   Retain the step 6 structural check. Submit one registered code step
   `06a validate_composition` under the coordinator's deadline watch.
   It checks 5a against the plan, then A and B separately against the plan
   and reconciliation. Reject stale or extra claims, swapped roles and
   contradictions with the plan. An ADR-012 mark cannot authorise an
   unsupported value. Return only checked inputs for the next two steps.
   The coordinator must observe success and recheck cancellation and the
   deadline before submitting either task, even on simultaneous completion.
4. Only then allow 7 and 8a. Give 7 checked A prose through the existing
   patient input boundary. Leave protected fields for code. At 8a and 8b
   recheck projections, rendered protected spans, source and plan hashes,
   C against A, confirmation markers and the existing safety-net checks.
   No new facts in C. Any failure invalidates the whole result.

### 3. Contain failures and preserve review

- Proposed fixed errors include `source_mismatch`, `unverified`, `unmapped`,
  `missing_role`, `unsupported_value`, `join_mismatch` and `stale_plan`.
  Cancel outstanding work, drain in-flight calls and account for them.
  Preserve [failed META and no bundle][outcome] and [delivery not written][worker].
  A failed admission creates no results, review units or override option.
- [The trace writer][trace] stores inputs and outputs. Apply an explicit
  allowlist to **both** on new checks before persistence. Retain fixed codes,
  counts, identifiers, versions, digests and timing only. Never log values,
  quotes, notes, free-form errors or proposed drafts. Test required write
  failures and timeouts. Version the changed trace and stored schema.
- For successful jobs, keep the [five ADR-013 decisions][review]. Persist
  protected bindings with the versioned result for deterministic re-render,
  never reconstruct from a trace. On edits revalidate protected spans and
  recompute affected document hashes. Preserve [decision invalidation][edits],
  including edited documents bound to both step units. Reject stale writes.
  Do not reuse an older C after a dependency changes without revalidation.
  An older record cannot silently acquire the new guarantees.

## Consequences and verification

The additional wait can increase latency when 5a finishes last. Measure both
completion orders, deadlines, trace size, coverage and false blocks before
considering rollout. The proof below makes no runtime timing claim.

```sh
python -m pytest tests/test_adr009_preflight.py -q
```

The [tests](../tests/test_adr009_preflight.py) simulate the grouped shape at
the pinned revision for H1–H4, M1–M4 and F1–F2. Each fixture has one physical
line, one exact citation per role and no populated auxiliary channels. These
constraints deliberately exclude other cases. The harness checks the pair
of submissions, both completion orders, tampering with unchanged digests,
and whether 7 was submitted. Step 7 gets an empty scheduling token because
the fixtures have no ordinary prose. No runtime imports, concurrency timing,
rendering, Bedrock, S19 generation, scoring or acceptance credit.

| Required before a development trial | Evidence to obtain |
|---|---|
| Independent plan review | Agree protected coverage, permitted confirmations, hard stops, review edits and latency budget. After authorisation, use a separate `task/` branch targeting `feat/agentic-pipeline` and the [next available ADR][index]. |
| Runtime contract tests | Use actual guard, validator, registry, coordinator and worker with synthetic wire fixtures and stubbed models. Assert zero downstream submissions on rejection, including trace failure, deadline and cancellation. Force both completion orders, late failure and stale edits. Check no leaked content or partial result. |
| Evaluation parity | [The harness][harness] has its own order. Update `STEP_ORDER`, failure keys, path metadata and the shared early block before either optional worker. Require the same join for 7. Label partial diagnostics separately. Keep intentional rejection tests out of WS7 because [one failed generation stops scoring][ws7]. |
| Provenance and release | Runtime changes alter [pipeline_version][version]. Bind any external rules to the version, obtain a matching [WS7 manifest and baseline][baseline], and retain old evidence separately. Leave frozen scoring and patient components untouched. Apply the [existing independent validation and post-fix requirements][actions] before release. |

[revision]: https://github.com/shinatxo/ai-discharge-summary/commit/c042fc9464b256981a43e9e861e09aca6b7bbdbb
[notice]: https://github.com/shinatxo/ai-discharge-summary/issues/28
[actions]: ../docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification
[parallel]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/ADR-phase1.md#L1288-L1298
[guard]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/guard.py#L63-L83
[validate]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/validate.py#L1-L23
[compose]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/compose.py#L1-L36
[order]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L433-L499
[registry]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/registry.py#L42-L89
[runner]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L385-L415
[trace]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L351-L366
[outcome]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L535-L563
[worker]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/app.py#L390-L405
[version]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L156-L166
[marks]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/adr/ADR-012-5a-failsafe.md
[review]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/adr/ADR-013-review-gate.md#L57-L68
[edits]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/adr/ADR-013-review-gate.md#L162-L179
[harness]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/evals/run_pipeline_eval.py#L190-L242
[ws7]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/evals/ws7_entry.py#L1202-L1210
[baseline]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/adr/ADR-011-ws7-scheduled-eval.md#L1033-L1057
[index]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/docs/adr/README.md#adding-a-new-adr
