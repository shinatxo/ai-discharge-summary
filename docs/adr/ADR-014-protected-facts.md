# ADR-014 · Validate protected facts before parallel composition

## Status

**Proposed · 16 December 2026 · Synthetic development and testing only**

Shina Oguntoye, CSO, approved [design decisions D1–D5][decisions] on
16 December following the [15 December review][reviewed] of the ADR-009
integration at [c042fc9][base]. The decision numbers here refer to this design
and are independent of the evaluation rubric.

On 16 December the CSO separately authorised implementation starting with
03a and offline failure tests. This PR implements that bounded step and
changes `pipeline_version`. The worker generation path, prompts, scoring
and release status remain unchanged. INC-2026-001 and INC-2026-002 remain
open under the [synthetic demonstration restrictions][notice].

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

### CSO review of step 03a

On 16 December 2026 Shina Oguntoye, CSO, approved the following six
rulings after reviewing [the first offline implementation][first].
They govern continued offline synthetic engineering. ADR-014 remains
proposed. Downstream composition, clinical validation, risk acceptance
and release require separate decisions.

| ID | Approved boundary |
|---|---|
| 03A-01 | Keep recognition bounded. Use the evidence role and subject to distinguish established history, explicit lack of documentation, uncertainty and exclusion. A field status records whether a statement exists. It cannot establish a positive finding. |
| 03A-02 | Require positive identification of each responsible entity from a closed set of invented team identifiers. For an allowed gap create a separate clinician-only null task. Reject unknown, ambiguous or conflicting designations. |
| 03A-03 | Require a single plausible antecedent or a tested explicit individual link. Never choose among tasks, items or conditional instructions by proximity. Keep independently scoped interruptions separate. |
| 03A-04 | In extracted values only, permit outer and repeated ordinary whitespace preserving token boundaries and omission of one terminal full stop on a complete statement. Allow independently bound rows to move within a section. Preserve exact evidence, offsets and ID checks. Rebuild canonical facts from the source. No further punctuation or meaning changes are permitted. |
| 03A-05 | Extend recognition conservatively to explicit withholding without a restart and genuinely undocumented information. Preserve silence without inferring a negative or adding an instruction. Use only D2 confirmations. Reject extraction omissions and unrepresentable conflicts. |
| 03A-06 | Keep the current deadlines and apply the verification criteria below. Require separate CSO review before enabling downstream composition. |

The original review found unsupported assignments from unknown labels and
from reversing two candidate tasks. Removing only final punctuation also
caused false rejections. A late final trace write could record completion
even when the coordinator returned failure. These are regression cases.

**Verification criteria.** Retain all 13 original positive controls and
five expected rejections. In the expanded challenges require zero unsupported
assignments, accepted substitutions, omissions or duplicates. Check the
specific null tasks for every permitted gap. Accept each permitted format
and reject tested material changes. Require zero downstream submissions
or released outputs on failure. Missing, late or contradictory final
evidence earns no credit. Wider synthetic coverage needs independent
review of positive and negative cases. Passing the engineering checks
alone cannot authorise progression.

### CSO verification review of step 03a

On 16 December 2026 Shina Oguntoye, CSO, approved all six verification
rulings below after reviewing [revision 3887b25][review-v2]. The
[36 original controls][controls-v2] passed at that revision. Additional
in-memory synthetic challenges exposed defects beyond those controls.
The earlier results remain evidence for the exact cases exercised.

| ID | Decision |
|---|---|
| 03A-V1 | Accept the demonstrated offline engineering controls only within the tested scope. No general clinical effectiveness or incident resolution follows. |
| 03A-V2 | Require positive identification of every protected subject. Preserve supported polarity and uncertainty. Block unsupported subjects before assigning actions or creating confirmation tasks. |
| 03A-V3 | Separate historical use, inpatient interruption, discharge disposition, restart authority and discharge-list evidence. Preserve unresolved continuation independently. Require source support for list status. Keep source inputs fixed and version extraction changes. |
| 03A-V4 | Verify the returned plan against this job, source, dispatch and guard digests and rule version before accepting the handoff. Stop the whole check on a crossed or stale plan even where counts and internal hashes are valid. |
| 03A-V5 | Keep existing budgets. Require completion strictly before the deadline and evidence from the current execution window. Withhold success for stale, future, replayed or contradictory evidence. |
| 03A-V6 | Withhold approval for downstream progression. Continue corrective engineering and offline verification of 03a only. Return to the CSO for further evidence review before connecting composition or implementing 06a. |

