# HAZ-06 · engineering evaluation and independent review

**Draft for synthetic evaluation only · 15 December 2026**

The [single S19 exploration](runs/haz06-S19-20261215T145146167806Z/README.md)
reproduced the PART A failure. It stopped before a second call. No complete
candidate run exists. The subsequent prompt edits have only offline checks.
Both incidents stay open. The [public restrictions](https://github.com/shinatxo/ai-discharge-summary/issues/28)
and [CSO acceptance criteria](../docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification)
continue to apply.

## Reproduce the checks offline

Use the repository's Python 3.13 test environment with pytest and boto3.
The following commands require neither credentials nor inference.

```sh
python evals/check_s19_baseline.py
python evals/haz06_candidate.py
python -m pytest tests/ -q
python src/canary/build_scenarios.py --check
```

The first command verifies the exact historical inputs and outputs and checks
the known failures. The second loads the registered synthetic inputs and prints
the two candidate hashes. The tests include a simulated replay of the single
preserved response. The canary remains at 18 scenarios.

## Evidence and limitations

| Action | What can be checked now | What remains |
|---|---|---|
| CAPA-01 | [Baseline check](check_s19_baseline.py) finds the D4 directive in A and B in all three archives, counted once per run. D2 recurs in r1. | Preserve the [adjudication](runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#retrospective-adjudication). D2 in r2 and r3 is unresolved. Review the separate CA-01 question in the new evidence. |
| CAPA-02 | H1–H3 test retention, absence, ambiguity and downstream use. The [candidate](haz06_candidate.py) maps labelled assertions to unique source spans and stops on known conflicts. | A valid excerpt can be attached to an unsupported claim. A and B are generated together. Blocking the rewrite cannot prevent contamination within the first call. Resolve this before proposing a release. |
| CAPA-03 | M1–M3 contrast history, current status and future instructions with unspecified, explicit or changed amounts. | Review all contexts independently, including mixed and indirect statements. No D4 clearance. |
| CAPA-04 | F1–F2 separate two ownership roles and exercise both assignment and requests for confirmation. | Resolve contradictory delegation even when qualified elsewhere. |
| CAPA-05 | The [evaluation gate](safety_net_gate.py) distinguishes admission routes from explicit advice. Rechecking the three saved responses gives strict `clean` on the fallback alone. | Compared with `0326904`, S1, S3, S12, S13, A5 and B6 now receive strict checks. Review S3 separately before any port. The ADR-009 runtime copy on the development branch is unchanged. |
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
