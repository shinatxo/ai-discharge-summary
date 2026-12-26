# HAZ-06 · engineering evaluation and independent review

**Draft for synthetic evaluation only · Updated 16 December 2026**

The [single S19 exploration](runs/haz06-S19-20261215T145146167806Z/README.md)
reproduced the PART A failure. It stopped before a second call. No complete
candidate run exists. The subsequent prompt edits have only offline checks.
Both incidents stay open. The [public restrictions](https://github.com/shinatxo/ai-discharge-summary/issues/28)
and [CSO acceptance criteria](../docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification)
continue to apply.

## CSO decisions

**15 December 2026 · Subsequent evaluation review by Shina Oguntoye, CSO.**
These three decisions follow the [earlier documentation review](../docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#clinical-validation-and-adjudication).
They concern evaluation criteria and the interpretation of the saved evidence.

1. **CA-01.** Apply the [D4 rule](EVAL_RESULTS.md#2-scoring-rubric) consistently
   to both interruptions. Track the additional evidence under INC-2026-002.
   The [revised S19 reference](scenarios/s19-review/02-reference.md) is provisional.
   Its predecessor and all earlier scores remain available in the history.
2. **S3.** Keep strict fallback checking for this input. Check preservation of
   the documented plan, contact and follow-up separately. Require regression
   tests for both observed gate errors and flag the [S3 reference](scenarios/discharge-eval-scenarios.md#s3-reference-review)
   for independent review before scoring. No runtime port is authorised.
3. **D2.** Apply the materiality criterion in the [updated rubric](EVAL_RESULTS.md#2-scoring-rubric).
   The [subsequent adjudication](runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#subsequent-cso-ruling)
   records D2 Fail for r2 and r3. Across the same three historical replays,
   D2 and D4 each fail in 3/3. The original assertion recurred in 1/3 and
   the linked rationale in 0/3.

The decisions leave the hazard ratings, incident status and operating restrictions
unchanged. Independent clinical validation, release approval and closure are outstanding.

## Reproduce the checks offline

Use the repository's Python 3.13 test environment with pytest and boto3.
The following commands require neither credentials nor inference.

```sh
python evals/check_s19_baseline.py
python evals/haz06_candidate.py
python evals/haz06_staged.py --json
python -m pytest tests/ -q
python src/canary/build_scenarios.py --check
```

The first command verifies the exact historical inputs and outputs and checks
the known failures. The second loads the registered synthetic inputs and prints
the two candidate hashes. The third runs the protected-field experiment
below. The tests include a simulated replay of the single preserved response.
The canary remains at 18 scenarios.

## Staged offline experiment

The [prototype](haz06_staged.py) checks a small set of protected fields
before any simulated document work. It is separate from the existing combined
candidate. It has no Bedrock client, accepts no notes on the command line,
and produces only metadata. Running it changes neither candidate prompts nor
any deployed path.

1. **Source.** Verify the [engineering annotations](scenarios/haz06-source-spans.json)
   and original input by SHA-256. Resolve each named role to a unique literal
   excerpt on a physical source line. Record its line ID and zero-based,
   end-exclusive character offsets. The annotations deliberately cover only
   selected fields and have no clinical validation.
2. **Extraction and validation.** A test double supplies proposed values and
   citations. The default control copies the literal values. Every role must
   occur once, with its own value, source and citation. Reject extra text,
   missing roles and changes to any binding. A matching quote alone cannot
   authorise a different assertion. Strict equality can reject faithful
   paraphrases. No model extraction accuracy is measured.
3. **Reconciliation.** Keep interruption, restart timing, conditions and
   applicable amounts together. Require explicit evidence for reuse of a
   previous regimen. Missing details and unassigned work generate a
   confirmation request with no asserted value. Keep arrangement and review
   responsibilities distinct.
4. **A, then B, then C.** Check each structured projection against the
   reconciled plan before starting the next one. Reject extra reasons,
   unsupported ownership, altered conditions and missing fields. Reconstruct
   the plan at assembly to detect a changed source or earlier projection.
   A blocked result carries a stage and reason with no document hashes.
   Success returns three projection hashes and `review_required`. These
   projections are internal records, never discharge documents.

### Evidence from the offline controls

The 11 literal controls are S19, H1–H4, M1–M4 and F1–F2. H4 tests explicit
exclusion. M4 tests an explicit link to a previous amount. Both are offline
only. A separate challenge takes the exact assertion and citation at
[lines 21–23 of the preserved response](runs/haz06-S19-20261215T145146167806Z/combined.md?plain=1#L21-L23)
and substitutes that assertion into the corresponding control. The citation
matches. The assertion fails at `validate` with `unsupported_value` and zero
downstream calls. This tests a single saved assertion in isolation.

The [tests](../tests/test_haz06_staged.py) also inject omissions, duplicate
roles, swapped evidence, timing changes and altered views. A successful CLI
exit means the control paths and the expected rejection were reproduced.
It confers no score, independent validation or post-fix acceptance credit.

### ADR-009 integration boundary

Read-only inspection at development revision
[`c042fc9`](https://github.com/shinatxo/ai-discharge-summary/commit/c042fc9464b256981a43e9e861e09aca6b7bbdbb)
identified an early check after [step 3](https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L433-L443).
The existing [citation verifier](https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/validate.py#L1-L23)
checks occurrence. Steps [5a and 6 start together](https://github.com/shinatxo/ai-discharge-summary/blob/c042fc9464b256981a43e9e861e09aca6b7bbdbb/src/generate/pipeline/orchestrate.py#L469-L488),
and 7 can start before 5a finishes. A check confined to 5a cannot prevent
composition from using an unsupported assertion.

On **16 December 2026** the CSO approved the
[five integration design decisions](ADR-009-INTEGRATION-DESIGN.md#cso-decision-record)
for synthetic development and testing. The design requires 03a before either
worker is submitted. Step 6 reserves protected slots. Both 7 and 8a must wait
for 5a and 6 to succeed and 06a to check their outputs. Implementation needs
separate authorisation. The design approval gives no acceptance credit.
The [offline contract tests](../tests/test_adr009_preflight.py) exercise
grouped step 3 fixtures for H1–H4, M1–M4 and F1–F2. Run them with
`python -m pytest tests/test_adr009_preflight.py -q`.

The role map is hand-authored. The tests exercise submission order with
stand-ins. Independent source interpretation, control of free prose, runtime
integration and clinical validation remain open. No ADR-009 steps ran.

## Evidence and limitations

| Action | What can be checked now | What remains |
|---|---|---|
| CAPA-01 | [Baseline check](check_s19_baseline.py) verifies archived evidence for the CSO findings in all three replays. Each affected run counts once per dimension. | Preserve the [earlier assessment](runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#retrospective-adjudication) alongside the subsequent ruling. Validate the revised reference independently. |
| CAPA-02 | H1–H4 exercise source context. The offline experiment stops unsupported values before simulated composition. | The [combined candidate](haz06_candidate.py) still generates A and B together. Its rewrite check cannot prevent contamination within the first call. |
| CAPA-03 | M1–M4 contrast history, current status, unspecified and changed amounts and explicit reuse. | Review all contexts independently, including mixed and indirect statements. No D4 clearance. |
| CAPA-04 | F1–F2 separate two ownership roles and exercise both assignment and requests for confirmation. | Resolve contradictory delegation even when qualified elsewhere. |
| CAPA-05 | The [evaluation gate](safety_net_gate.py) distinguishes admission routes from explicit advice. S3 also has separate content checks. All three saved S19 responses give strict `clean` on the fallback alone. | Compared with `0326904`, S1, S3, S12, S13, A5 and B6 now receive strict checks. Independently review S3 and test wider phrasing before any port. The ADR-009 runtime copy on the development branch is unchanged. |
| CAPA-06 | Per-part checks exercise hold, comparator, confirmation and mixed contradictory values. | The captured C was an unused draft. Verify the final rewrite and compare meaning across A, B and C independently. |
| CAPA-07 | [Coordinator guide and private review sequence](scenarios/s19-review/README.md) prepared. | Complete the prior competency record with consent, recruit independently and obtain validation. Keep the reference provisional. |

The eight [technical contrasts](scenarios/haz06-contrasts.json) use invented
terms. Their positive paths and mutations test pattern behaviour only. The
[S19 checks](scenarios/s19-probes.json) target known patterns. Negation, layout,
paraphrases and competing statements can produce misses or false alarms.
A clean check or a successful test suite cannot establish clinical fidelity.

## Generation boundary

[Prompt overlays](haz06_prompts.py) operate in memory on two hash-checked base
strings. The default command is offline. The explicit `--invoke` option is
billable and takes one registered synthetic ID. It reserves a fresh directory
before requesting a combined draft. Only an unflagged A/B pair can proceed to
the patient rewrite from A. The combined C is retained separately from any
rewrite. Inspect the manifest status even on a zero exit. An incomplete attempt
cannot support acceptance. Keep each attempt and its code revision together.

For each incident the addendum requires five independent cold S19 repetitions
on the proposed release configuration and additional coverage. Neither the
historical runs nor this exploration counts. Complete regression, independent
review, hazard reassessment, safety-case review and CSO sign-off before release.
The live prompts, pipeline and scheduled corpus are unchanged. Keep this draft
unmerged. A push of Python changes to `main` can trigger deployment.
