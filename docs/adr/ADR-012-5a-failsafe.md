# ADR-012 — Step 5a fail-safe: an unsupported change tag or "documented" basis is marked unverified

## Status

**Accepted** — 3 Dec 2026. Decided by Shina (author/CSO), all on 3 Dec 2026:

- about 07:17: accept the m0.2 prompt and add a fail-safe code rule in step 5a, as its own
  change, before the pipeline baseline batch;
- later that morning: the rulings on the plan (items 1, 2, 3, 5, 6 and 9 below still stand);
- about 14:45, after Codex's first review of pull request #19 at `430eac3`: **the fail-safe
  marks only** (ruling 1). This replaced the first design, which rewrote some entries as
  "continued from the drug history". See "Considered and rejected".

Built on `task/5a-failsafe`. It is on `feat/agentic-pipeline` only: nothing on that branch is
live before the W11 cut-over, and the rule needs a hazard-log re-assessment entry before it goes
live (CLAUDE.md (h2)).

It amends one behaviour of ADR-009's step 5a (`docs/ADR-phase1.md`, step table row 5a and
`src/generate/pipeline/reconcile.py`): until now every 5a check was recorded in the trace and
none changed what the clinician sees. ADR-009's text is not edited.

## Context

Step 5a is a model call. It returns one entry per drug with a change tag (`new`, `continued`,
`increased`, `decreased`, `changed`, `stopped`, `withheld`), a basis (`documented` or
`inferred_from_dh`) and citations. Code verifies each citation's quote against the cited lines
and runs checks. The checks were flags in the trace. Steps 8a and 8b rendered the entry as the
model wrote it, with no sign of a failed check.

The author's reading of the 5a m0.2 batch (`w6-pipeline-e09-m02-c02-p04-x5`, 2 Dec 2026; results
read 3 Dec) found two gaps, as reported in the task for this change:

- **A change tag with nothing behind it.** The batch's one D4 Fail (S15, run 4) was a
  drug-history drug that the gold records as continued. The model wrote it as `increased`,
  `documented`, with no discharge citation and no previous dose. Two checks flagged it
  (`missing_discharge_cite`, `previous_missing`). Nothing on the page showed it.
- **"Documented" on a quote that is not about the drug.** Of 35 entries for drug-history drugs
  that the gold marks `inferred_from_dh`, 19 were marked `documented`. Their discharge quotes
  verify, because the words are in the notes. Nothing checked that the quote names the drug.

The m0.2 prompt was accepted as it is. The fix is code after the model call, with no prompt
change. It was built before the pipeline baseline batch because the WS7 baseline is keyed by
`pipeline_version`, which this change alters.

A matcher fitted to the scenarios' wording was ruled out in advance. An earlier text matcher
(fix 5, the "DH: nil" false alarm) cleared 2 of 17 cases on replay and was dropped (decision D5,
2 Dec 2026).

## Decision

One pure function, `apply_failsafe` in `reconcile.py`, runs on the grouped entries after
`group_reconciliation` (item 5). It needs no notes and no model, so it runs the same on a saved
5a output. It lives in step 5a, not in 8a or 8b, so the trace, the rendering and the stored
units all read one result.

**The conditions**, per entry:

| | Condition | Fixed word in the trace |
|---|---|---|
| (a1) | A change tag with no previous value: `increased` or `decreased` with no previous dose; `changed` with no previous dose and no previous frequency (item 9) | `change_previous_missing` |
| (a2) | A change tag with no verified discharge citation | `change_no_verified_discharge_cite` |
| (b) | Basis `documented` and no verified discharge citation that names the drug | `documented_cite_not_naming_drug` |

**"Names the drug"** (item 2) means the entry's whole `drug` field is found in the citation's
quote. Both are normalised as step 3 normalises a quote, then case-folded. The match is at word
boundaries, and a hyphen counts as part of a word. One naming citation is enough. There is no
alias list and no abbreviation rule. No match means the entry is marked.

**The one action: the entry is marked unverified** (`marked_unverified`). Where any condition
holds:

- `citation_status` becomes `citation_unverified`;
- `reason` is the existing reason, or `failsafe_unsupported`;
- `failsafe` is `{action, reasons, model}`, where `model` holds what the model wrote (tag, basis,
  dose, route, frequency, previous) and its citation status and reason before the mark.

**The guarantee.** The fail-safe never retags an entry and never changes a value. It only
marks. The drug, tag, basis, dose, route, frequency, previous value, conflict flag, citations
and checks stay exactly as the model wrote them, for every tag. It never drops, adds or
reorders an entry (item 1). A conflict entry is kept as written like any other, with its
disputed field still blank if the model left it blank, and is marked if a condition holds. A
disputed value the model supplied is preserved. A marked conflict entry carries both warnings.
Where no condition holds, the entry is unchanged and its `failsafe` is null.

**What the guarantee covers.** The fail-safe acts only on an entry where (a1), (a2) or (b)
holds. Condition (b) checks that a verified discharge citation *names* the drug. Nothing here
checks that a citation supports the change, the dose or the previous value. An example from
Codex's re-check: the drug history and the TTO both say 5mg, and the model writes an increase to
10mg, previous 5mg. A previous value is given, and the TTO quote verifies and names the drug, so
no condition holds and the entry reaches all three drafts unmarked. See "Known limits".

**What the reader sees** is the existing wording for an unverified entry (item 6), with no new
text: "(source not verified — check the notes)" in PART A and PART B, and "[to be confirmed —
source not verified]" in PART C. In PART B a marked `continued` entry is listed on its own line
and is not counted under "Continued unchanged".

The fail-safe never *introduces* the "inferred from drug history" wording, but it keeps it
where the model wrote basis `inferred_from_dh`. A marked inferred entry shows both notes:
"[inferred from drug history — confirm]" and "(source not verified — check the notes)" in PART A
and PART B; "[to be confirmed — in the drug history, not on the discharge list]" and "[to be
confirmed — source not verified]" in PART C.

> **Note, 10 Dec 2026 (W10 PR 3; `feat/agentic-pipeline` only, live from the W11 cut-over).**
> The wording on an entry the fail-safe marked has changed. Such an entry now reads "(flagged by
> an automatic check — check the notes)" in PART A and PART B, and "[to be confirmed — flagged
> by an automatic check]" in PART C, in place of the unverified wording and once per entry. A
> marked inferred entry shows the inferred note, then that mark. The unverified wording stays
> on an entry whose citation did not verify and that the fail-safe did not mark. PART B still
> lists a marked `continued` entry on its own line and does not count it under "Continued
> unchanged". Where "Consequences" and "Change control" below quote "source not verified" for
> a marked entry, read the new wording. The fail-safe itself is unchanged: which entries it
> marks, and that it only marks. Decided by Shina (author/CSO), 10 Dec 2026;
> `ADR-013-review-gate.md`, "PR 3: the medicines wording".

**In the trace.** Every entry carries `failsafe`. Step 5a's `counts` gains `failsafe_marked`.
Its `entries_unverified` and `entries_flagged` still count the model's output, before the mark.
The `checks` list still describes the model's output.

**Not changed:** the 5a prompt (m0.2) and its schema, steps 8a and 8b, every scorer, the runner.

## Considered and rejected

**Rewriting the entry as "continued from the drug history"** (the first design: `b285985`, then
`8f2c1a9` and `430eac3`; never merged). Where a condition held and a drug-history quote named
the drug, code set the tag to `continued`, the basis to `inferred_from_dh`, and showed a dose,
route or frequency only if it was found in that quote. Otherwise it marked the entry. The aim
was to reuse the existing "inferred from drug history — confirm" wording.

It was rejected because code that rewrites an entry makes a claim of its own, and each rule
added to keep that claim safe had a gap:

- **Cowork's finding, at `b285985`.** A conflict entry whose discharge quotes did not name the
  drug was retagged as continued, and its blank disputed field was filled with the drug-history
  value: one side of the conflict chosen (HAZ-09). The fix, that a conflict entry is never
  retagged as continued, landed in the code in `8f2c1a9`; `430eac3` documented it.
