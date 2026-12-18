# CSO decision log

Every CSO ruling is one row in this log, worded as approved. Shina
(author/CSO) decides. Rows are added, never rewritten. A later ruling amends
an earlier one by ID, and the earlier row then names it in its evidence cell.
This log holds no personal data, credentials or case text, only codes and line
numbers.

This log lives on `main`, like the release log, so every track records into
one place. Branches link to it and do not carry a copy.

## Standing restrictions

Stated once here. They apply to every row.

- The [safety notice (issue #28)][notice] applies.
- Synthetic demonstration only.
- INC-2026-001 and INC-2026-002 are open.
- No row authorises risk acceptance or release unless it says so.

## When a CSO round is needed

Inside a boundary the CSO has already approved, an engineering correction
needs a CSO review round only if it changes the outcome of a frozen case,
accepts something new, or changes a gate. Otherwise it proceeds on one Codex
review and is noted in the PR body. A review-diff tool, once built, shows
whether this applies; until then the reviewer applies it by hand. (GOV-01)

## Rulings

Earlier rulings (the ADR-009 design decisions D1-D5, ADR-012, ADR-013, WS7)
stay where they were recorded. The W10 CSO decisions recorded from 16 Dec (the
W10 working paper and the v2.0 drafts) are added to this log by the W10
track.

In 03A-06 and 03A-W5, "below" means the verification criteria and the review
protocol, both kept in [ADR-014 on PR #31's branch at a93d151][adr014].

| ID | Date | Revision reviewed | Ruling (as approved) | Evidence |
|---|---|---|---|---|
| 03A-01 | 16 Dec 2026 | [fd11f94][r1] | Keep recognition bounded. Use the evidence role and subject to distinguish established history, explicit lack of documentation, uncertainty and exclusion. A field status records whether a statement exists. It cannot establish a positive finding. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-02 | 16 Dec 2026 | [fd11f94][r1] | Require positive identification of each responsible entity from a closed set of invented team identifiers. For an allowed gap create a separate clinician-only null task. Reject unknown, ambiguous or conflicting designations. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-03 | 16 Dec 2026 | [fd11f94][r1] | Require a single plausible antecedent or a tested explicit individual link. Never choose among tasks, items or conditional instructions by proximity. Keep independently scoped interruptions separate. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-04 | 16 Dec 2026 | [fd11f94][r1] | In extracted values only, permit outer and repeated ordinary whitespace preserving token boundaries and omission of one terminal full stop on a complete statement. Allow independently bound rows to move within a section. Preserve exact evidence, offsets and ID checks. Rebuild canonical facts from the source. No further punctuation or meaning changes are permitted. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-05 | 16 Dec 2026 | [fd11f94][r1] | Extend recognition conservatively to explicit withholding without a restart and genuinely undocumented information. Preserve silence without inferring a negative or adding an instruction. Use only D2 confirmations. Reject extraction omissions and unrepresentable conflicts. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-06 | 16 Dec 2026 | [fd11f94][r1] | Keep the current deadlines and apply the verification criteria below. Require separate CSO review before enabling downstream composition. | [ADR-014 at 56bfe45, CSO review of step 03a][e1] |
| 03A-V1 | 16 Dec 2026 | [3887b25][r2] | Accept the demonstrated offline engineering controls only within the tested scope. No general clinical effectiveness or incident resolution follows. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-V2 | 16 Dec 2026 | [3887b25][r2] | Require positive identification of every protected subject. Preserve supported polarity and uncertainty. Block unsupported subjects before assigning actions or creating confirmation tasks. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-V3 | 16 Dec 2026 | [3887b25][r2] | Separate historical use, inpatient interruption, discharge disposition, restart authority and discharge-list evidence. Preserve unresolved continuation independently. Require source support for list status. Keep source inputs fixed and version extraction changes. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-V4 | 16 Dec 2026 | [3887b25][r2] | Verify the returned plan against this job, source, dispatch and guard digests and rule version before accepting the handoff. Stop the whole check on a crossed or stale plan even where counts and internal hashes are valid. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-V5 | 16 Dec 2026 | [3887b25][r2] | Keep existing budgets. Require completion strictly before the deadline and evidence from the current execution window. Withhold success for stale, future, replayed or contradictory evidence. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-V6 | 16 Dec 2026 | [3887b25][r2] | Withhold approval for downstream progression. Continue corrective engineering and offline verification of 03a only. Return to the CSO for further evidence review before connecting composition or implementing 06a. | [ADR-014 at 56bfe45, CSO verification review of step 03a][e2] |
| 03A-W1 | 16 Dec 2026 | [3341358][r3] | Accept the demonstrated recognition and evidence preservation only within the tested synthetic grammar. Require wider recognition and independent review. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3] |
| 03A-W2 | 16 Dec 2026 | [3341358][r3] | Reconcile each item before asserting list completeness. Stop on unresolved mixed cases. Keep timing contexts separate. Test corroboration, missing evidence and contradictions in both source orders. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3] |
| 03A-W3 | 16 Dec 2026 | [3341358][r3] | Accept the demonstrated handoff and timing corrections. Retain the budgets. Before independent validation, freeze a versioned manifest identifying each source, extraction, expected outcome and rule version, including rejections. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3] |
| 03A-W4 | 16 Dec 2026 | [3341358][r3] | Complete the [Run 4 competency record and recruitment process][competence] before another clinical round. Verify competence, independence, prior exposure and conflicts at recruitment. Obtain consent for credentials and coded feedback. Keep identity, credentials and permissions private. Bring any unresolved gap back to the CSO. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3]. Amended by 03A-X5 |
| 03A-W5 | 16 Dec 2026 | [3341358][r3] | Approve the blind, source-first clinical review protocol below. Require independent adjudication evidence for both positive and negative cases. Resolve safety-critical discrepancies before progression. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3] |
| 03A-W6 | 16 Dec 2026 | [3341358][r3] | Permit offline corrections, regression tests and review preparation only. Return to the CSO before connecting composition or implementing 06a. Both incidents remain open. No risk acceptance or release is authorised. | [ADR-014 at 56bfe45, CSO review of step 03a version 3][e3] |
| GOV-01 | 17 Dec 2026 | process | Inside a boundary the CSO has already approved, an engineering correction needs a CSO review round only if it changes the outcome of a frozen case, accepts something new, or changes a gate. Otherwise it proceeds on one Codex review and is noted in the PR body. A review-diff tool, once built, shows whether this applies; until then the reviewer applies it by hand. | Shina (author/CSO), 17 Dec 2026, after the review of 56bfe45 presented by Claude in Cowork |
| 03A-X1 | 17 Dec 2026 | [56bfe45][r4] | Accept the version 4 item reconciliation as a bounded offline engineering correction within the tested synthetic grammar. Record four conservative stop classes as known limitations: (1) a prior record with a same-amount list entry and no hold; (2) a listed immediate restart with any gap, which stops instead of creating a D2 confirmation; (3) an indirect amount in a second detail block, in either order; (4) a bare restart with any other hold in the same timing anywhere in the note. Classes 1 and 2 need measurement and a CSO decision before activation. No clinical claim follows. | As in 03A-X2 |
| 03A-X2 | 17 Dec 2026 | [56bfe45][r4] | Freeze commit 56bfe45d885014e696aee918aec2c800fb7072d5, manifest SHA-256 eee931b45cb33862ca5458952286ca23e12cfbeeea350aa2927c90e2642d8419 and rule set synthetic-03a-v4 as the revision for independent review. Record the commit and digest outside the repository as well. The frozen set has no case combining a discharge list with a restart, so it does not exercise the version 4 change. | Review of 56bfe45 presented by Claude in Cowork, 17 Dec 2026. Checker exit 0 on three runs with identical output and the manifest SHA-256 above. Focused tests: 892 passed, 1 deselected (Python 3.13.18, a clean copy without the three protected folders). Full plans compared from 3341358 to 56bfe45: 19 identical apart from the rule name; 31 rejection codes unchanged. Recombined 4 x 4 item grid in both orders: 3341358 accepted 24 of 24 mismatches and rejected 8 of 8 matches; 56bfe45 the reverse. 56bfe45 stops a bare restart followed by a second same-timing hold, which 3341358 accepted. Engineering reproduction only; no clinical validation. |
| 03A-X3 | 17 Dec 2026 | [56bfe45][r4] | Approve the coordinator checklist for preparation. The unseen set must include list match and mismatch in both source orders, plain continuation, a listed immediate restart with a gap, a second detail block that refers back to the earlier amount, and competing holds. Someone other than the author fixes their expected outcomes before they are run. Issue nothing to a reviewer until the gate in 03A-X5 is met. | As in 03A-X2 |
| 03A-X4 | 17 Dec 2026 | [56bfe45][r4] | Retain 03A-W6. ADR-014 remains proposed. Composition and 06a remain withheld. S19 and S3 still need separate independent reference review before scoring. No credit toward incident acceptance tests. Both incidents remain open. | As in 03A-X2 |
| 03A-X5 | 17 Dec 2026 | amends 03A-W4 | Before another clinical round: (a) the CSO formally confirms the written recruitment process; (b) each new reviewer's competency record (competence, independence, prior exposure, conflicts, consent for credentials and coded feedback) is created before their task and kept private. The Run 4 record stays an open section 2.4.2 non-conformance with its Jan 2027 target and is no longer a gate for new rounds. Recruit once for this review and the Jan 2027 clinician error-and-time study, with a separate consent for each task. The 03a reviewer completes the source-first return before seeing any study draft, and any exposure is recorded. | Shina (author/CSO), 17 Dec 2026: the Run 4 record is incomplete; the recruitment process is written, its formal confirmation is outstanding. [WS4-CSO-APPOINTMENT section 3.5 (a1171de)][e5] requires the written recruitment process before any further review round, and [section 5.3][competence] also requires the Run 4 record first. 03A-X5 supersedes section 5.3 on that point; the appointment record is amended in a follow-up. Gate not met at 17 Dec. Shina (author/CSO) confirmed 03A-X5 at 11:16, 17 Dec 2026, with section 5.3 known. |
| GOV-02 | 17 Dec 2026 | [process][p1] | Confirm the reviewer recruitment and record-capture process, one drive for three tasks (the 03a independent review, the January clinician error-and-time study and the W10 effectiveness exercises), as written in [WS4-REVIEWER-RECRUITMENT.md][p1]. Reviewers' records and the key to their codes are held privately by the CSO off the repository; public records hold coded entries only. One person may hold several roles within the stated exclusions and order rule. R2, a second recruited clinician, fixes the expected outcomes for the 03a unseen cases. | Shina (author/CSO), 14:10, 17 Dec 2026, on the draft presented by Claude in Cowork. Meets 03A-X5 (a) and the written-process requirement of [WS4-CSO-APPOINTMENT section 5.3][app] (v1.4). 03A-X5 (b) is met per reviewer, at the gate for each task. Amended by GOV-03 and GOV-04 (17 Dec 2026). |
| GOV-03 | 17 Dec 2026 | [process][p1] (amends GOV-02) | Reconcile GOV-02 with the study record (study decisions 69 and 70, 16 Dec 2026). (a) Study protocol v4.1 is the T2 protocol, unchanged. (b) Study scoring: the author scores first, and one recruited clinician (Q, not a study participant) scores every seeded-error call independently; the write-up states that the author scored. (c) Two codes: each recruited clinician has a drive code on their competency record, used in public records and kept for the life of the system; the study's participant codes and their key follow study decision 69 and never appear in public records. (d) Roles R1 and R2 are renamed V1 (03a reviewer) and V2 (unseen-case expectations), so that they cannot be confused with the declined R1 renderer work. | Shina (author/CSO), 18:44, 17 Dec 2026, on the check presented by Claude in Cowork (`item2-gov02-check-and-messages-17dec.md`, kept outside the repository). (d) is editorial under GOV-01; (b) and (c) reconcile two approved records and change no gate. |
| GOV-04 | 17 Dec 2026 | [process][p1] | Add three sentences to the T2 (main-study) consent, under "Who sees your information". C1: "Before you start, I'll check your registration on the GMC's public register and keep your grade, registration number and the date I checked them in a private record that only I see." C2: "That record, and the code that links it to you, are kept for as long as the prototype exists, because its safety records must show who reviewed it; the record doesn't hold any of your answers." C3: "The prototype's public safety records will list only that code, your role and two dates." The pilot (R00) consent is unchanged. The sentences are built into the main-study release. | Shina (author/CSO), 18:44, 17 Dec 2026, on wording presented by Claude in Cowork. Meets GOV-02 step 3 for T2. |

