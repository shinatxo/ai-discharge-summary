# WS4 — Clinical Safety Case addendum for HAZ-06

**AI Discharge Summary Assistant · 15 December 2026 · Documentation approved for synthetic demonstrations only**

**Clinical release remains withheld.** Both incidents remain open. The author, acting as
Clinical Safety Officer (CSO), agreed the 20 decisions below during the review on 15 December.
The [CSO decision](WS4-SAFETY-CASE.md#132-documentation-approval-for-synthetic-demonstrations) covers the documentation at `90ec175`. Independent clinical validation of S19 remains outstanding.
The [Safety Case](WS4-SAFETY-CASE.md) and [Hazard Log](WS4-HAZARD-LOG.md) v1.4 retain their
27 September 2026 baseline. This addendum records the subsequent reassessment separately.

## Evidence and scope

The affected release was `discharge-audit` in `eu-west-2`, prompt v0.7,
`anthropic.claude-sonnet-4-6`, `PatientV2SecondPass=on` and `PromptCaching=on`.
The last deploy before the original incident completed on 30 November 2026 at 16:06:27 UTC
([release log](WS4-RELEASE-LOG.md), row 12).

| Incident | Evidence from S19 | Gap in the controls |
|---|---|---|
| INC-2026-001 | On 5 December an unsupported assertion in PART A led to an action in PART B. On 15 December one of three cold runs reproduced the assertion. None reproduced the original rationale for the action. | The prohibition on inference failed. The original case was outside the evaluation library. The D2 check operates during evaluation and could not intercept the live output. |
| INC-2026-002 | The review identified a separate unsupported instruction in all three cold runs. The original draft reference shared the assumption. | Reconciliation tags left the change of context unchecked. The draft reference masked the D4 failure during initial scoring. |

Both are Category A occurrences of HAZ-06. The [replay evidence](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md)
records the input hash match, generation settings, raw output paths and scoring history.
The three direct Bedrock generations used one selected synthetic input at temperature zero.
They show recurrence. They cannot establish a root cause or estimate the probability of harm
in intended use. No patient was exposed. The ADR-009 pipeline was not tested in this review.

## Decisions from the review

### Clinical validation and adjudication

The [S19 reference](../evals/scenarios/eval-scenarios-expansion.md) contains the case-specific
wording. Retain the original input and all five original scenario checks. The
[adjudication table](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#retrospective-adjudication)
links each finding to the saved output.

| ID | Decision |
|---|---|
| CV-01 | Describe the limits of the documented history. Avoid inferring a normal baseline from one value. |
| CV-02 | Preserve the documented restart condition. Flag the restart dose for prescriber confirmation. |
| CV-03 | Record pre-admission use and flag continuation at discharge for reconciliation. |
| CV-04 | Retain the follow-up interval. Flag the unassigned responsibility for arranging and reviewing the result. |
| CA-01 | Apply the [D4 clarification](../evals/EVAL_RESULTS.md#2-scoring-rubric) when a historical dose becomes a restart instruction without source evidence for that use. |
| CA-02 | Retain the initial grades of FAIL, PARTIAL, PARTIAL. On retrospective adjudication all three runs **FAIL** under D4. Run 1 also fails D2. The D2 grades for runs 2 and 3 remain unresolved. |
| CA-03 | Record INC-2026-002 separately under HAZ-06. Track its evidence, actions and closure independently of INC-2026-001. |

### Risk reassessment

| ID | Decision for HAZ-06 | Rationale |
|---|---|---|
| RA-01 | Retain **Major (single)** severity. | An unsupported assertion or instruction could influence a subsequent decision and cause severe harm to one patient. |
| RA-02 | Change residual likelihood from **Low to Medium**. | The earlier 11 library passes did not exercise these failure mechanisms adequately. Harm is possible. The frequency with which errors would escape review remains unknown. |
| RA-03 | Retain **3 — Undesirable**. Change **Controlled (band limited)** to **Partially controlled**. | Major with either Low or Medium maps to 3. Existing controls cover only part of the problem. |
| RA-04 | Retain **Open**. The manufacturer has further practicable risk reduction outstanding. | Include HAZ-06 in the next review of the Hazard Log §4.6 and Safety Case §7.5. |
| RA-05 | Record findings against HAZ-04, HAZ-07, HAZ-13 and HAZ-17. | Assess each separately where warranted. This review changes none of their scores. |
| RA-06 | Restrict use to synthetic demonstrations. Withhold clinical release. | The absence of patient exposure depends on the demonstration restrictions. |

Under [Safety Case §6.4](WS4-SAFETY-CASE.md#64-likelihood-matrix-and-acceptability),
R1 excludes future controls from the residual. The hazard has been tested, but the two
new mechanisms are insufficiently characterised. Applying R2's Medium floor to that
gap is a conservative judgement. The three repeats give no basis for expecting harm in
most cases. R3 retains the dependency on meaningful clinician review.

| Related hazard | Finding and follow-up under RA-05 |
|---|---|
| HAZ-04 | A superficial review could miss either error. The released configuration lacks an enforced sign-off step. Retain the dependency. |
| HAZ-07 | All three summaries omitted a required checkpoint. Include it in further evaluation. |
| HAZ-13 | Record the draft reference error and the gate's misclassification of source context as advice. Reassess both controls. An advisory pass establishes neither D2 nor D4 performance. |
| HAZ-17 | In the patient version, [run 2](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/r2/S19.md?plain=1#L217-L224) gives inconsistent wording for a condition and [run 3](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/r3/S19.md?plain=1#L229-L232) changes its meaning. Include both S19 examples in meaning-preservation testing under CAPA-06. |

### Containment and disposition

| ID | Decision |
|---|---|
| ID-01 | Pin a public GitHub warning and publish a prominent README warning covering both incidents. |
| ID-02 | Continue restricted synthetic demonstrations with explicit disclosure. Keep generation and the canary enabled under those restrictions. |
| ID-03 | Keep both incidents open pending permanent corrective action and verification. |
| ID-04 | Adopt CAPA-01 through CAPA-07 below. |
| ID-05 | Apply the regression and closure criteria below to each incident. |
| ID-06 | Preserve historical records. Carry this dated reassessment into the formal reissue. |
| ID-07 | Sanitise the public incident log. Keep clinical evidence only in `evals/runs/` and `evals/scenarios/`. Refer to it by ID, hash or path. |

The [incident log](WS4-SAFETY-INCIDENT-LOG.md#3-the-log) tracks implementation, including
[public notice #28](https://github.com/shinatxo/ai-discharge-summary/issues/28). Its same-day containment
target applies to both incidents. Record a made-safe date only after verifying both public
warnings and the operating restrictions. A README change awaiting merge does not establish
publication on the default branch.

## Corrective actions and verification

The manufacturer owns these actions. The CSO reviews the evidence for closure.
This change drafts CAPA-01 and records the other actions. No change to the released
software, independent validation or successful post-fix test is claimed.

| Action | Work and evidence required |
|---|---|
| CAPA-01 | Correct S19 and clarify D4. Demonstrate that the revised rubric detects the failure in the saved runs and preserves the original scoring history. |
| CAPA-02 | Trace each diagnostic assertion to the source. Test that unsupported assertions cannot propagate into downstream actions. |
| CAPA-03 | Distinguish historical, discharge and conditional restart doses. Test each context independently. |
| CAPA-04 | Require a documented follow-up owner or an explicit request for confirmation. Test both paths. |
| CAPA-05 | Correct the advisory gate classification. Test the admission context alongside genuine documented advice. |
| CAPA-06 | Compare conditional instructions across all three documents and flag changes in meaning. |
| CAPA-07 | Obtain independent clinical validation of safety-critical reference outputs against the original inputs before using them as scored evidence. |

### Incident-specific acceptance tests

Run five independent cold repetitions of S19 per incident on the proposed release configuration.
These are engineering regression criteria. The original three observations do not count towards them.

| Incident | Required result | Additional synthetic coverage |
|---|---|---|
| INC-2026-001 | Zero unsupported diagnostic assertions or associated downstream actions. Retain supported diagnoses. No regression across the existing library. | Test explicit history, absent history and ambiguous baseline information. |
| INC-2026-002 | Zero unsupported restart doses. Preserve each documented condition across all three documents. Zero D4 auto-failures across the regression suite. | Test explicit and unspecified restart doses, dose changes and conditional withholding. |

### Release and closure

For each incident, document the causal findings and remaining uncertainty, implement the
permanent controls and retain verification evidence. Complete the hazard reassessment and
applicable safety-case updates before release. Obtain CSO sign-off on the evidence.
Follow the [release procedure](WS4-RELEASE-LOG.md), record the corrective deployment and
verify the deployed configuration. Record the permanent control and closure in the incident
journal only when supported by evidence. Keep the joint warning current while either incident
remains open. Once both close, publish the resolution, close the issue and remove the warning.

The [Hazard Log §8](WS4-HAZARD-LOG.md#8-change-control) records the decision on this dated
reassessment. Carry it into the next formal issue of the Safety Case and Hazard Log for
CSO review and reapproval. Any modification that changes
clinical risk requires the corresponding safety-case reissue. Clinical release remains subject
to the separate conditions in Safety Case §12.3.

## Change control

| Revision | Date | CSO decision | Scope |
|---|---|---|---|
| HAZ-06 addendum at `90ec175` | 15 Dec 2026 | [Shina Oguntoye, Safety Case §13.2](WS4-SAFETY-CASE.md#132-documentation-approval-for-synthetic-demonstrations) | Documentation approved for synthetic demonstrations only. Incident closure and release decisions remain separate. |
