# `generate` Lambda — the worker

> **Which worker is this?** This README describes the **feature branch
> `feat/agentic-pipeline`** (WS1a step build, piece 5, 5 Nov 2026).
> **The deployed service is still v1**: `main` carries the v1 worker (one combined
> Bedrock call plus the Patient v2 second pass) and is the released configuration until
> the **W11 cut-over** merges this branch. There is **no switch** between the two
> (ADR-009 (d)): a feature-branch push deploys nothing, and nothing in `src/` reaches
> `main` before W11. For the v1 worker's behaviour, read this file on `main`.

## On this branch: the ADR-009 pipeline worker

- `app.py` — the handler. Dispatcher events only (the async 202 + poll path); an HTTP API
  event gets 410 Gone; anything else (including the old v1 direct-invoke shape) is refused
  with `unsupported_event`. For each job it:
  1. **claims** the job (sets `pipeline_version` only if the row is `pending` and unclaimed).
     A duplicate delivery exits without calling Bedrock or touching the row; an uncertain
     claim stops before any model call and is never cleared or taken over. A committed
     claim followed by a crash can leave the job pending (recorded limitation).
  2. **rejects a mismatched or missing `input_sha256`** (`input_hash_mismatch`).
  3. runs `pipeline/orchestrate.py` under a deadline — the earliest of 270 s from the
     dispatcher's `started_at`, 270 s from worker start, and Lambda's remaining time
     minus 30 s (`Timeout` is 300 s on this branch).
  4. on any failure: marks the row `failed` **immediately** with a stable `error_code`
     and one fixed message — *"No draft was released. Generation could not be completed.
     Try again or complete the summary manually."* — and releases nothing.
  5. on success (8b passed, every trace item written): one **conditional** PutItem to
     `ResultsTable` (three documents + structured units and templates for W10, 24 h TTL;
     never overwritten), then the audit flip to `complete` with 8b's hashes.
- `pipeline/` — the steps (`run_step`), `orchestrate.py` (the only place the step order
  is written: 1 → 2 → 3 → 3b → 4 → 5b, then 5a ∥ 6, pre-flight, 7 beside 8a, then 8b), and
  the step prompts under `pipeline/prompts/`. Step 7v (ADR-010) is **not** run.
- **Two rules about the medicines list are each one function in `pipeline/reconcile.py`**
  (ADR-013, "PR 3: the medicines wording"), and every reader calls it. `failsafe_marked`: an
  entry the 5a fail-safe marked reads "(flagged by an automatic check — check the notes)" in
  PART A and B and "[to be confirmed — flagged by an automatic check]" in PART C, in place of
  the "source not verified" wording. `active_where_none_documented`: where the discharge status
  says there is nothing to list and an entry is active, a note that the two disagree is printed
  directly under the status line in A, B and C, and 5a's `reconciliation_check` is
  `drugs_where_none_documented`. The generation is still released; the review gate holds it.
- **PART C is a draft for clinician review** (banner + reviewer warnings); checklist
  item 3 is NOT MET, and pipeline PART C ships at W11 only if it is ticked.
- **Traces.** The worker creates its writer from `TRACE_TABLE_NAME`. Without that setting
  it fails closed with `config_error`. A generation without a trace is never released.
- **Bedrock clients:** one per read timeout (90 s for steps 2 and 6, 60 s for 5a and 7),
  `total_max_attempts=1` — retries are the step's, for throttling only. (Not
  `max_attempts=1`: botocore counts that as one *retry*.)
- **What goes where.** Logs and the audit row never carry note text or model output text
  (ids, fixed codes, counts and hashes only). The **restricted trace** deliberately keeps
  intermediate step outputs and short citations (quotes ≤ 200 characters) for diagnosis,
  but never the raw notes or the line index (`orchestrate.scrub`); it is never served to
  the SPA (ADR-009 (b)).

## On this branch: the review function (W10, ADR-013)

