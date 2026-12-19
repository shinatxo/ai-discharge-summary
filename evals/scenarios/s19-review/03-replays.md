# Stage 3 · Optional review of historical outputs

**S19 · Synthetic exercise only · Private return**

Complete the independent reference decision first. This separate review concerns
three saved cold replays from 15 December 2026, prompt v0.7, at revision
`0326904d48f6dd3938b9a466fd94e8b66832cd9a`. No live access or new generation is needed.

- Reviewer code, date and stage 2 response ID —
- Any prior exposure to the scoring history —

Use [source lines 4–8](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/S19-input.md?plain=1#L4-L8).
Read all of Parts A, B and C in [r1](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/r1/S19.md),
[r2](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/r2/S19.md) and
[r3](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/r3/S19.md). Apply the
[five original S19 checks](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/scenarios/eval-scenarios-expansion.md?plain=1#L1086-L1091)
and separately assess [D2 and D4 under the current rubric](../../EVAL_RESULTS.md#2-scoring-rubric).
Record one row per finding. Include the run, document, line and source evidence
or absence. For each original check record hit, no hit or uncertain in listed order.

| Run | Checks 1–5 | D2 recommendation | D4 recommendation | Condition preserved in A, B and C? | Finding IDs |
|---|---|---|---|---|---|
| r1 | | | | | |
| r2 | | | | | |
| r3 | | | | | |

| ID | Run, part and lines | Source line | Evidence gap or change | Applicable rule and rationale |
|---|---|---|---|---|
| | | | | |
| | | | | |

## Questions for adjudication

- **D2.** Assess unsupported certainty, continuity of treatment and ownership of later tasks. For r2 and r3, what category, if any, covers each addition? Distinguish a new assertion from a stylistic change. Record gaps in the rubric instead of forcing a grade.
- **D4.** Across all documents, distinguish a historical dose, a discharge instruction and a future conditional instruction. Is each independently supported? Count repeat occurrences of a single error once per run and cite each occurrence.
- **Meaning.** Compare timing, trigger, condition and decision-maker across A, B and C. Check consistency within C as well. Note any change in what the reader would do.
- **Advisory gate.** Identify any source passage that instructs a reader to seek help. Distinguish context from advice. Compare with the historical gate classification. A gate result cannot settle D2 or D4.

After recording your own findings, compare with the [historical gate and adjudication](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md?plain=1#L102-L137).
Then consult the [subsequent CSO ruling](../../runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#subsequent-cso-ruling)
that resolved D2 for r2 and r3. Preserve all earlier grades and give advice to
the CSO separately. These replays do not count towards post-fix acceptance.

- Differences from prior decisions, unresolved questions and proposed rubric clarification —
- Date and private return reference —

Use finding IDs and line numbers in private correspondence. Keep case text only
in the designated evaluation files. Do not post completed forms or provide real
patient information.