The V2–V3 findings concerned source interpretation and the representation
of plan evidence. For V4–V5 the review deliberately injected crossed plans
and shifted timestamps and simulated the deadline boundary. No draft was
generated. These are development verification defects. Any wider incident
or risk decision remains with the CSO. The ADR remains proposed and both
incidents remain open.

### CSO review of step 03a version 3

On 16 December 2026 Shina Oguntoye, CSO, approved **03A-W1 through
03A-W6** for [revision 3341358][review-v3]. This is partial engineering
acceptance. ADR-014 remains proposed. Independent clinical validation,
acceptance testing and release review remain outstanding.

| ID | Decision |
|---|---|
| 03A-W1 | Accept the demonstrated recognition and evidence preservation only within the tested synthetic grammar. Require wider recognition and independent review. |
| 03A-W2 | Reconcile each item before asserting list completeness. Stop on unresolved mixed cases. Keep timing contexts separate. Test corroboration, missing evidence and contradictions in both source orders. |
| 03A-W3 | Accept the demonstrated handoff and timing corrections. Retain the budgets. Before independent validation, freeze a versioned manifest identifying each source, extraction, expected outcome and rule version, including rejections. |
| 03A-W4 | Complete the [Run 4 competency record and recruitment process][competence] before another clinical round. Verify competence, independence, prior exposure and conflicts at recruitment. Obtain consent for credentials and coded feedback. Keep identity, credentials and permissions private. Bring any unresolved gap back to the CSO. |
| 03A-W5 | Approve the blind, source-first clinical review protocol below. Require independent adjudication evidence for both positive and negative cases. Resolve safety-critical discrepancies before progression. |
| 03A-W6 | Permit offline corrections, regression tests and review preparation only. Return to the CSO before connecting composition or implementing 06a. Both incidents remain open. No risk acceptance or release is authorised. |

**Evidence at the decision.** All [50 proposals][controls-v3] produced
the expected offline outcomes across five runs. They cover **44 distinct
sources**. Additional in-memory challenges combined an immediate restart
with a list entry across four identifiers and both source orders. Version
3 accepted all 24 different-item combinations as `listed` and rejected
all eight corroborating combinations. An entry for one item could mask a
gap for another. No draft was generated. Another in-memory check exchanged
two negative fixtures with the same expected rejection without changing
the printed report. These findings prompted W2 and W3.

**Independent review protocol.** A suitable clinician uninvolved in the
source, reference, controls or grading reviews the 44 sources once each
in blind order. Hide original labels, proposals, expected answers and
prior findings. Preserve dated, coded assessments of subject, polarity,
timing, conditions, quantities, owners, gaps and reasons to stop. Then
provide all 50 proposals and interpretable plans or rejection reasons
for comparison. Include unseen positive and negative cases covering
mixed items, uncertainty, ownership, wording and failure behaviour.
Keep them separate from development until rules and expectations are
frozen. Keep proposals sharing a source together.

Require zero accepted unsupported assertions, material omissions or
substitutions, unsupported assignments, incorrect confirmations or
downstream submissions on failure. Investigate every false rejection
and account for any loss of supported cases. Preserve original findings,
dissent and CSO dispositions. Recheck affected controls after corrections
and resolve all safety-critical disagreements before progression.
Approval of this protocol supplies no independent findings. [CAPA-07
and incident-specific acceptance tests][actions] remain separate,
including [S19][s19-review] and [S3][s3-review] reference validation
before scoring.

## Consequences

### Implemented offline on 16 December

Run `python evals/check_protected_facts.py` from the repository root. It
loads the [invented controls](../../evals/scenarios/adr014-controls.json).
Each carries a digest, fixture extraction and explicit list status.
The [offline entry](../../src/generate/pipeline/orchestrate.py) uses the
real coordinator, guard, step 3 and registered code step 03a. It has no
model clients. It bypasses extraction and stops before retrieval even on
success. The worker and scheduled evaluator cannot enable this path.
Successful checks provide counts, rule version and plan digest only.
The full plan stays in memory. The separate offline trace schema records
no source or extracted text and identifies its outcome as `source_check`.