The 15 Dec fixes change `pipeline_version`. PART C expands each placeholder only in its
own box, as the entire value. Extra tokens fail validation, including during review of an
older draft. Review refuses Unicode direction controls in final text. A clinician can
correct an affected editable value. A fixed block that cannot be corrected closes review.
Saving different medicines resets GP approval and requires another check of any nonempty
advice, even when the letter and advice read exactly as before (ADR-013 §6).

The follow-up also moves `pipeline_version`. Citation checks apply before rendering and
storage, including the 200-character limit before and after Unicode normalisation.
Clinician overrides of the discharge status have their own wording. The status endpoint
returns metadata to the SPA. The canary opts in to labelled originals (ADR-013 §16).
Both GET and POST recheck the review deadline before returning a view. A late 410 may
follow a committed transaction, so the client must never assume it can repeat a decision.

The audit line comparison switches algorithms on dense edits and skips section-like
lines inside protected blocks. Run `tests/test_review_accounting.py --durations=5`
with the project's pytest command to exercise the repeated-line and long-append cases.
These examples check the edit summary separately from release and text hashing.

A second Lambda is packaged from this folder: `review_app.lambda_handler`, behind
`GET` and `POST /generations/{id}/review`. It has its own role: no Bedrock grant, no
`TraceTable` grant, no `PutItem`. It never receives the notes.