[notice]: https://github.com/shinatxo/ai-discharge-summary/issues/28
[r1]: https://github.com/shinatxo/ai-discharge-summary/commit/fd11f94257400d35f44ba2960183e0f508199392
[r2]: https://github.com/shinatxo/ai-discharge-summary/commit/3887b254d30d70912a4366783342b2f2d77a9de4
[r3]: https://github.com/shinatxo/ai-discharge-summary/commit/334135838f7126357266a67178a308d3db23b837
[r4]: https://github.com/shinatxo/ai-discharge-summary/commit/56bfe45d885014e696aee918aec2c800fb7072d5
[e1]: https://github.com/shinatxo/ai-discharge-summary/blob/56bfe45d885014e696aee918aec2c800fb7072d5/docs/adr/ADR-014-protected-facts.md#cso-review-of-step-03a
[e2]: https://github.com/shinatxo/ai-discharge-summary/blob/56bfe45d885014e696aee918aec2c800fb7072d5/docs/adr/ADR-014-protected-facts.md#cso-verification-review-of-step-03a
[e3]: https://github.com/shinatxo/ai-discharge-summary/blob/56bfe45d885014e696aee918aec2c800fb7072d5/docs/adr/ADR-014-protected-facts.md#cso-review-of-step-03a-version-3
[e5]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/docs/WS4-CSO-APPOINTMENT.md#35-competency-and-experience-record--independent-clinical-reviewer-run-4
[competence]: https://github.com/shinatxo/ai-discharge-summary/blob/a1171de4debcb95158cb5e78de0f34612688de5b/docs/WS4-CSO-APPOINTMENT.md#53-what-should-change-and-when
[adr014]: https://github.com/shinatxo/ai-discharge-summary/blob/a93d15197f7e1dd520cbc06c07bd276f8f80d7d8/docs/adr/ADR-014-protected-facts.md#cso-rulings
[p1]: WS4-REVIEWER-RECRUITMENT.md
[app]: WS4-CSO-APPOINTMENT.md#53-what-should-change-and-when