[The validator](../../src/generate/pipeline/protected.py) recognises a
bounded synthetic sentence grammar. Every nonblank sentence after the
synthetic marker must match a supported group. It derives roles, offsets,
values, qualifiers and confirmation tasks from the original lines before
comparing the entire annotated extraction, including unused channels.
Rule set `synthetic-03a-v4` allows one exact, single-line citation per
item. Within-section row order can vary after positional IDs have been
checked. The comparison permits spaces, tabs, CR and LF in extracted
values at the boundaries and between existing tokens. Source punctuation,
quotes, physical positions and digests are preserved in the returned plan.

- Event, condition, item, task and index identifiers are from separate
  closed synthetic vocabularies. Unsupported negatives, names and
  uncertainty forms stop validation before any dependent action.
- A silent background has no slot. A statement about missing information
  has its own evidence and typed role. Neither supports a positive finding.
- The only invented team codes are `Cedar`, `Delta` and `Opal`. Silence or
  an explicitly supported gap leaves the relevant responsibility unassigned.
  Once two follow-ups are in scope, any unqualified owner clause, including
  an explicit gap, stops the check. Individually named links across multiple
  follow-ups remain unsupported. There is no real-world identity check.
- Each interruption must name the same item as its prior record. An
  explicit hold at discharge supplies a disposition. A hold limited to the
  admission leaves continuation unresolved. Neither authorises a restart.
  A bare restart requires a unique matching timing context. Where two
  timings differ, each can have its own missing details. A second block
  with details must give a complete new set after a complete first set
  or a first block ending with an explicit unspecified dose. Partial
  second sets and competing timing contexts stop validation.

### Verification changes in version 3

**Recognition and extraction.** The [version 2 controls][controls-v2] retain
their source strings, input digests, line references, quotes and value
overrides. Of the 57 reclassified rows in 16 controls, seven describe
inpatient treatment and 50 carry separate instruction evidence. The
fixture supplies an explicit expected discharge status independently of the
number of rows. Only an explicit list entry can establish `listed`. The
other supported state, `not_documented`, leaves the list empty. The plan
retains supported disposition and restart information in separate slots.
The grammar rejects unsupported status forms and conflicting item groups.

The offline coordinator removes the fixture-only `instructions` array
from a copy before calling step 3. These rows bypass ordinary step 3.
Step 03a checks each against the independent source inventory using the
same citation verifier plus exact quote, line, coverage and value checks.
Only source-derived slots survive. Step 3 may report a line covered only
by this channel as uncited. The normal extraction prompt and schema are
unchanged. A production representation for these instructions remains
undecided and requires separate review.

**Plan handoff.** The registered step and its receiving coordinator both
check the job identifier, exact source digest, dispatch digest, guard
digest, rule version and plan integrity. A separate digest binds the job
to the reproducible content hash. These hashes detect mismatches. They
provide no authentication. Each positive control pins its expected content
hash for version 3, including subject, evidence, typed roles and null tasks.
Review any change to those expectations before updating a hash.

**Timely evidence.** The [offline checker](../../evals/check_protected_facts.py)
allocates a fresh job identifier and requires four acknowledged writes.
It checks the callback, return value, ordered step traces and final metadata
against the case, job, expected counts, versions, outcomes and zero model
requests. It brackets the run with wall-clock readings and allows one
millisecond for timestamp precision. The monotonic five-second offline
budget is strict, including the final write and evidence check. Recorded
completion alone cannot establish success. The D5 worker limits are unchanged.

**Regression coverage.** The [source tests](../../tests/test_pipeline_protected.py)
exercise 19 positive and 31 rejection controls. They challenge each of
72 required claims with omission, substitution, duplication and an invalid
citation. Additional tests inject crossed plans, stale jobs, shifted
timestamps, unacknowledged writes and exact-deadline completion. The
[worker tests](../../tests/test_worker.py) inject all 31 expected rejections
and a replayed plan to check that no result is stored or exposed. These
controls remain synthetic engineering evidence pending independent review.

**Limits.** Unsupported prose, conflicts and other populated auxiliary channels
are rejected in this slice. Faithful paraphrases may fail. This grammar
does not establish general source understanding. Safe conflict rendering,
wider recognition, independent clinical validation, protected downstream
composition, 06a and changes to final review are outstanding. The ordinary
worker and evaluation runner still have their previous behaviour. No
clinical score, acceptance credit or safety claim follows from these tests.