- **Codex's six P1 findings, at `430eac3`** (review round 1 of pull request #19). Every one came
  from rewriting an entry as continued or from filling in its values:
  1. a withheld drug whose "drug-history" citation quotes the TTO line was retagged as
     continued from the drug history;
  2. a true increase whose discharge quote was clipped of the drug's name was retagged as
     continued at the old dose;
  3. a dose of "2 mg" was accepted as found in "1/2 mg";
  4. on a two-drug history line, with the neighbour left out of the list, the neighbour's dose
     was accepted;
  5. a name clipped from inside a longer one ("codeine" in "dihydrocodeine") counted as a
     drug-history quote naming the drug;
  6. where the notes say no discharge medication is needed, or do not address it, the rewrite
     built a "continued" entry from the drug history.

The author's ruling 1: mark only. Marking closes all seven by construction, because code no
longer asserts a tag, a basis or a value. It still meets the decision of 07:17, within the three
conditions: an entry where (a1), (a2) or (b) holds never reaches the page unflagged. Each of the
seven shapes is a test, and each of the six P1 tests fails against `430eac3`. At `4a11b13` Codex
re-ran its own six reproductions and found all six resolved.

Ruling 1 supersedes the rulings that shaped only the rewrite: the three changes of the morning
(a drug-history quote that names the drug; values from a quote naming the drug alone; (a1)
alone is marked), items 4, 7 and 10, the conflict fix, and one accepted reading of the build.

**A named exception for generic continuation lines** (item 3). The CSO-approved gold records
A5's apixaban, salbutamol, amlodipine and ramipril ("continue regular medications") and S1's
aspirin ("Continue DAPT.") as `documented` on a line that names no drug. An exception would
need a text matcher for such lines, the kind decision D5 dropped. The author ruled: no
exception. These five are marked.

## Consequences

**An entry the rule marks is kept as written and flagged.** S15 run 4's entry will still
read `INCREASED`, now followed by "(source not verified — check the notes)". The fail-safe does
not correct the model. That holds as a control only if the flag is read (HAZ-04).

**D4 does not change.** D4 reads 5a's tag, basis and values, and the fail-safe changes none of
them. S15 run 4 stays a D4 Fail. The replay bar K5 checks that D4's verdicts and findings are
identical before and after.

**Known limits.**

- **The rule checks that a quote names the drug, not what the quote says.** It marks only where
  (a1), (a2) or (b) holds. It does not check that a citation supports the change, the dose or
  the previous value, and previous-dose agreement is not checked at all: no 5a check produces a
  flag for it. This is the limit of step 3 again (it verifies that a quote is in the notes, not
  that a value says what the quote says), which is the January value-faithfulness item, and it
  is the main way this rule could give false assurance (HAZ-13). A test pins Codex's example.
- **One wording for every mark** (for the W10 wording review). "Source not verified" is now
  shown for all three conditions, including where the quote verifies but does not name the
  drug, and where only the previous value is missing.

  > **Note, 10 Dec 2026 (W10 PR 3).** Closed in part. A marked entry no longer says "source not
  > verified": it says "flagged by an automatic check" (the note under "What the reader sees").
  > The page still shows one wording for the three conditions. The review screen names the
  > condition (ADR-013, "Why an entry is marked").
- **Correct entries are marked too.** A5's four drugs and S1's aspirin are marked although the
  gold calls them documented. So is a correct entry whose drug the model writes under another
  name than the notes ("prednisolone" for "Pred", "isosorbide mononitrate" for "ISMN"), or
  whose discharge quote is clipped of the name. A test pins the three gold drugs the name
  limit would reach. Too many marks weaken the flag (HAZ-04).
- **A quote clipped inside a word still names a drug.** `verify_cite` accepts a quote that
  starts or ends inside a word, so "codeine 30mg QDS" cut from "dihydrocodeine 30mg QDS"
  verifies and names "codeine". No condition holds and the entry is not marked. This is the
  root cause of Codex's P1 5. It is not fixed here; it is a follow-up for step 3's validator
  (the January extraction list). A test pins it.
