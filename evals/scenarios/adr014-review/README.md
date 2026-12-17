# Independent review of step 03a

**Coordinator checklist and blank forms. Synthetic cases only.** This
file refers to the expected outcomes. Keep it, repository links and
the [manifest](../adr014-manifest.json) out of blind handouts. No clinical
review, recruitment or consent is evidenced by these forms.

## Before issuing material

1. Meet the gate in [03A-X5][review] before issuing anything to a reviewer:
   (a) the CSO formally confirms the written recruitment process; (b) each
   new reviewer's competency record is created before their task and kept
   private. It covers competence, independence, prior exposure, conflicts,
   and consent for credentials and coded feedback. If either is outstanding,
   stop and return the gap to the CSO. The Run 4 record is not part of
   this gate.
2. Recruit privately. Check relevant clinical scope, grade, experience,
   registration, independence, conflicts and previous exposure before the
   task. Seek another clinician if independence is compromised. Agree
   separate permissions for credentials and coded feedback, who may see
   them, retention and a private return route. Keep identity and credentials
   in the restricted competency record, separate from findings.
3. Freeze the revision. Run `python evals/check_protected_facts.py` and
   require a zero exit. Record the commit, rule version and reported
   manifest SHA-256. Use [the fixtures](../adr014-controls.json) only at the
   recorded revision. Keep a private mapping of random source and proposal
   codes to the exact digests. Group proposals by source digest.
4. Arrange additional unseen positive and negative cases independently.
   Keep them separate from the 44 development sources. Include mixed
   items, uncertainty, conditional information, competing responsibilities,
   alternative wording, omissions and conflicts. [03A-X3][review] also
   requires list match and mismatch in both source orders, plain
   continuation, a listed immediate restart with a gap, a second detail
   block that refers back to the earlier amount, and competing holds.
   Someone other than the author fixes the expected outcomes before the
   cases are run. Freeze their inputs, proposals and independent
   expectations before evaluating them. Preserve the original version and
   use fresh unseen cases after tuning.

## First return · source only

Issue one copy of each distinct source under an opaque code in shuffled
order, preserving line numbers. Withhold the original identifiers, hashes,
extractions, implementation, grades and prior findings. Agree a return
date. Record any exposure and its impact on blinding.

| Reviewer code and date | Source code and lines | Subject and role | Polarity, timing, conditions and quantities | Responsibility | Supported fact, confirmation needed or reason to stop |
|---|---|---|---|---|---|
| | | | | | |

## Second return · proposed extractions

Preserve the dated first return before issuing this stage. For each of
the 50 proposals, and separately for the unseen cases, provide the source,
proposed extraction and interpretable plan with confirmation tasks or a
reason for rejection. Check the plan against its digest before presenting
it. A hash alone cannot communicate meaning. Keep expected grades hidden.

| Reviewer code and date | Source and proposal codes | Lines and roles affected | Should pass or stop, with reason | Omission, unsupported addition, wrong task or incorrect rejection |
|---|---|---|---|---|
| | | | | |

## CSO adjudication

Keep completed records private. Use only codes, line numbers and evidence
references in the decision record. Record false acceptances and false
rejections separately. Preserve original findings and any dissent.
Apply [03A-W5][review] to each discrepancy. Recheck affected cases after
correction. Missing responses or unresolved safety-critical disagreements
leave validation outstanding. Return the evidence to the CSO before any
progression. The S19 and S3 reference reviews remain separate.

| Finding code | Version and evidence reference | CSO disposition and date | Correction and retest reference | Open questions |
|---|---|---|---|---|
| | | | | |

[review]: ../../../docs/WS4-CSO-DECISION-LOG.md#rulings
