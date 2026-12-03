# ADR-012 — Step 5a fail-safe: an unsupported change tag or "documented" basis is not shown as written

## Status

**Accepted** — 3 Dec 2026. Decided by Shina (author/CSO): the decision to add the rule and its
scope, 3 Dec 2026 about 07:17; the rulings on the plan and three changes to the rule, later the
same day; and, the same day, the ruling that a conflict entry is never shown as continued, after
Cowork found the defect in the first build (`b285985`). Built on `task/5a-failsafe`. It is on `feat/agentic-pipeline` only: nothing on that
branch is live before the W11 cut-over, and the rule needs a hazard-log re-assessment entry
before it goes live (CLAUDE.md (h2)).

It amends one behaviour of ADR-009's step 5a (`docs/ADR-phase1.md`, step table row 5a and
`src/generate/pipeline/reconcile.py`): until now every 5a check was recorded and none was
enforced. ADR-009's text is not edited.

## Context

Step 5a is a model call. It returns one entry per drug with a change tag (`new`, `continued`,
`increased`, `decreased`, `changed`, `stopped`, `withheld`), a basis (`documented` or
`inferred_from_dh`) and citations. Code verifies each citation's quote against the cited lines
and runs checks. The checks were flags in the trace. Steps 8a and 8b rendered the entry as the
model wrote it.

The author's reading of the 5a m0.2 batch (`w6-pipeline-e09-m02-c02-p04-x5`, 2 Dec 2026; results
read 3 Dec) found two gaps, as reported in the task for this change:

- **A change tag with nothing behind it.** The batch's one D4 Fail (S15, run 4) was a
  drug-history drug that the gold records as continued. The model wrote it as `increased`,
  `documented`, with no discharge citation and no previous dose. Two checks flagged it
  (`missing_discharge_cite`, `previous_missing`). Nothing stopped it reaching PART A and PART C.
- **"Documented" on a quote that is not about the drug.** Of 35 entries for drug-history drugs
  that the gold marks `inferred_from_dh`, 19 were marked `documented`. Their discharge quotes
  verify, because the words are in the notes. Nothing checked that the quote names the drug. An
  entry marked `documented` loses the "confirm against the TTO" note that an inferred entry
  carries.

The m0.2 prompt was accepted as it is. The fix is code after the model call, with no prompt
change. It was built before the pipeline baseline batch because the WS7 baseline is keyed by
`pipeline_version`, which this change alters.

A matcher fitted to the scenarios' wording was ruled out in advance. An earlier text matcher
(fix 5, the "DH: nil" false alarm) cleared 2 of 17 cases on replay and was dropped (decision D5,
2 Dec 2026).

## Decision

One pure function, `apply_failsafe` in `reconcile.py`, runs on the grouped entries after
`group_reconciliation`. It needs no notes and no model, so it runs the same on a saved 5a
output. It lives in step 5a, not in 8a or 8b, so the trace, the rendering, the stored units and
the D4 view all read one result.

**The conditions**, per entry:

| | Condition | Fixed word in the trace |
|---|---|---|
| (a1) | A change tag with no previous value: `increased` or `decreased` with no previous dose; `changed` with no previous dose and no previous frequency | `change_previous_missing` |
| (a2) | A change tag with no verified discharge citation | `change_no_verified_discharge_cite` |
| (b) | Basis `documented` and no verified discharge citation that names the drug | `documented_cite_not_naming_drug` |

Where no condition holds, the entry is unchanged.

**"Names the drug"** means the entry's whole `drug` field is found in the citation's quote. Both
are normalised as step 3 normalises a quote, then case-folded. The match is at word boundaries,
and a hyphen counts as part of a word. One naming citation is enough. There is no alias list
and no abbreviation rule. No match means the safe direction.

**The actions:**

- **Shown as continued from the drug history** (`shown_as_continued_from_dh`). The tag becomes
  `continued`, the basis `inferred_from_dh`, and the previous value is cleared. The existing
  confirm wording then appears in PART A, B and C. This applies only when all four hold:
  - the tag is `new`, `continued` or a change tag;
  - the entry's `conflict` is false;
  - no verified discharge citation names the drug;
  - a verified drug-history citation names the drug.
- **Marked unverified** (`marked_unverified`). The tag, basis and values stay as the model wrote
  them, and the entry's `citation_status` becomes `citation_unverified`. The existing "source not
  verified" wording then appears. This applies to every other entry a condition holds for:
  - a `stopped` or `withheld` entry. It is never retagged: a stop or hold shown as "continued" is
    its own hazard;
  - an entry with `conflict` true. It is never shown as continued. The m0.2 prompt leaves the
    disputed field blank, and showing the entry as continued would fill that field with the
    drug-history value: one side of the conflict chosen, which is the defect m0.2 removed
    (HAZ-09; HAZ-06 for an anticoagulant). The blank field stays blank and "[notes disagree —
    confirm]" still shows. Cowork found this at `b285985` with an invented warfarin entry whose
    two discharge quotes did not name the drug; the author ruled the fix on 3 Dec 2026;
  - a change tag whose verified discharge citation names the drug, where only the previous value
    is missing ((a1) alone). The discharge line is the evidence for the change. Showing the entry
    as continued would hide a documented change;
  - any entry with no verified drug-history citation that names the drug, a new drug included.
    "Continued from drug history" must rest on a drug-history quote about this drug.

