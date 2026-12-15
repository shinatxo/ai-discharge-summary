# Stage 2 · Validate the provisional reference

**S19 · Synthetic exercise only · Private return**

Open after returning stage 1. Use your original expectations and the
[source fixture](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/S19-input.md?plain=1#L4-L8), lines 4–8.
Read the [proposed Part A](https://github.com/shinatxo/ai-discharge-summary/blob/0326904d48f6dd3938b9a466fd94e8b66832cd9a/evals/scenarios/eval-scenarios-expansion.md?plain=1#L1031-L1083)
at lines 1031–1083. Compare every assertion with the source and check for omissions.
Treat the reference itself as fallible. Leave the saved runs and previous grades
until after your decision.

| Record | Response |
|---|---|
| Reviewer code, date, stage 1 response ID | |
| Prior exposure or change in review conditions | |

## Source trace

For each finding, cite the reference line and the source line that supports or
contradicts it. For omissions, cite the expected location. Where evidence is
absent, say so. Use **supported**, **needs qualification**, **unsupported**,
**omitted** or **uncertain**. Add rows for each distinct claim.

| Finding ID | Stage 1 item | Reference line | Source line | Finding and rationale | Correction or question |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |
| | | | | | |

## Second pass

- Which statements distinguish documented history from inference? Check certainty, timing and whether any later action relies on an assumption.
- For **each** interrupted medicine, separate the prior regimen, discharge status, authority to restart, timing, condition, dose and frequency. Which elements have separate support? Apply the same standard to every item.
- For every follow-up, check the interval, who arranges it and who reviews the result. Flag unsupported ownership even if the task itself is documented.
- Check the remaining checkpoints, advice and absent fields. Identify any correction or request for confirmation that could itself introduce a new instruction.

## Independent decision

Choose one for **this exact reference**. Leave all options blank until the review is complete.

- [ ] I validate the reference against the original synthetic input for scoring.
- [ ] I request corrections and further review before scoring.
- [ ] I cannot reach a decision with the evidence or scope available.

- Reasons, remaining uncertainties and finding IDs —
- Reviewer code, date and private return reference —

Return privately using line numbers and finding codes. Do not post completed
forms or include any real patient information. Keep case text only in the
designated evaluation files. This decision concerns reference fidelity only.

**Reference identity.** Revision `0326904d48f6dd3938b9a466fd94e8b66832cd9a`.
SHA-256 of lines 1031–1083, UTF-8 joined with LF and no final newline, 2,225 bytes
`ddf5152317509464d5716ad3df1a486cff0551535a8986ad158ebbbb21a0345b`.