- **A list where none is documented is still released.** Where the notes say no discharge
  medication is needed, an active entry from the model is shown, marked or not, and 5a's
  `reconciliation_check` is `drugs_where_none_documented`. Steps 8a and 8b do not act on that
  check. This is the root cause of Codex's P1 6. It is not fixed here; it is a follow-up for
  W10, with the "notes disagree, confirm" note already owed.

  > **Note, 10 Dec 2026 (W10 PR 3).** Now noted, and still released. Where the status is
  > `none_required` or `not_documented` and an entry is active, steps 8a and 8b print a note
  > directly under the medicines status line: "[the line above and the medicines below disagree
  > — confirm]" in PART A and PART B, and "[to be confirmed — the line above and the medicines
  > below disagree]" in PART C. The job does not fail and the entry is still shown. The review
  > gate refuses 5a until the status or the list is corrected (`status_contradicts_entries`),
  > so no document can be decided while the note shows. One function decides it for 5a's
  > `reconciliation_check`, for the three boxes and for the gate
  > (`reconcile.active_where_none_documented`). Decided by Shina (author/CSO), 10 Dec 2026;
  > `ADR-013-review-gate.md`, "PR 3: the medicines wording".
- **Left as flags in the trace only.** A change tag with basis `inferred_from_dh` and a
  supporting discharge citation (it already carries the confirm note); a change tag with no
  drug-history citation; `conflict_one_side`, `previous_on_unchanged_tag`, `duplicate_drug`.
- **`citation_status` has a second cause.** An entry can be `citation_unverified` because the
  fail-safe marked it. The `failsafe` block and `failsafe_marked` tell the two apart.

**Evidence.** No live call is needed: the rule is deterministic code after the model call. The
evidence is the offline tests, a check on entries built from the 18 gold records, and a replay
on the m0.2 batch's 90 saved records, which the author runs. The author adopted the replay's
pass bars (K0 to K5) on 3 Dec 2026, before any replay output existed; an earlier set (B0 to B7)
was withdrawn with the first design and never run. The bars are in the pull request's
description.

**Change control.** This is a change to the pipeline and to clinical behaviour: which entries
of the medication list in PART A and PART B, and of the medicines box in PART C, carry the
"source not verified" note.

- `pipeline_version` changes, from
  `527d9aa81bc0637ff5775ddb62971ed95e47508d2763783d93c667cea26e63e1` to
  `e9ffeaec0b020141ee8acdf1ea59d7288f8e17ed684d1569fef6b4ce2516c11e`. (The rejected builds were
  `a8dae86cdf5b…` at `b285985` and `57bc3357ddf8…` at `430eac3`.) A WS7 baseline frozen after
  this change is keyed by the new value.
- A hazard-log re-assessment entry is needed before the rule goes live at W11.
  `docs/WS4-HAZARD-LOG.md` and the safety case are not edited here. The hazards it bears on,
  and why:
  - **HAZ-06** (fabrication of a safety-critical field): an unsupported change, or a
    "documented" state with no quote about the drug, now carries a flag. It is not removed.
  - **HAZ-04** (an unreviewed draft): the mark is a control only if it is read, and marks on
    correct entries may dull it.
  - **HAZ-09** (silent resolution of a contradiction): the fail-safe must never choose a side.
    The guarantee above, and a test on a conflict entry, are there for this.
  - **HAZ-13** (a rule scoped too narrowly): the limits above. First, the rule checks naming
    and not content, so an unsupported dose or previous value can pass unmarked. Second, the
    clipped-quote limit.
  - **HAZ-18** (its control 2 is D4 on an altered pre-admission drug): the page now flags the
    S15 run 4 shape, which D4 already fails; D4 itself is unchanged.
  - **HAZ-17** (the patient version): PART C's medicines box carries the "[to be confirmed —
    source not verified]" note on a marked entry. Where the model wrote the entry as inferred,
    PART C also keeps "[to be confirmed — in the drug history, not on the discharge list]". The
    fail-safe no longer introduces that note, as the rejected design did, but it keeps the
    model's, and that note can be untrue to the patient where the model's basis is wrong.
