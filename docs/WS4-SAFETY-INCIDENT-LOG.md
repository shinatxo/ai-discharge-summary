# WS4 — Safety Incident Management Log

**AI Discharge Summary Assistant**
Document version **1.5 · 22 December 2026 · CSO approval for synthetic demonstration documentation only (§6)** · Author: Shina Oguntoye

**Containment update · 15 December 2026.** The [verification record](#containment-verification)
postdates the v1.1 sign-off at `90ec175`. See §6 for its separate change record.

Versions 1.4 (19 December 2026), 1.3 (19 December 2026), 1.2 (18 December 2026) and 1.1 (15 December 2026), and version 1.0, the historical issue of 27 September 2026, are in §6.

Produced under **DCB0129 v4.2** §3.6.1 (*"The Manufacturer MUST maintain a Safety Incident
Management Log"*) and §7.2.5 (*"A record of safety incidents, including their resolution, MUST be
maintained by the Manufacturer in a Safety Incident Management Log"*), with the fields prescribed
by **DCB0129 Implementation Guidance v3.2 §3.6** (`docs/DCB0129-Implementation-Guidance-v3.2.pdf`,
p. 31). Closes safety-case non-conformance **NC-2** (`WS4-SAFETY-CASE.md` §10.3) — **closed 27 Sep 2026**, on
approval with WS4 v1.4 and publication. Part of the Clinical Risk Management File; referenced from `WS4-SAFETY-CASE.md` and
`WS4-HAZARD-LOG.md`.

> **This log is public.** Keep all clinical text out of it, including synthetic and
> de-identified content. Keep personal details private. Refer to evidence by generation ID,
> hash, ledger object key or file path. The private evidence store is unavailable. Follow
> the interim procedure in §4. This system is for synthetic data only. Any entry of real
> patient information is a category E incident (§2). Capture no content in that case.

---

## 1. How an incident is reported — the published contact

| Route | Use it for | Where it is published |
|---|---|---|
| **GitHub issue**, template *Safety incident* (label `safety-incident`) | Anything that can be described without personal information | `README.md` → *Reporting a safety concern*; `.github/ISSUE_TEMPLATE/safety-incident.md` |
| **Email** — shinaoguntoye@hotmail.co.uk, subject "Safety incident" | Anything that might identify a person, anything that should not be public, and **any report that real patient data has been entered** | Same places |
| **Self-reported** | Anything the author, the canary, an alarm, an eval run or a verification pass finds that has — or could have — a patient-safety effect | This log directly |

**Commitments, stated honestly for a one-person project:** acknowledge within **2 working days**;
clinical risk assessment (§2) within **5 working days**; *made safe* the same day as the
assessment for anything scored 3 or above. These are targets, not a service level, and the key
performance indicators in §5 measure them.

IG v3.2 §7.2 asks that the process let users report, provide a central point of contact, and advise
the user community. Here the central point is the author; advice to users is a pinned GitHub issue
plus a line in `README.md` for the duration of an open incident rated 3 or above.

---

## 2. What happens to a report — the process (IG v3.2 §7.2)

1. **Log it immediately.** Assign the next reference number, `INC-YYYY-NNN`. Record
   *Reported by*, *Reported date* and a summary without personal details or case text.
   Follow §4 immediately to record available evidence references and any capture gaps.
   Do not delay logging while awaiting evidence or access to storage.
2. **Assess clinical risk** with the scheme the hazard log already uses — severity × likelihood of
   re-occurrence → risk level 1–5 (`WS4-HAZARD-LOG.md` §2.3) — and answer IG v3.2's three questions
   in the *Clinical risk assessment* field:
   - **Is it a new hazard?** If yes, add it to the hazard log.
   - **Is it a realisation of a recorded hazard?** If yes, name the `HAZ-nn`.
   - **Have clinical risk controls failed?** If yes, name which ones, and re-examine that
     hazard's residual.

   **Categories**, for triage:
   - **A** — unsafe clinical content in an output: invention, omission, corruption or disclosure.
   - **B** — a control failed to operate: gate, flag, review state or residency.
   - **C** — integrity of the audit trail or ledger.
   - **D** — availability at the point of use.
   - **E** — real patient data entered into a synthetic-only system.
3. **Make it safe.** Apply short-term risk controls and record the *Made safe date*. In rising order
   of force:
   - pin a warning issue and add a README line;
   - disable the canary, if it is the source. **Do it in `.github/workflows/ci-cd.yml`**
     (`CanaryEnabled=off`) and push. CI pins the value, so a hand change to the stack is undone by
     the next push to `main` — which may well be the commit that logs this incident;
   - **stop generation** by setting the dispatcher's reserved concurrency to 0:
     `aws lambda put-function-concurrency --function-name discharge-audit-dispatcher --reserved-concurrent-executions 0`.
     New requests are throttled. The status endpoint and any in-flight worker are unaffected, the
     audit trail is untouched, and CloudFormation leaves the setting alone because the template does
     not manage it. **Check CloudWatch directly** for alarm states and the latest canary
     result. An enabled canary is expected to fail if it runs during the stop. Check the
     timestamp so an earlier success cannot be mistaken for a current result. Alarm emails
     have been delivered since 17 Dec 2026 ([HAZ-14](WS4-HAZARD-LOG.md#haz-14--service-unavailable-at-the-point-of-discharge); INC-2026-004).
     **Undo** with
     `aws lambda delete-function-concurrency --function-name discharge-audit-dispatcher`.
     Check CloudWatch again after restoration to confirm recovery. Log the stop and
     restoration times in the *Journal*, along with the time and result of each check.
     Flag any verification still pending. Do not delete the API route by hand. The next
     deploy would silently reverse that change.
   - **For category E:** also purge the affected `ResultsTable` item and, from W11, its trace
     items, record that the purge happened, and treat it as a **personal-data breach** for DPIA
     R-17 purposes. The data is deleted; the fact of the incident is not.
4. **Find the root cause.** Fill in the *Cause* field. Where the cause is a control, apply
   `WS4-HAZARD-LOG.md` HAZ-13: verify the verification instrument against its source of truth.
5. **Put a permanent control in place, then close.** Record the *Closed date*, and record the
   permanent control in the *Journal*. If the incident changed clinical risk, the hazard log is
   updated and — where required — the Clinical Safety Case Report is re-issued (DCB0129 §7.3.3),
   with CSO approval. The fix is released through the normal release route (the W7 release
   register, once it exists).
6. **Tell people.** Close the pinned issue with a resolution note, and remove the README line.

---

## 3. The log

The fields are IG v3.2 §3.6's ten, in its order. One column is added — **Hazard link** — so the
log and the hazard log cross-reference each other.

| Reference | Reported by | Reported date | Incident summary | Clinical risk assessment | System release | Journal | Made safe date | Closed date | Cause | Hazard link |
|---|---|---|---|---|---|---|---|---|---|---|
| **INC-2026-001** | Author. Found by Claude, an AI assistant, during a demo rehearsal (corrected in v1.5) | Found 5 Dec 2026. Logged 15 Dec 2026. | **Open · Category A.** PART A introduced an unsupported assertion. PART B acted on it and falsely attributed the action to the source. This synthetic case was outside the library and is now S19. | **Existing HAZ-06. Major (single) / Medium → 3 — Undesirable.** Control 2 failed. Control 3 did not run on the live generation. The attribution also raises HAZ-13. See RA-01–06 in the [addendum](WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#risk-reassessment). | Released configuration per v1.4 (27 Sep 2026). Stack `discharge-audit`, prompt v0.7, `ModelId=anthropic.claude-sonnet-4-6` (eu-west-2, on demand), `PatientV2SecondPass=on`, `PromptCaching=on`. The last deploy before the incident completed on **30 Nov 2026 at 16:06:27 UTC** (`WS4-RELEASE-LOG.md`, row 12). CloudFormation reports `LastUpdatedTime=2026-11-30T16:05:53.633Z` and `UPDATE_COMPLETE` (checked 15 Dec 2026). | **5 Dec 2026** — Claude, an AI assistant running a demo rehearsal for the author, identified the failure by comparing the output with the source, and told the author that day. Job `01M933FY04FH8NK5N1F9903CD2`, `input_sha256` `3fa174dff38e9d5713d09a7460c318fbb5d0f63c334cc75d8467c49530d8b506`. Output hashes are in the audit row. The author did not export the drafts within the 24-hour window. The only surviving original text is in the author's local demo recording, outside the evidence store (§4).<br>**7 Dec 2026** — The author demonstrated the failure to a UHDB Medical Information Officer.<br>**15 Dec 2026** — The author logged the incident and added S19. At the author's request Codex ran three cold replays with the matching input hash. Only r1 reproduced the PART A D2 failure. None reproduced the PART B rationale. The CSO reassessed HAZ-06 and requested the measures below. Six full working days elapsed between detection and logging (7–11 and 14 Dec). Both acknowledgement and assessment missed their targets.<br>**15 Dec 2026** — The CSO confirmed the operating restrictions and Codex verified both public warnings. See [containment verification](#containment-verification).<br>**22 Dec 2026** — Correction (v1.5). Versions 1.1 to 1.4 said the author identified the failure. The record of the 5 December session shows that Claude ran the rehearsal, entered the synthetic case and identified the failure. Claude drafted this entry, Codex revised it and the author approved it without correcting this point. The incident does not show that clinician review would have detected the failure. Dates, category, risk level and status are unchanged. | 15 Dec 2026 | — | **Provisional.** Completion of a familiar pattern is a hypothesis. The library lacked this case. The replays establish recurrence only. | HAZ-06 (primary), HAZ-13 |
| **INC-2026-002** | Author, S19 clinical review | Found and logged 15 Dec 2026. | **Open · Category A.** A historical value became a new instruction without supporting evidence. The initial draft reference shared that assumption. | **Existing HAZ-06. Major (single) / Medium → 3 — Undesirable.** Control 4 did not prevent the error. The reference and initial interpretation of control 3 masked it. See CA-01–03 and RA-01–06 in the [addendum](WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md). | Cold replay on 15 Dec 2026 using the `discharge-audit` settings from the 30 Nov 2026 16:06:27 UTC deploy (row 12). Direct Bedrock in eu-west-2, `anthropic.claude-sonnet-4-6`, prompt v0.7, `PatientV2SecondPass=on`, `PromptCaching=on`. | **15 Dec 2026** — The CSO identified a separate finding in the same S19 evidence, clarified D4 and adjudicated r1, r2 and r3 FAIL. The original provisional grades remain available. These were three replays of one input. There is no separate live job ID. The CSO requested separate tracking and closure. Acknowledgement and assessment were both on the day of detection.<br>**15 Dec 2026** — The CSO confirmed the operating restrictions and Codex verified both public warnings. See [containment verification](#containment-verification). | 15 Dec 2026 | — | **Under investigation.** The review established the reference and scoring gap. The generation mechanism remains uncertain. | HAZ-06 (primary), HAZ-13 |
| **INC-2026-003** | Author, W10 verification (self-report) | Found 15 Dec 2026. Logged 17 Dec 2026. | **Open · Category B.** Verification of the unreleased W10 clinician review gate found release controls that could let a document leave with an earlier, unreviewed or incomplete instruction. The whole-gate review found an approval surviving a medicines change, a final decision able to finish review over an open correction, identity and print gating gaps, and text-direction controls. CSO review on 16–17 Dec found further gaps in correction and recovery. No released configuration contains the gate and no patient was exposed. The findings are tracked as test issues TI-W10-01 to TI-W10-41 in the v2.0 Clinical Safety Case Report working draft (unissued; not yet published): TI-W10-01 to TI-W10-15 from the whole-gate review and the CSO review; TI-W10-16 to TI-W10-27 from Codex's first review of the integration candidate, PR #34 (CSO decision 42); TI-W10-28 from its fix plan (decision 44); TI-W10-29 to TI-W10-31 from the check of its fix build (decision 45); and TI-W10-32 to TI-W10-41 from Codex's re-check of the corrected build (decision 47). | **New HAZ-25 (primary): Major (single) / Medium → 3 — Undesirable.** Related new hazards HAZ-26 to HAZ-29 and existing HAZ-04 (retained at 4), assessed by CSO decisions 2 and 5–9 on 16 Dec 2026. Controls failed: the review gate's release holds. | **None released.** Local branches `task/w10-release-blockers` (`e59fd94`) and `task/w10-delivery-controls` (`3c84a86`) from `feat/agentic-pipeline` at `c042fc9`; not pushed and not deployed. Both are combined in the integration candidate, PR #34 (`task/w10-integration`, pushed at `eaadfa1` and again at `114767c`, open into `feat/agentic-pipeline`; not merged and not deployed). The live `discharge-audit` stack does not contain the review gate (its last deploy, 17 Dec 2026 15:50 UTC, `WS4-RELEASE-LOG.md` row 13, changed alarm delivery only). | **15 Dec 2026** — Codex (Astra 6.3) completed the whole-gate review of `c042fc9` and reported five blocking findings. The W11 cut-over was held.<br>**15–16 Dec 2026** — The findings were fixed on local branches. An independent technical recheck of blocker 3 passed at `e59fd94`. The P2 line is not yet integrated.<br>**16–17 Dec 2026** — Shina Oguntoye, CSO, recorded decisions 1–22 in the unissued v2.0 working drafts, including seven new hazards and requirements for correction and recovery.<br>**17 Dec 2026** — The CSO decided to log the findings as one combined incident with a test-issue register (decision 23). Acknowledged within two working days. No new public notice: no released configuration contains the gate, and notice #28's demonstration restrictions already apply.<br>**18 Dec 2026** — Codex's first review of the integration candidate (PR #34 at `eaadfa1`) said "Do not merge", and the PR's CI run failed. The CSO accepted both as a hold (decision 42; TI-W10-16 to TI-W10-27) and approved the fix plan (decision 44; TI-W10-28).<br>**19 Dec 2026** — The check of the fix build found three further gaps, ruled to be corrected before the push (decision 45; TI-W10-29 to TI-W10-31). The corrected build was pushed at `114767c` (decision 46). Codex's re-check of it said "Do not merge"; the CSO accepted that as a hold (decision 47; TI-W10-32 to TI-W10-41) and approved the fix plan (decision 48). Nothing containing the gate has been released. | 15 Dec 2026 | — | **Under investigation.** Client-side holds and server eligibility rules could leave an earlier approval in force after an interrupted, dismissed or uncertain correction. | HAZ-25 (primary), HAZ-04, HAZ-19, HAZ-26, HAZ-27, HAZ-28, HAZ-29 |
| **INC-2026-004** | Author, live-stack check (self-report) | Found 17 Nov 2026. Recorded as a known issue against HAZ-14 on 30 Nov 2026. Logged 17 Dec 2026. | **Closed · Category B.** The seven CloudWatch alarms on the live `discharge-audit` stack evaluated, but their email notifications were not delivered, because the alerts SNS topic used the AWS-managed SNS key, whose key policy CloudWatch cannot use. An alarm was visible only in the CloudWatch console. Fixed on 17 Dec 2026. Synthetic demonstration only; no patient exposed. | **Existing HAZ-14. Minor (single) / Medium → 2 — Acceptable where further reduction is impractical; not as low as practicable while the fix was outstanding.** Control 3 failed, so an outage could go unnoticed. The clinical effect remained delay, with manual drafting as the fallback. CSO decision 24 (17 Dec 2026) returns HAZ-14 to Open in the v2.0 working draft because a manufacturer action was outstanding; decision 28 raises its v2.0 residual to 2, and decision 32 scores this incident at 2. The signed v1.4 entry is not re-scored. | Released configuration per v1.4 (27 Sep 2026). Stack `discharge-audit`; last deploy before the fix 30 Nov 2026 16:06:27 UTC (`WS4-RELEASE-LOG.md`, row 12). The defect was present at detection and at that deploy; the deploy in row 13 fixed it. | **17 Nov 2026** — The author confirmed that alarm emails were not delivered.<br>**28 Nov 2026** — A fix (a customer-managed key granting CloudWatch) was proven on the separate `discharge-eval` stack.<br>**30 Nov 2026** — Recorded as a known issue against HAZ-14 control 3 on `main`, with the fix planned for the W11 cut-over.<br>**15 Dec 2026** — The W11 cut-over was held after the W10 whole-gate review.<br>**17 Dec 2026** — Shina Oguntoye, CSO, decided to log the defect as an incident, return HAZ-14 to Open in the v2.0 working draft and fix the live stack ahead of W11 (decision 24). Both response targets were missed because the defect was handled as a known issue rather than an incident.<br>**17 Dec 2026** — Shina Oguntoye, CSO, scored the incident at level 2 (decision 32) after reassessing HAZ-14 (decision 28), approved the plan and route for the live fix (decision 33) and accepted the alarm-name prefix boundary Codex raised (decision 34).<br>**17 Dec 2026 15:50 UTC** — The fix was deployed to `discharge-audit` (PR #32, `50ea301`, CI run 50092957961). A forced ALARM on `discharge-audit-dispatcher-errors` at 15:50:38 UTC was delivered: alarm history "Successfully executed action", and the email was received at 15:50 UTC. The alarm returned to OK by itself at 15:52:17 UTC.<br>**18 Dec 2026** — Release-log row 13 published; the incident closed (decision 24). | 17 Dec 2026, 15:50 UTC | 18 Dec 2026 | The alerts topic was encrypted with the AWS-managed SNS key. Its policy cannot be changed to allow CloudWatch to publish. | HAZ-14 (primary) |

**Evidence and action journal shared by both incidents**

**Before publication on `main`**

- **15 Dec 2026** — Codex saved the [S19 evidence](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md)
  in commit `04005b5`. The [retrospective adjudication](../evals/runs/run-2026-12-15-s19-v0.7-patient-v2-cache/README.md#retrospective-adjudication)
  uses those same outputs. Neither incident exposed a patient. ADR-009 was not run.
- **15 Dec 2026** — At the CSO's request Codex published and verified [pinned notice #28](https://github.com/shinatxo/ai-discharge-summary/issues/28).
  The README warning is in [PR #27](https://github.com/shinatxo/ai-discharge-summary/pull/27).
  Publication on the default branch and verification of the demonstration restrictions
  remain outstanding. Use only synthetic data and disclose both limitations before each
  demonstration. Clinical release remains withheld.
- **15 Dec 2026** — Shina Oguntoye, CSO, [approved the revised documentation](WS4-SAFETY-CASE.md#132-documentation-approval-for-synthetic-demonstrations)
  at `90ec175` for synthetic demonstrations only. Both incidents remain open and await
  verified containment.

### Containment verification

- **15 Dec 2026** — After [PR #27](https://github.com/shinatxo/ai-discharge-summary/pull/27)
  merged at 14:26 UTC, Codex verified the [README warning on `main`](https://github.com/shinatxo/ai-discharge-summary/blob/74ade449bcadb0b8cac081c073434a720a1c489b/README.md?plain=1#L3-L8)
  at `74ade44` and confirmed that [notice #28](https://github.com/shinatxo/ai-discharge-summary/issues/28)
  was open and pinned. The merge triggered no deployment.
- **15 Dec 2026** — Shina Oguntoye, CSO, confirmed that the restrictions were in force
  from this date. Only synthetic data may be used. Both limitations must be disclosed
  before every demonstration. Generated drafts must never inform clinical decisions or
  enter patient records. Clinical release remains withheld.
- **15 Dec 2026** — Codex updated notice #28 to reflect the merge. Both incidents met the
  [containment criteria](WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#containment-and-disposition)
  on 15 December. **Both remain open** pending separate
  [corrective actions and closure tests](WS4-SAFETY-CASE-ADDENDUM-2026-12-15.md#corrective-actions-and-verification).
  Keep the README warning and pinned notice in place while either incident is open.

**Field notes:**
- **System release** is the configuration as `WS4-SAFETY-CASE.md` states it — prompt version (from
  W11, `pipeline_version`), stack name and last deploy time, and the parameters that matter. It is
  never just a commit.
- **Journal** entries are dated, and each one says who, when and what (IG wording).
- **Reported by** uses a role for self-reports, or the reporter's chosen public handle
  or “by email” for other reports. Keep contact details in private correspondence.

---

## 4. Evidence — capture, preservation and the trace export (ADR-009)

**Category E takes precedence.** If real patient data has been entered, capture no content.
Record only the generation ID, the `input_sha256` and the item keys as evidence, then
follow the purge procedure in §2, step 3. Do not export or copy the content anywhere.

**Interim procedure while the private evidence store is unavailable**

- Record available IDs, hashes, object keys and paths promptly. In the *Journal*, identify
  any evidence that could not be preserved, why and when. Do not use an alternative
  location for material that requires the private store.
- Keep synthetic evaluation cases and their outputs only in `evals/scenarios/` and
  `evals/runs/`. Label replays separately from the original generation. An input hash
  match identifies the input. It cannot recover the original output.
- For INC-2026-001 the 24-hour export window passed without an export. The recording
  identified in §3 remains outside the store. The S19 replays are separate evidence.

**Retention and capture.** Check the applicable deadline immediately. All exports to
the private store below depend on that store being available.

| Evidence | Where | Expires | How to capture it |
|---|---|---|---|
| Audit row (hashes, model, times, status) | `AuditTable`, `PK = USER#<sub>`, `SK = GEN#<id>` | Never (ADR-007) | Reference by generation ID. No copy is needed; it is hash-only |
| Ledger copy of every change to the row | S3 Object Lock bucket | `LedgerRetentionDays` — **183 days** from the W1 change set (1 day before it) | Record the object keys. If the investigation may outlast retention, copy the objects to the private store when available or record the gap |
| The three drafts | `ResultsTable` `RES#<id>` | **24 hours** (served for 24 h, physically deleted within a few days) | Export immediately to the private store only if available. Otherwise record the gap |
| **Step traces** *(from the W11 cut-over)* | `TraceTable`, `PK = GEN#<id>` | **30 days** | Use the procedure below only when the private store is available. Otherwise record the gap |
| Lambda logs | CloudWatch | 30 days | Filter on the generation ID; they contain no clinical content |

**Future trace export procedure** — ADR-009 (b) and DPIA §7.2. Use only after the W11
cut-over with a working private store. Category E is always excluded.

1. **Export, don't extend.** No code path removes a `ttl`. From **AWS CloudShell** — inside the
   account, so nothing touches a laptop disk — pipe the query straight into the private evidence
   store:
   ```bash
   aws dynamodb query --table-name discharge-audit-traces \
     --key-condition-expression "PK = :p" \
     --expression-attribute-values '{":p":{"S":"GEN#GENERATION_ID"}}' --output json \
   | aws s3 cp - "s3://EVIDENCE_BUCKET/INC-YYYY-NNN/trace-raw.json" \
       --sse aws:kms --sse-kms-key-id alias/discharge-audit-audit
   ```
   Never save it to a laptop, and never put it in the repository.
2. **De-identify, in CloudShell, into a second object.** Read `trace-raw.json` from the store and
   write `trace-deid.json` next to it with the patient identifiers removed:
   - the facts object's patient-identifier fields;
   - the identifier lines in PART A's header;
   - any quote that contains an identifier.

   Keep the clinical content, because the investigation needs it. Then delete `trace-raw.json`,
   unless the investigation needs the identifiers — in which case say why in the *Journal*.
   The raw object stays under the store's access control either way.
3. **Record the export in the *Journal*:** who exported it, when, which item keys, and whether it
   was de-identified.
4. **Retention:** the de-identified export becomes part of the Clinical Risk Management File and is kept **for the
   life of the Health IT System** (DCB0129 §3.1.2). This is the one place patient-derived content
   outlives 30 days, and the privacy notice (v1.4) and DPIA (§7.2) say so.

**Outstanding action for the manufacturer.** The private evidence store does not exist yet.
ADR-009 schedules it for the first incident that needs it or the W11 cut-over, whichever
comes first. INC-2026-001 has already exposed the capture gap. The manufacturer must
create and verify the store and record the outcome.

**Planned controls**

- a dedicated S3 bucket in the same account and region;
- SSE-KMS with the existing CMK;
- Block Public Access on and versioning on;
- access for the author/CSO principal only;
- no lifecycle expiry.

---

## 5. Key performance indicators (IG v3.2 §7.2)

Reported in the *Journal* of each incident, and summarised here at each safety-case re-issue:

- time to acknowledge (target: 2 working days);
- time to clinical risk assessment (target: 5 working days);
- time to made safe;
- time to close;
- open incidents by risk level.

**15 December 2026** — Two open incidents at level 3. Both met the same-day
containment target measured from clinical risk assessment (§1).

**18 December 2026** — Three open incidents: INC-2026-001 and INC-2026-002 at level 3 on the released
demonstration configuration, and INC-2026-003 at level 3 on unreleased code. INC-2026-004, at level 2
on the released configuration, was made safe on 17 Dec 2026 and closed on 18 Dec 2026. Its acknowledgement
and assessment targets were missed because the defect was first handled as a known issue.

| Incident | Acknowledgement | Clinical risk assessment | Made safe | Closure |
|---|---|---|---|---|
| INC-2026-001 | Logged 15 Dec after detection on 5 Dec. The two-working-day target was missed. | 15 Dec. The five-working-day target was missed. | 15 Dec 2026, 10 calendar days after detection | Open |
| INC-2026-002 | Same day, 15 Dec | Same day, 15 Dec | 15 Dec 2026, day of detection | Open |
| INC-2026-003 | Logged 17 Dec, two working days after detection on 15 Dec. Target met. | 16 Dec through CSO decisions 2 and 5–9. Target met. | 15 Dec 2026, day of detection (W11 hold) | Open |
| INC-2026-004 | Logged 17 Dec after detection on 17 Nov. Target missed. | 17 Dec (CSO decision 24). Target missed. | 17 Dec 2026, 30 days after detection | 18 Dec 2026 |

---

## 6. Change control

| Version | Date | CSO approval | Change |
|---|---|---|---|
| **1.5** | 22 Dec 2026 | Approved by Shina Oguntoye for synthetic demonstration documentation only | Correct who identified INC-2026-001: Claude, an AI assistant, not the author. Amend *Reported by* and the 5 December journal entry, add a dated correction entry, and state that the incident does not show that clinician review would have detected the failure. No incident's status, category, level or dates change. |
| **1.4** | 19 Dec 2026 | Approved by Shina Oguntoye for synthetic demonstration documentation only | Name test issues TI-W10-32 to TI-W10-41 in INC-2026-003 and record its progress to 19 Dec 2026 (CSO decisions 46 to 48). No incident's status, category or level changes. |
| **1.3** | 19 Dec 2026 | Approved by Shina Oguntoye for synthetic demonstration documentation only | Name test issues TI-W10-16 to TI-W10-31 in INC-2026-003 and record its progress to 19 Dec 2026 (CSO decisions 42, 44 and 45). No incident's status, category or level changes. |
| **1.2** | 18 Dec 2026 | Approved by Shina Oguntoye for synthetic demonstration documentation only | Record INC-2026-003, the W10 verification findings on unreleased code, as one category B self-report with a test-issue register in the v2.0 working draft (CSO decision 23), and INC-2026-004, undelivered alarm notifications on the live stack, under HAZ-14 (CSO decisions 24 and 32), closed on publication of `WS4-RELEASE-LOG.md` row 13 (decision 24). Update the alarm-email line in the stop procedure. |
| Containment update | 15 Dec 2026 | CSO confirmed the operating restrictions. No separate approval of this update recorded. | Record publication, verification and made-safe dates for both incidents. Retain the open status of each incident and the original assessment history. |
| **1.1** | 15 Dec 2026 | [Approved by Shina Oguntoye for synthetic demonstration documentation only](WS4-SAFETY-CASE.md#132-documentation-approval-for-synthetic-demonstrations) | Record INC-2026-001 and INC-2026-002 under HAZ-06, the dated reassessment, public notice and outstanding actions. Require direct CloudWatch checks during a stop and after restoration. Document interim evidence handling, capture gaps and the distinction between original and replay evidence. Preserve the category E prohibition on content capture. |
| **1.0** | 24 Sep 2026 (drafted) · 27 Sep 2026 (approved) | **Approved 27 Sep 2026**, with `WS4-HAZARD-LOG.md` / `WS4-SAFETY-CASE.md` v1.4 (§13.1) | First issue. IG v3.2 §3.6's ten fields, plus a hazard link. Published contact: GitHub issue template + email. Process follows IG v3.2 §7.2. Evidence-capture table covers every store's expiry. ADR-009 trace-export procedure, de-identified on export by default. The private evidence store is declared as not yet existing. Checked by an independent verification pass the same day: made-safe steps now go through CI where CI pins the value; the trace export runs in CloudShell straight to the store; category E captures nothing |