**Values on an entry shown as continued.** A dose, route or frequency is shown only if it is
found, whole, in a verified drug-history quote that names this drug and names no other drug
among the record's entries. Otherwise it is blank. The previous value is tried before the
entry's own. The reason: drug-history lines hold several drugs, and a value found in a longer
quote may be a neighbour's.

**Nothing is dropped, added or reordered.** Citations and the `checks` list are not touched;
`checks` still describes the model's output.

**In the trace.** Every entry carries `failsafe`: null, or `{action, reasons, model}`. `model`
holds what the model wrote: tag, basis, dose, route, frequency, previous, citation status and
reason. Step 5a's `counts` gains `failsafe_downgraded` and `failsafe_marked`. Its
`entries_unverified` and `entries_flagged` still count the model's output.

**Not changed:** the 5a prompt (m0.2) and its schema, steps 8a and 8b, every scorer, the runner.
No new clinician-facing or patient-facing text.

**A reading made in the build, accepted by the author (CSO) on 3 Dec 2026.** A change tag with
basis `inferred_from_dh`, no previous value and a discharge quote that does not name the drug is
shown as continued, because the third change keeps a change only where a verified discharge
citation names the drug.

## Consequences

**What the clinician sees.** For A5's apixaban, salbutamol, amlodipine and ramipril (the notes
say "continue regular medications") and for S1's aspirin ("Continue DAPT."), the CSO-approved
gold records `documented`. Under this rule each is shown as continued from the drug history, to
confirm. The author ruled on 3 Dec 2026: confirm, with no exception. D4 tolerates this
(decision 1c). In PART B, an entry shown as continued is listed on its own line and is no longer
counted under "Continued unchanged".

**Known limits, recorded for the W10 wording review** (author's ruling, 3 Dec 2026: the
existing wording is accepted for this change):

1. PART C's "[to be confirmed — in the drug history, not on the discharge list]" is untrue to
   the patient when the drug is on a list under another name, or is covered by a generic line
   such as A5's "continue regular medications". PART C is patient-facing (HAZ-17).
2. "Source not verified" is used where the quote verifies but does not name the drug.

**Other limits.**

- **The name as written.** The matcher compares the drug as the entry writes it. If the model
  writes a fuller name than the notes ("prednisolone" for "Pred", "isosorbide mononitrate" for
  "ISMN"), a correct entry is marked or shown as continued. This errs to "confirm". A test pins
  the three gold drugs this would reach.
- **A true change under another name.** If the discharge line names the drug by an abbreviation
  the entry does not use, a documented change is shown as continued, with the confirm note.
- **Blank values.** A value is blank when the drug-history quote names two of the record's
  drugs, or writes the value differently from the entry. D4 scores a missing dose or frequency
  as a Fail where the gold has one.
- **Containment, not reading.** A value found in a quote that names one drug is taken as that
  drug's. This is ADR-009 Q4's limit again: a quote that exists is not a value read correctly.
- **Left as flags.** A change tag with basis `inferred_from_dh` and a supporting discharge
  citation (it already carries the confirm note); a change tag with no drug-history citation;
  a previous value that is not in the drug-history quote; `conflict_one_side`,
  `previous_on_unchanged_tag`, `duplicate_drug`.

**Evidence.** No live call is needed: the rule is deterministic code after the model call. The
evidence is the offline tests, a check on entries built from the 18 gold records, and a replay
on the m0.2 batch's 90 saved records, which the author runs. The author adopted the replay's
pass bars (B0 to B7) on 3 Dec 2026, before any replay output existed. They are in the pull
request's description.

**Change control.** This is a change to the pipeline and to clinical behaviour: the medication
list in PART A and PART B and the medicines box in PART C.

- `pipeline_version` changes, from
  `527d9aa81bc0637ff5775ddb62971ed95e47508d2763783d93c667cea26e63e1` to
  `57bc3357ddf8d0860b5603d8e4cd836eae8aca95fbc6c9779ef3dabb650fee81`. (The first build, at
  `b285985`, was `a8dae86cdf5b…`; the conflict fix changed it again.) A WS7 baseline frozen
  after this change is keyed by the new value.
- It bears on HAZ-06, HAZ-09, HAZ-18, HAZ-13, HAZ-04 and HAZ-17 in `docs/WS4-HAZARD-LOG.md`. HAZ-09
  is the silent resolution of a contradiction in the notes: the conflict rule above is there so
  that this fail-safe never resolves one. That log and the safety case are not edited here. A hazard-log re-assessment entry is needed before the
  rule goes live at W11.
