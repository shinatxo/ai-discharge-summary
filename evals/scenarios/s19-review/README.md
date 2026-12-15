# Independent clinical review · S19 · CAPA-07

**Coordinator copy · Blank templates · Validation outstanding**

The reviewer decides whether the proposed reference faithfully represents the original
synthetic notes. The [CSO decision](../../../docs/WS4-SAFETY-CASE.md#132-documentation-approval-for-synthetic-demonstrations)
covers documentation for synthetic demonstrations only. S19 remains provisional under
[CAPA-07](../../../docs/WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification).
Both incidents remain open. Clinical use is withheld.

**15 December 2026 · Use stage 2 v2 only.** The stage 1 handout and source
are unchanged. Keep the superseded stage 2 form out of circulation. Use the
[current reference and checksum](02-reference.md) to identify a response.
Any earlier response remains tied to its original text. Record prior exposure
and obtain a separate decision on the revision.

## Private preparation

Use separate correspondence for the two reviewers. The local handouts and
coordinator checklist are excluded from Git. Blank forms establish no consent,
verification or independent review.

| When | Private action | Evidence needed to proceed |
|---|---|---|
| Run 4 follow-up | Ask the original reviewer for permission to record the credentials relevant to the May task. Explain access, use, storage and the agreed return route first. | Record the actual collection date, the position at the time of the task, verification method and any gaps. A current registration check alone cannot establish past status. |
| Before a new round | The CSO checks the earlier record and the process below against §§3.5, 3.6 and 5.3. | If consent is declined or an item remains unverified, keep the gap visible for CSO review. No assumption of completion. |
| Stage 0 | Agree a private route, who may see the records, how long they will be kept, the proposed use of coded feedback and availability for both stages. | Obtain the permissions separately, check registration and suitability, record prior exposure and conflicts, and assign a reviewer code. |
| Stages 1 and 2 | Issue only one handout at a time. Agree a return date for each before starting. | Preserve dated, coded returns against each exact version. A missing response leaves validation outstanding. |

Keep identity, credentials and permissions in the restricted competency record.
Use a separate coded return for clinical findings. Share no repository links
or previous assessments during the blind stage.

## Recruitment and consent

1. Check [CSO appointment §§3.5–3.6](../../../docs/WS4-CSO-APPOINTMENT.md#35-competency-and-experience-record--independent-clinical-reviewer-run-4)
   and [§5.3](../../../docs/WS4-CSO-APPOINTMENT.md#53-what-should-change-and-when).
   Before the next clinical round, complete the outstanding Run 4 competency
   record in §3.5 with consent and document the recruitment and record-capture
   process. This guide proposes the process. Verify the earlier record privately.
2. Seek an independent clinician whose practice covers the decisions under review.
   Explain the synthetic scope, purpose, proposed use of feedback, who can access it
   and how to return it privately. Ask about involvement in writing the source,
   reference, generation controls or earlier grading. Record conflicts and prior
   exposure. If independence is compromised, seek another reviewer.
3. With consent, create the private competency record **at recruitment, before the task**.
   Keep identity and registration details separate from responses. Use a reviewer code
   on forms. Record the following in private correspondence or the agreed restricted
   record, never in a public issue, PR or commit.

| Private recruitment record | To complete |
|---|---|
| Reviewer code, role, scope, recruitment date | |
| Consent to record credentials and use feedback, date, limits | |
| Profession, grade, specialty, relevant experience in years and scope of practice | |
| Registration body, number, current status, check date and method | |
| Conflicts, prior involvement and CSO assessment of independence and suitability | |
| Agreed private return route, custodian and competency record reference | |

## Invitation for private use

> Hello [recipient], would you be willing to review a synthetic discharge case
> independently? I’m checking whether a proposed evaluation reference faithfully
> reflects the notes. First, you would read the source alone and return your
> observations. Then I would send the proposed reference for comparison. The
> material is for evaluation only and must never guide patient care.
>
> Please tell me privately about any previous involvement or conflicts. If you
> are interested, I’ll explain how I would record your credentials and feedback
> with your consent, and agree a private return route before we start. Please
> leave out real patient information. You are welcome to decline.
>
> Thank you, [sender]

## Issue the forms in sequence

Give the reviewer one form at a time. Keep this index, prior decisions, scores and
generated drafts out of the first stage. Agree a private return route in advance.
Use source line numbers and finding codes in returns. Keep any case text, including
synthetic text, under `evals/scenarios/` or `evals/runs/` only. Never post completed
forms or include real patient information. Preserve each dated response before
the next stage.

For a blind review, send the self-contained stage 1 handout privately. Send
the stage 2 handout only after the first response is recorded. The linked
Markdown files are coordinator templates. Sharing the repository or a PR
link with the first handout could disclose previous findings.

| Stage | What to provide | Evidence to retain |
|---|---|---|
| 1 | [Source-only form](01-source.md) and its linked five-line input | Independent expectations, limits and any previous exposure |
| 2 | [Reference form](02-reference.md) and the provisional output identified there | Claim-by-claim comparison and a decision tied to that exact reference |
| 3 | [Replay form](03-replays.md), if reviewing the three historical runs | Independent review of the recorded grades and control failures |

A reviewer who has seen the reference cannot be described as blind to it. Stage 3
assists adjudication. It cannot validate the reference in place of stages 1 and 2.

## Record the outcome

Record the reviewer code, dates, source and reference hashes, private evidence
reference, findings, dissent and CSO disposition. Keep the original submission and
record any later corrections separately. If revisions are requested, preserve the
old version and seek independent review of the changed text. Until the clinician
validates the exact reference against the source, keep it out of scored gold.
If a response is missing or incomplete, or disagreements remain unresolved,
record the outstanding questions and retain provisional status.

This review cannot close an incident, approve a release or replace the post-fix
acceptance tests. For a demonstration, disclose both limitations before it starts
as described in [notice #28](https://github.com/shinatxo/ai-discharge-summary/issues/28).