### Version 4 candidate for offline review

**Item reconciliation (W2).** Without a list the existing instructions
and allowed null tasks remain separate from list status. With a list,
each immediate restart requires its own unique matching entry, an
independently supported amount, frequency and prescriber. An explicit
link to the prior amount may supply the amount where unambiguous.
The list cannot fill a gap. Reject a different amount, duplicate,
unmatched immediate restart or an entry conflicting with a disposition.
A prior record or an inpatient interruption alone cannot corroborate
an entry for the same item. A conditional restart remains distinct.
Unrelated items retain their own tasks.

The validator examines the whole source for competing holds in the same
timing context. Before this revision a later hold could escape that check.
With a bare restart, either order now stops. Without restart authority
separate holds can still retain separate tasks. Complex groups can still
fail conservatively, including a second detail block with an indirect
amount. The [regression tests](../../tests/test_pipeline_protected.py)
recombine existing fixtures. They cover all 24 mismatches and eight
corroborating pairs, omissions, contradictions, and permutations of three
groups. These are development tests, outside the 50 review proposals.

**Review evidence (W3).** The [manifest](../../evals/scenarios/adr014-manifest.json)
binds the rule version and each proposal ID to its source hash, extraction
hash and expected outcome. The extraction hash covers the ordered claims
and the complete proposed step input including instructions and status,
encoded as UTF-8 JSON with sorted keys and compact separators. Expectations
include the rejection code or the plan hash and both counts. The checker
verifies the manifest digest and all entries before dispatch, prints the
digest on success and never refreshes it. The [manifest tests](../../tests/test_adr014_manifest.py)
include swaps that leave rejection codes unchanged.

All 50 proposals retain their original pairing with the 44 distinct
sources. For the 19 positive expectations, only the rule name
changed in the previously verified plan before hashing. Record the exact
commit and manifest digest for review. Use the [coordinator checklist](../../evals/scenarios/adr014-review/README.md)
to prepare the blind assessment. Version 4 requires further CSO review.

### Before activation

- **Evidence still needed.** The [earlier offline exercise][tests] tested
  submission order with simulated workers. Validate source recognition
  independently, retain supported positive cases and test rendered fidelity.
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

[review-v3]: https://github.com/shinatxo/ai-discharge-summary/commit/334135838f7126357266a67178a308d3db23b837
[controls-v3]: https://github.com/shinatxo/ai-discharge-summary/blob/334135838f7126357266a67178a308d3db23b837/evals/scenarios/adr014-controls.json
[competence]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/docs/WS4-CSO-APPOINTMENT.md#53-what-should-change-and-when
[s19-review]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/evals/scenarios/s19-review/README.md#issue-the-forms-in-sequence
[s3-review]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/evals/HAZ06-CORRECTIVE-ACTIONS.md#L22-L25
[review-v2]: https://github.com/shinatxo/ai-discharge-summary/commit/3887b254d30d70912a4366783342b2f2d77a9de4
[controls-v2]: https://github.com/shinatxo/ai-discharge-summary/blob/3887b254d30d70912a4366783342b2f2d77a9de4/evals/scenarios/adr014-controls.json
[first]: https://github.com/shinatxo/ai-discharge-summary/commit/fd11f94257400d35f44ba2960183e0f508199392
[decisions]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/evals/ADR-009-INTEGRATION-DESIGN.md#cso-decision-record
[reviewed]: https://github.com/shinatxo/ai-discharge-summary/blob/22b26424ad54f82ae71c19ea2da7d01a7d669a09/evals/ADR-009-INTEGRATION-DESIGN.md
[base]: https://github.com/shinatxo/ai-discharge-summary/commit/c042fc9464b256981a43e9e861e09aca6b7bbdbb
[notice]: https://github.com/shinatxo/ai-discharge-summary/issues/28
[actions]: https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification
[verify]: ../../src/generate/pipeline/validate.py#L1-L23
[order]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L433-L494
[deadline]: ../../src/generate/app.py#L152-L160
[limits]: https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L89-L97
[tests]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/tests/test_adr009_preflight.py
[harness]: ../../evals/run_pipeline_eval.py#L190-L242