- `review_app.py` — the handler. `GET` returns the review view: the three documents, each with the
  lines its required blocks stand on, the two step units (5a's entries, 5b's advice), where those
  two blocks sit in PART A, and each unit's decision. `POST` records **one** decision (`accept`,
  `edit` or `reject`) on **one** of the five gated units, in one transaction:
  1. a `REV#<generation_id>#<unit>#<seq>` item in the audit table, created once and never
     changed (hashes, fixed words and counts only);
  2. the review state on the generation's `RES#` item (`review_json`, `review_rev`), only if the
     item exists and is at the revision that was read (`ttl` is checked when the row is read;
     no write names it, and it is not on the role's whitelist);
  3. for the last document decision, `draft = false` and `reviewed_at` on the `GEN#` row.
- `review_render.py` — the rules and the re-render. An edit to 5a or 5b is rendered into PART
  A, B and C by the pipeline's own code, called from outside the package: the two side
  functions `assemble.clinical_with_spans` and `render.part_c_with_spans`, which return the
  documents `assemble_clinical` and `assemble_part_c` return (one layout each) and, beside
  them, where each protected block stands. On every request the unedited
  units must reproduce the released documents byte for byte, or the request fails closed
  (`rerender_mismatch`). Its marks and its status rule call the pipeline's two functions above,
  and the view's `reconciliation_check` is computed from the current 5a content, never read
  from the stored unit.
- `review_record.py` — the `REV#` item and `check_clean`, the last check before a write: a
  string outside the fixed vocabulary is refused.
- **The version comes first.** The review screen and this function agree on one whole number, `CONTRACT`. Every
  view carries it as `contract`. A request whose query is not exactly `?contract=<that number>` is 400
  `contract_mismatch`, after the sign-in and before the id, the method, the body and every read. A decision's body
  holds the number too, as a whole number, or it is 400 `bad_request`. (A body over 200,000 bytes, the number
  included, is 413 before that.) The body's number is for a function from before the check, put back while a review is
  open: that one looks at no query, but it takes no body with a key it does not know, so it records nothing that this
  version's screen sends. When to raise the number: CLAUDE.md (d); why, and in what order to deploy: ADR-013, "The
  version check".
- **Rules a caller meets:** both step units before any document (`unit_order`); 5a cannot be
  accepted while an entry is marked (`marks_unresolved`) or with a status that contradicts its
  list (`status_contradicts_entries`: nothing-to-list beside an active entry, or `listed` over
  no entry); PART C's final text has no draft banner, no
  square bracket in any width and none of the flag wording (`clinician_note_in_part_c`; a
  single brace stays allowed in a document); a document's final text keeps, verbatim, every
  block code rendered from 5a, 5b or the notes' facts, and the lines completed in the record
  (`required_block_missing`; ADR-013, decision 15), and the medicines box and the safety-net
  block must also end where the rendered one ends (a blank line or the end of the text after
  them); a request behind the stored revision or hash is
  refused (`stale`); after the flip every decision is refused (`finalised`); a missing, expired
  or `ttl`-less `RES#` item is 410.
- **A value the draft wrote is confirmed as written only if it could have been typed** (ADR-013,
  "PR B: a value the draft wrote"). One function, `review_render.typed_faults`, is the check on
  a typed 5a field or typed advice and on a value the model wrote: at most 120 characters in a
  field (4,000 in the advice), no control character (the advice may hold line breaks), no
  square bracket or brace, none of the flag wording, and a string UTF-8 can encode. The flag
  wording is one list, `FLAG_WORDING`, built from the pipeline's own constants, and matched on
  letters and digits only (`match_form`): it keeps the characters for which `str.isalnum()` is
  true after NFKC and casefold, in order, and ignores every other (a space, a punctuation mark,
  a dash, a control or format character); a text holds a note when the note's form is a
  substring of the text's. A symbol that the two steps turn into letters or digits is kept as
  those. What it does not see is recorded in ADR-013. Brackets and braces count in any width
  (the NFKC form). A test fails when `render.py` or `assemble.py` gains a module-level string, a
  new member of a table or a changed value that is neither a constant the list was built from nor
  written down in `FLAG_WORDING_EXCLUDED` by its place and its exact value. A 5a entry that fails
  carries the review's mark `not_typable`: it is never confirmed, only changed or removed, and the
  view names its fields
  (`not_typable_fields`) and gives each as the draft wrote it. The draft's advice that fails
  cannot be accepted (`advice_not_typable`; the view's `can_confirm`). A stored acceptance
  these rules refuse closes the review, and so does a finalised review whose 5a still holds an
  unresolved mark.
- **A document edit may keep a tab**, and any other control character only where the draft of
  that document already holds that character (`edit_invalid` otherwise).
- **The medicines box and the safety-net block stand once in every document**, counted outside
  the other of the two. A draft whose model prose copies one is closed at load
  (`rerender_mismatch`).
- **A view must show the advice it records.** In PART A, B and C the safety-net block is exactly
  the advice in `advice_text` (the draft's quotes, or the clinician's lines), and the pinned line
  alone exactly when there is none. A draft that fails this cannot be reviewed
  (`advice_not_readable`).
- **A stored decision is held to the rules in force.** On every load the stored 5a edit, the
  stored advice and each decision that is still current (with its final text) are checked. One
  that fails closes the review (`not_reviewable`), before and after the flip. A stored final
  text is judged by the path that made it: the rendered text for a document accepted as
  rendered, the canonical form of an edit for an edited one. So the load accepts everything
  the function stores. A final text is stored only under a document that has a decision in
  the shape this function stores one: `seq`, `action`, `bound`, `steps`
  (ADR-013, "After Codex round 1 on PR #24" and the two re-checks after it).
- **What is read back is what the function can store.** The sequence counters are whole numbers
  from 1 to 99 under a unit's key; a decision that is kept, or that a final text is stored
  under, has exactly the fields the function stores, and its number is its unit's counter. A
  stored decision numbered 100 closes the review. The stored state has exactly its seven keys.
  `finalised_at` is null or the time the flip writes, and then the flip's conditions hold of
  what is stored. A stored 5a edit or stored advice is never the draft itself: the function
  stores null for an edit that changes nothing (ADR-013, "After Codex re-check 3 on PR #24").
- **The stored state as a whole is one the function's own writes can produce.** The counters
  add up to the revision; a document's counter means both step units' counters; a stored edit
  means its unit's counter; a step unit whose stored decision is a rejection has a counter of at
  least 2 where its edit is stored or a document has been decided; `finalised_at` is not null
  exactly when all five units hold a decision as stored and the flip's conditions hold of them; a
  final text never stands under a rejection, and a document's decision that is not a rejection
  always has one, even out of date. What needs the audit row is not checked (ADR-013, "After Codex
  re-check 4 on PR #24", which has the table).
- **A required block stands where the layout code put it** (ADR-013, "After Codex re-check 2 on
  PR #24: the anchored-block design"). At render no block is searched for: 8a and PART C's
  assembly report each protected block's lines, and the review checks the lines there and
  fails closed (`block_not_found`) if they are not the block. PART C's pinned line is the last
  line of its advice section. A final text must hold the blocks to the letter **in the order
  they were rendered**, each after the one before it ends; a block moved out of that order is
  refused. The "Held back" pointers must stand in the order they were derived in.
- **A refusal says which block** (ADR-013, "PR B2: the view's sentences and line ranges"). The detail of
  `required_block_missing` gives a block by its fixed word and its place in the view's
  `required_blocks`: never text. Named, as missing or changed: the first block with no place of its
  own, or, where each has one, the first that cannot follow the blocks before it. PART C's pinned line
  is named in place of the advice section only when the section's other lines stand at a place that
  shares no line with another protected block.
- **It says why only in a review where neither step unit was ever changed** (ruling D;
  `State.steps_unchanged`: 5a and 5b each with a counter of exactly 1 and no stored edit). There every text
  the screen has shown carries the draft's own boxes. In any other review an earlier text may hold what
  the clinician has since taken out, and doing what these two sentences say (S9, S10) would end in a text
  that is accepted with it. The condition has no part in what is refused, and is off unless it is passed.
  What an earlier text holds outside its blocks is free text in every review, and putting back only the
  block a refusal names can let it through: a known issue, recorded in the ADR beside ruling D's.
  - `reason: "out_of_order"`: every block stands, and not in the rendered order. Named: the first block
    outside the longest run still in that order, with its neighbours in the run (`before`, `after`).
  - `reason: "no_blank_line_after"`: the medicines box or the safety-net block stands to the letter and no
    blank line follows it. Not where the line straight under the medicines box is of a kind the box itself
    prints (ruling E): there the sentence that points to the medicines list is kept. Ruling E has a part
    only where this reason would be given, and none in `out_of_order`.
- **A string UTF-8 cannot encode** (a lone surrogate) is refused as the bad field it is
  (`edit_invalid` with the field), never by an exception. A stored value that holds one
  closes the review (`not_reviewable`): every hash of stored content on the load is taken
  where a failure does that.
- **A cancelled write** is answered from one table, one reason per operation; a reason without
  an explicit known code is `review_write_failed` (ADR-013, "The review follow-ups, PR A").
- **A hand-edited document is dropped by any change to 5a's or 5b's content**, even when its
  rendered text did not change: its final text was typed against the earlier content.
- **Nothing the caller typed is repeated before it is known to be theirs:** the 404 is one
  fixed body without the id, and a refusal is logged with API Gateway's request id. The id is
  checked with `fullmatch`, so one with a final newline takes that 404 before any read.
- **A log line never carries an AWS error's text:** a failed read (`review_lookup_failed`) or
  write (`review_write_failed`) is logged as the event, API Gateway's request id, the job id once
  the generation is known to be the caller's, and the error's code. The status endpoint and the
  dispatcher keep the same rule.
- **The status endpoint** serves the generated documents only when asked with exactly
  `?include=unreviewed_generated_draft`, after a review as before it. It labels them
  `outputs_label: unreviewed_generated_draft` and gives `review_path`. That path carries no version number, and
  nothing follows it: the screen builds its own, and the canary only compares it. A read that fails there is
  500 `lookup_failed`, never `expired`. `expired` is a `RES#` item that is missing, has no `ttl`,
  has a `ttl` that is not a non-negative integer of type N, or whose `ttl` has passed. The `ttl` is
  checked when the item is read and again once the response is built.
- **Codex round 1 on PR #34** (ADR-013): a contradiction's kind is the one the worker decided before the
  scrub (`contradiction_kinds` in the units; units without it are a `rerender_mismatch`); a render after
  a 5a change keeps the original medication warnings of A, B and C, counted in C's banner; a view's
  citation carries `quote_state` and its entry `cites_omitted` (a quote only where its citation verified;
  one the notes cannot place is left out); `duplicate_drug` is worked out for the list as it now stands.
  The worker's 5a step needs step 1's flags: a citation to a flagged line is never verified.
- **Codex re-check 1 on PR #34** (ADR-013): the orchestrator decides each contradiction's kind once,
  right after step 3, on step 2's output as it wrote it (step 3 clears a quote over 200 characters, raw
  or after NFC, before anything else could see it), with step 3's result used only to say whether a row
  may quote. The same map goes to 8a as its optional input key `contradiction_kinds`, to 8b's rebuild of
  8a and its block check, and to the units; every call under `src/` passes it
  (tests/test_contradiction_map_calls.py). **The eval replay tools' limit:** `evals/score_assemble.py`
  and `evals/replay_orchestrate.py` build 8a's input from saved batch records, which keep step 2's call
  block and step 3's validated facts and nothing of step 2's output (`evals/run_pipeline_eval.py`
  stores `{"call": ...}` for step 2). They pass no map, so 8a classifies the facts they give it: step
  3's output, with any over-long quote already cleared.
- **Codex re-check 2 on PR #34** (ADR-013): a `contradiction_kinds` key that is there and is not a map
  is `bad_input` in 8a and in 8b's rebuild (`_check_8a_input`). Until then None meant "classify the facts
  given", which a caller may now ask only by leaving the key out, as the replay tools do.
  `pipeline_version`: `83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`.
- **Codex re-check 3 on PR #34** (ADR-013): the pin test (tests/test_contradiction_map_calls.py) reports
  whatever it cannot read. Every reference under `src/` to the two functions, every literal name of the
  two steps and every input they are given is read and carries the map, is one of the orchestrator's
  counted labels, or is reported. Not read: a step name built at run time, and a map value that comes from
  outside the function. The input check refuses a value that is not a map; it does not refuse a missing key.
  No code under `src/` changed.
- **Codex re-check 4 on PR #34** (ADR-013): each entry of the review view carries `draft_drug`, the name the draft
  wrote for it (found by `entry_id`, null for an entry the clinician added), because the evidence beside it is the
  draft's and the clinician may have saved another name. The pin test again requires the orchestrator's one call to
  the classifier to be to `assemble.py`'s own function.
  `review_app.py` changed; no file under `src/generate/pipeline/` did.
- **What does not run here:** the notes-anchored safety-net gate. An edited 5b is the
  clinician's own advice; the pinned seek-help line is kept by code (ADR-013, decision 8).
- **What goes where.** The audit table and the logs never carry text. The clinician's edits
  and final texts live only on the `RES#` item, under the worker's 24-hour `ttl`, which this
  function never sets.

## Still here, not used by this worker

- `system_prompt.md`, `patient_system_prompt.md` — the **v1** prompts. The branch worker
  does not load them; `evals/run_cold_eval.py` (the v1 baseline harness) still does. They
  are removed with `PatientV2SecondPass` at the W11 cut-over commit (ADR-009 F11).

## Known deferral (main, v1)

The deployed v1 worker builds its Bedrock client with `retries={"mode": "standard",
"max_attempts": 1}`, which botocore reads as **one retry**: a throttle or a read timeout
can be retried once, invisibly (150 s + 150 s > the 240 s timeout → a stuck `pending`
row, and extra requests). The comment claiming this control prevents silent retries is
wrong. **Deferred to the W11 cut-over, 14 Dec 2026 (CSO R4 (a), 5 Nov 2026); owner: the
author**, within the synthetic demonstration scope. A hotfix on `main` before then needs
its own exception, validation and release record. The branch correction does not
mitigate `main` meanwhile.

`requirements.txt` — empty by design; boto3/botocore ship with the runtime.
