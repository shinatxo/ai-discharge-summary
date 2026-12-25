# ADR-013 — The clinician review gate

## Status

**Accepted** — 4 Dec 2026. Decided by Shina (author/CSO) on 4 Dec 2026, in three steps: the
task for W10 (the checklist and the questions a to m); the approval of the plan with rulings on
eight findings, nine corrections (A to I) and the wording; and rulings on seven choices made
while the first part was built. Ruling 1 of those seven replaced half of correction B
(decision 10). Later the same day the author ruled on the nine findings of Codex's first review
of pull request #21, and then on the items that fix left open; those rulings are in decisions 2,
6, 7, 10, 15 and 16. On 5 Dec 2026 the author ruled on the plan for the SPA and, as CSO, on every
sentence it shows a clinician; those rulings are in "The SPA, as built".

Built in three pull requests into `feat/agentic-pipeline`:

1. `task/w10-review-api` — the review function, its role and routes, the dispatcher's
   Idempotency-Key check, and this ADR. **This is the part that is built.**
2. `task/w10-review-ui` — the SPA. **Built** (5 Dec 2026). Where this ADR says "PR 2", the
   decision was made here and the code is described in "The SPA, as built".
3. `task/w10-meds-wording` — two wording changes in the pipeline. **Built** (10 Dec 2026): see
   "PR 3: the medicines wording".
4. `task/w10-review-followups` — the follow-ups the first three owed to the review function,
   server side only. **Built** (11 Dec 2026): see "The review follow-ups, PR A". Two follow-ups
   that change the view and the SPA go in the pull request after it.
5. `task/w10-review-notes` — a value the draft wrote, at the review boundary: the review
   function and the SPA. **Built** (13 Dec 2026): see "PR B: a value the draft wrote". What it
   leaves goes in PR B2, built from its merge.
6. `task/w10-review-view` — the sentences a refused document is told, and the lines each required
   block stands on: the review function and the SPA. **Built** (14 Dec 2026): see "PR B2: the
   view's sentences and line ranges".
7. `task/review-version-check` — the screen and the review function check that they are the same
   version: the review function and the SPA. **Built** (24 Dec 2026): see "The version check".

Nothing on `feat/agentic-pipeline` is live before the W11 cut-over. The review gate is clinical
behaviour (CLAUDE.md (h2)): it needs a hazard-log re-assessment entry, and a safety case addendum
if the CSO finds it changes clinical risk, before it goes live.

It builds the seam that ADR-009 (c) designed (`docs/ADR-phase1.md`) and changes one thing in it:
the key of the review record (decision 3). ADR-009 (c) carries a dated note; its text is not
rewritten.

## Context

- **HAZ-04** (automation bias, residual 4, Unacceptable). Its blocking item is a review gate
  that writes `reviewed_at`, flips `draft` to reviewed, records what was changed and gates
  download. Twelve hazards depend on it (hazard log §4.4). DPIA R-08 is the same item.
- **HAZ-15** (wrong-patient association, Uncontrolled): an identifier on every output, a stale
  poll flagged, and the Idempotency-Key scoped to the notes.
- **PART C** (the CSO's ruling S4 (a), 9 Nov 2026): PART C becomes a final patient document only
  through an implemented, tested review-and-correction workflow.
- **Safety case §7.4**: the gate brings four hazards of its own, and the design responses must be
  settled before it is built. They are in "The four §7.4 hazards" below.
- **ADR-009 (c)** fixed the data: five gated units, a `REV#` audit item per review, the
  structured units and templates kept in `ResultsTable` for 24 hours, hand edits propagated by
  code.

## Decision

### 1. Five gated units

`reconcile_medications` (5a) and `select_safety_net` (5b) are the two step units. `part_a`,
`part_b` and `part_c` are the three documents. The step units are reviewed inside PART A: the
review view gives the line range of each block in PART A, so the clinician sees three documents,
not five screens.

### 2. One function, two routes

`GET /generations/{id}/review` returns the review view. `POST /generations/{id}/review` records
one decision on one unit. Both sit under `/generations/*`, which CloudFront already forwards
with POST, so the `discharge-web` stack does not change. Both use the Cognito JWT authoriser.
Every response sends `cache-control: no-store`.

The function is `src/generate/review_app.py`. It is packaged from `src/generate/` because it
calls the pipeline's rendering code, and each Lambda is zipped from its own folder. It is its
own function with its own role. It has no Bedrock grant and no `TraceTable` grant, and it never
receives the notes.

A request names the unit, an action (`accept`, `edit` or `reject`), the review revision the
client read, the hash of the content it read and, since 25 Dec 2026, the version number ("The
version check" below). A request that is behind the revision or the hash is refused (`stale`) and
writes nothing. That is the two-tab case.

**Nothing the caller sent is repeated before it is known to be theirs** (Codex round 1,
finding 2). The id in the path is text the caller typed until a row has been read under the
caller's own key. So a malformed id, an unknown id and another user's id all get one fixed 404
body that does not contain the id, here and at the status endpoint, and a log line for a refused
request carries API Gateway's request id, not the path value. Once the `GEN#` row is found, a
log line may name the job id.

**The version comes first** (decisions 68 and 75; built 24 Dec 2026). The order is: the sign-in
(401), the version number in the query (400 `contract_mismatch`), the id (404), the method (405), the
body and the number in it (400 or 413), and then the reads. So with a wrong number in the query a
malformed id, an unknown one, another user's and the caller's own all get the same bytes. See "The
version check" below.

**Which refusal, when more than one applies** (finding 7). A request behind the stored revision
is `stale`, first: that is what an identical retry is. `finalised` is for a request at the
current, final revision. On a cancelled write the reasons are read one per operation: the
`RES#` item too large is 413 `review_state_too_large`; the `RES#` condition or a transaction
conflict is `stale`, even if the `REV#` item also exists; the `REV#` item existing and nothing
else is `review_record_exists`; the flip refused and nothing else is `finalised`. A
cancellation this code does not recognise is `review_write_failed`, never `stale`: `stale`
tells the client that refreshing will help. An exception nothing foresaw is a fixed 500
(`review_error`), and its message is never returned or logged. (Amended 11 Dec 2026: every
combination of reasons now has one answer, from one table, and a reason with no explicit code is
`review_write_failed`. The table is in "The review follow-ups, PR A".)

The plan said an identical retry would answer 200. It does not: a retry is behind the revision
and answers `stale`, and the refreshed view shows the decision that was recorded. One path is
simpler than two (accepted, ruling 3). PR 2's client treats `stale` as "refresh and show what
was recorded" and never sends the request again by itself.

### 3. The review record: `REV#<generation_id>#<unit>#<seq>`

**This changes ADR-009 (c)'s key**, which was `REV#<generation_id>#<unit>`. A write-once item
under that key could never be reviewed again, and a changed document must be (decision 6). So
each decision is its own item, and each item is written once.

- `seq` is two digits, `01` to `99`. The width is fixed so that the sort key orders a unit's
  decisions as they were made: `09` sorts before `10`. A hundredth decision for one unit is
  refused (`review_limit`).
- The item is created with `UpdateItem` and `attribute_not_exists(PK)`. An existing item is
  never changed: the request is refused (`review_record_exists`).
- Attributes: `rev_generation_id`, `rev_unit`, `rev_seq`, `rev_action`, `rev_generated_sha256`,
  `rev_final_sha256`, `rev_changed`, `rev_reviewer_sub`, `rev_at`, `rev_schema_version`. No
  `ttl`, so the item reaches the WORM ledger through the table's stream and is never expired.
- **Every name starts with `rev_`** (correction A). A `dynamodb:Attributes` whitelist applies by
  name to any item in the table. With names that no `GEN#` or `IDEM#` item uses, the only
  attributes of a `GEN#` row the review role can touch are `draft` and `reviewed_at`. A test
  holds the intersection to exactly `{PK, SK, draft, reviewed_at}`.
- **`rev_changed` is computed by the server** (finding 2). It holds counts, indices and fixed
  names: for 5a the entries edited (with field names), added, removed and confirmed; for 5b
  whether the advice changed and line counts; for a document the lines added and removed and the
  headings they fall under. Nothing in the request is copied into it. A last check before the
  write (`review_record.check_clean`) refuses any item that holds a string outside a fixed
  vocabulary (`review_record_invalid`).

### 4. Which action is recorded

The server decides, from hashes:

- `accepted_unchanged`: the final content equals the generated content.
- `edited`: it does not.
- `rejected`: no final content; `rev_final_sha256` is null.

`rev_generated_sha256` is the hash of what was put in front of the clinician. For a step unit
that is the unit as the pipeline produced it. For a document it is the document as rendered at
that moment, which after a step edit is the re-rendered text.

**PART C** is released without its draft banner, so its two hashes always differ. Its action is
therefore decided on the text below the banner (finding 5). `rev_changed` records
`banner_removed`.

### 5. Order, and the flip

- A document can be decided only when both step units have a current decision that is not a
  rejection (`unit_order` otherwise). All three documents contain the medicines and the advice.
- A unit can be decided again, at the next `seq`, until the generation is finalised.
- **The flip.** The transaction that records the last document decision, with all three
  documents decided and at least one not rejected, also sets `draft = false` and `reviewed_at`
  on the `GEN#` row. It is conditioned on `draft = true`, so it happens once.
- If all three documents are rejected the row stays `draft`.
- A rejected document is never released.
- **After the flip everything is locked** (`finalised`). A correction after the flip needs a new
  generation (correction G). PR 2 shows one sentence saying so before the last confirmation; its
  wording is the CSO's to approve.
- **Nothing is released before the flip**, not even a document already decided. The view's
  `can_release` is the gate's answer for each document. A per-document release would let a copy
  leave before a later 5a edit changed that document.

### 6. A changed document resets (HAZ-04 control 5)

A decision is bound to a hash. It is current only while that hash is still the hash of the
content. An edit to 5a or 5b re-renders PART A, B and C by code. Every document whose text
changed loses its decision and its final text, and must be decided again. The rules below
also cover changes that leave the rendered words identical.

**Medicines and advice (Shina's decision, 15 Dec 2026).** A saved change to the content of
5a resets approval of PART B even if only a count appears in the list. An instruction elsewhere
in that letter can still mention the old dose. Compare the saved 5a hash in the document's
`steps` with the current one. A rejection of an unchanged document still stands.

Keep nonempty advice visible, but ask for a fresh 5b check. Its private approval binding is
the SHA-256 of the canonical object with keys `advice` and `medicines` and the two content
hashes as values. The public and audit content hashes are unchanged. Empty advice with just
the fixed fallback needs no extra check. An old content-only approval of nonempty advice
expires on read. If the review was already finalised, refuse access to it (409) since the
fresh check cannot be proved and finalised reviews cannot be reopened.

**A document the clinician edited is bound to more** (Codex round 1, finding 1). Its final text
is not the rendered text, so the rendered text's hash cannot show that it went out of date. The
case that showed it: a continued medicine's dose typed into PART B, then the dose corrected in
5a. PART B's rendered text only counts continued medicines, so it did not change, and the
hand-edited letter with the old dose stayed releasable. An edited document's decision is
therefore also bound to the content of both step units as they stood when it was made. Any
change to the content of 5a or 5b drops it. A step decision that changes no content (accepted
again, rejected, or an edit equal to what is there) drops nothing. One function decides whether
a recorded decision still stands, and it runs on every read as well as after every step
decision.

### 7. Hand edits, and where the re-render runs

**Edit accounting, 15 Dec 2026.** The audit summary needs counts and fixed section
names. At most 250,000 line pairs use the original comparison for continuity. Larger
comparisons strip identical ends and calculate a longest common subsequence by
Hirschberg's algorithm with bit vectors. This avoids a quadratic table and repeated
searches through thousands of identical lines. Where several alignments are possible
the counts or sections can differ from the old heuristic. The final text and its hash
are independent of this summary. Only a block's first line can introduce a section.
The renderer supplies the protected ranges in the document body, below C's banner.
This addresses the deferred timeout and decision 3 recorded below. Repeat the timing
check in the deployed runtime before cut-over.

- **5a.** The clinician sends the final list: each generated entry kept (confirmed or with new
  values), left out (removed), plus any added entry, and the discharge status. An entry the
  clinician confirmed, edited or added is rendered without a mark. The stored state keeps what
  the model wrote and what the clinician did.
- **The clinician can change the discharge status** (ruling 7): listed, a separate list
  referred to, none required, or not documented. Without that, a status line such as PART C's
  "not recorded in these notes" could only be removed by a free-text edit of each document.
  `rev_changed` records the change under the fixed name `status_changed`, true or false. It
  does not record the old or the new status: on an item keyed by the reviewer, that would say
  what the notes did or did not document, which is why ADR-009 keeps the safety-net route off
  the audit row.
- **A status that contradicts the list is refused** (`status_contradicts_entries`; Codex round
  1, finding 5). The class is a final 5a content whose status and entries cannot both be true,
  reached by an edit or by accepting what was generated. `none_required` and `not_documented`
  say there is nothing to list, so neither can stand beside an active entry (any tag but
  stopped or withheld, 5a's own rule). PART C would otherwise say no medicines are needed and
  print one underneath. `listed` says there is a list, so it is refused over no entry at all:
  an empty list under "listed" is ambiguous, and the clinician chooses `none_required` or
  `not_documented`. `referenced_not_listed` contradicts nothing, with entries or without: a
  pointer to a separate list can stand beside a partial one.
- **Types are checked before any lookup** (finding 8): an array or an object in any field of an
  edit is `edit_invalid`, never an exception.
- **5b.** The clinician edits the advice. **The pinned seek-help line is not editable and is
  always rendered**, in A and B under its label and in C.
- **Documents.** Free text, one document at a time.
- **The re-render** runs in the review function, in `src/generate/review_render.py`. That file
  is outside the `pipeline` package, so `pipeline_version` does not move. It calls
  `assemble.assemble_clinical` (8a) and `render.assemble_part_c` unchanged. (Since 12 Dec 2026
  it calls the two side functions that return the same documents and, beside them, where each
  protected block stands: "After Codex re-check 2 on PR #24", below.)
- **About ten lines of 8b are repeated there**: the PART C marking and banner. 8b cannot be
  called, because it needs the notes for the safety-net gate.
- **Byte for byte, or fail closed** (correction F). On every request the function re-renders the
  unedited units and requires the released documents back, by text and by hash. If they differ,
  the request is refused with `rerender_mismatch`. One known cause: `ResultsTable`'s units are
  scrubbed (`orchestrate.scrub` clears a quote over 200 characters and replaces a malformed line
  ID), and 8a prints citation quotes and line IDs in the contradictions block. Step 3 already
  clears an over-long quote, so this should not arise on a real run; tests show the gate closes
  when it does.
- **The whole generation is closed, not only the edit path** (ruling 5): the view is refused
  too, so no unit can be decided.
- **What the clinician sees and does then:** no review screen for that generation, no copy and
  no download. The drafts cannot be released. The clinician starts a new generation or writes
  the summary by hand. PR 2 shows a fixed message saying so; its wording is the CSO's to
  approve.
- **Edited text lives in `ResultsTable`**, on the generation's own `RES#` item, in two
  attributes (`review_json`, `review_rev`), under the worker's existing 24-hour `ttl`.

### 8. The safety-net gate does not run on an edited 5b (HAZ-01, HAZ-03)

The runtime gate compares the advice with the notes. The review function has no notes, so the
gate cannot run on a clinician's edit. This is accepted (finding 4): an edited 5b is the
clinician's own advice, and ADR-009 (c) says the responsible clinician decides what advice a
patient is given.

What still runs, in code: PART A's advice field must be readable (`advice_not_readable`
otherwise), and PART C must carry the pinned line. The first check refuses advice on two
conditions (accepted, ruling 6; the message is PR 2's), **and neither needs a colon**
(corrected 5 Dec 2026: this ADR first said "capitals and a colon"):

- **A line the reader takes as the next heading**, so it stops there and the rest of the advice
  is cut off: a line that starts with four or more characters in capitals (letters, spaces,
  `&`, `/`, `'`, `-`) followed by a colon **or by nothing else**. "FOLLOW UP: see the GP in 2
  days." is refused, and so are "URGENT" and "DO NOT DRIVE" alone on a line. A line that starts
  "Author:" does the same. "DO NOT DRIVE for 4 weeks." and "Follow up: see the GP." are not
  refused.
- **A line the reader takes as a second advice heading**: one that starts "Safety net",
  "Safety-net" or "Safety netting", or "Patient", "Parent" or "Carer" followed by "advice", in
  any letter case, with or without a colon. "Safety netting advice given to the patient's
  daughter." is refused; "The patient advice leaflet was given." is not.

So the control for HAZ-03 (a fixed line, never
improvised) holds after an edit. The control for HAZ-01 (no advice the notes do not support)
does not apply to an edit: after an edit the advice is the clinician's, not the model's.

### 9. Marks

- **5a cannot be accepted while an entry is marked** ("notes disagree", "inferred", "source not
  verified" or, from PR 3, "flagged by an automatic check" on an entry the fail-safe marked).
  Each marked entry is confirmed, changed or removed (`marks_unresolved` otherwise).
- **PART C cannot be final with a note to the clinician in it.** The rule is the class, not a
  list: PART C's final text may contain no square bracket (`clinician_note_in_part_c`). In the
  pipeline a square bracket is the mark of a note addressed to the reviewing clinician
  (`render.py`). The draft banner is one of them. The translation header has no bracket, so
  PART C can be final while it carries it. For the same reason a square bracket or a brace is
  refused in a 5a field and in the advice (accepted, ruling 4).
- PART A and B are not blocked by a remaining mark. The identifiers line and the sign-off
  placeholder are in every A and B and are completed in the patient record; they cannot be
  edited here (decision 15).

### 10. Expiry (correction B, as amended by ruling 1)

- The `RES#` item is read with its `ttl`. Missing, not an integer or past: refused with 410, on
  GET and POST. Status also withholds the documents in these cases. Check again after
  serialising the review response. A 410 at that boundary can follow a successful write.
  It contains no clinical text and does not establish whether the decision was recorded.
- Every `ResultsTable` update is conditioned on `attribute_exists(PK)` and on the review
  revision that was read. `UpdateItem` creates an item when the key does not exist; without
  `attribute_exists(PK)` a write to a deleted row would leave edited clinical text with no
  `ttl`, kept indefinitely.
- **`ttl` is not on the review role's whitelist, and no write names it** (ruling 1).
  Correction B first asked for `ttl > now` in the condition as well. AWS counts an attribute
  named in a `ConditionExpression` as accessed by the request, so that would have put `ttl` on
  the whitelist, and IAM would then let this role change it. `ResultsTable` has no stream and
  no ledger: nothing would detect a changed `ttl`, and clinician-typed clinical text could
  outlive the 24-hour bound. With `ttl` off the list, IAM stops this role extending retention.
- **The cost, accepted.** A write can land on a row that expired between the read and the
  write. That row keeps its `ttl`, is refused on every later read (here and at the status
  endpoint) and is eligible for later DynamoDB TTL deletion. The local tests cover access
  and the unchanged deadline. They do not exercise the service's background deletion.
- **Size** (Codex round 1, finding 6). The review state has its own limit, and the whole `RES#`
  item is checked against DynamoDB's 400 KB before the write, by the worker's estimate. If
  DynamoDB still cancels the transaction because the item would be too large, the answer is 413
  `review_state_too_large`, not `stale`. Either way nothing is written.

### 11. What IAM enforces, and what it does not (correction C)

IAM enforces: the review role has no `PutItem`, `DeleteItem`, `Query` or `Scan`; it can name
only the attributes on its two whitelists, and `ttl` is on neither; it cannot ask a write to
return an item.

IAM does not enforce, and code does:

- **The owner.** A Lambda role cannot be tied to the caller. Every key is built from the JWT
  `sub` (`PK = USER#<sub>`); another user's generation is not found (404, the status endpoint's
  body).
- **Write-once `REV#`** and **the single flip**: condition expressions in `review_app.py`.
- **Which item.** IAM has no condition on the sort key. The `rev_` names are what limits the
  role on a `GEN#` row.

IAM still lets two other roles write or replace audit items: the dispatcher (`PutItem`,
unconditioned) and, until W11, the worker's legacy `PutItem`, whose whitelist includes `draft`
and `reviewed_at`. So "`draft` is flipped by the review function only" holds for code, not for
IAM. The WORM ledger is the detection control: the stream carries the old and new image of every
change. Those two roles are not changed here.

### 12. Retention of `REV#` items (correction H; ADR-007)

ADR-009 (c) says ADR-007's lifecycle must cover `REV#` items. It applies as it does to `GEN#`
rows, with nothing added and nothing left out:

- A `REV#` item holds no clinical content and no patient data. It holds the reviewer's `sub`,
  twice: in `rev_reviewer_sub` and in the partition key.
- **Attribution phase:** the full item is kept for the period the deploying organisation sets
  (default 8 years), like the `GEN#` row it belongs to. It is never deleted or changed by the
  write path, and has no `ttl`.
- **Integrity phase:** the `sub` is removed or forward-hashed in both places, by the same
  separate, authorised lifecycle operation, and the item is kept for the life of the system.
  What remains is that a unit was accepted, edited or rejected, when, and the two hashes.
- The lifecycle operation is not built, for `GEN#` or for `REV#` (ADR-007, "Built later"). A
  partition key cannot be updated in place, so that operation re-keys the items; that was
  already true of `GEN#`.

Why the same and not shorter: a `REV#` item without its `GEN#` row cannot be read, and the
review record is the evidence HAZ-04's control rests on. Why not longer: it is worker-monitoring
data, more so than the `GEN#` row, because it records what a named clinician did with each
unit. ADR-007's constraint applies with more force: collected for clinical safety, not to be
used for performance management without a compatibility assessment (finding 8; the W11 DPIA
list).

### 13. HAZ-15

- **Idempotency-Key (built here).** A key is bound to the notes it was first used with. A replay
  whose notes hash differs from the receipt's answers 409 `idempotency_key_reused`, returns no
  job id and starts nothing. This replaces ADR-005's "the body is not compared" (a dated note
  there).
- **Which key the SPA sends (PR 2; ruling of 5 Dec 2026).** The SPA keeps a key for one case
  only: no answer came back (a network failure), where a retry with the same key and the same
  notes cannot start a second generation. After any answered refusal the next attempt has a new
  key: `idempotency_key_reused`; a 503 `worker_invoke_failed`, whose receipt would replay the
  failure; and a 5xx nobody can read, after which the receipt may exist with no worker started,
  so the same key would replay a job that never runs. The key also changes when the notes do.
  After Codex round 1 (5 Dec 2026): the key is bound to the notes **and the label** (under a new
  label the same key would open the first generation as another patient's), and it is also kept
  after a 2xx that cannot be used, where the worker may have started.
- **Patient label (PR 2).** Typed by the clinician, kept in browser memory only, shown on the
  screen above every document and in the tab's list of generations. It is never sent, so it
  reaches no model, trace, audit item or log, and it is in no copied, downloaded or printed text
  (ruling W3, 5 Dec 2026).
- **Notes-hash check (PR 2).** The browser hashes the notes when it sends them, keeps the hash
  and not the notes, and refuses to show a generation whose `input_sha256` differs. It hashes exactly what the dispatcher hashes: the
  notes after Python's `str.strip()`, which is not JavaScript's `trim()` (correction E).
- **Stale flag (PR 2).** At 60 minutes the screen shows the generation's age and label. A second
  flag shows when a newer generation exists in the same browser.

### 14. Download gating

**15 Dec 2026 implementation.** Keep each workspace under one Cognito subject. Check that
subject on each request, response and release action, and recheck on return to the tab.
Only the Print button temporarily marks a single approved document for printing. A refused
clipboard write warns that the clipboard may contain earlier content. The SPA holds any
decision that would finalise review while another unit has pending changes. That includes
the last rejection when another document would be released. Editing a step clears the
affected attestations even before the clinician sends the change.

**Pending corrections, 15 Dec recheck.** A clinician can deliberately close an editor to
set text aside. When another action closes it, the app keeps a separate indication that the
correction still needs review. For example, rejecting 5a or 5b closes all document editors.
Reconfirming that step unchanged can leave the original GP approval in force. Neither
Confirm nor Reject on the last document may then release the earlier GP letter until the
clinician checks the correction. Saving a replacement or choosing **Dismiss this correction**
in that unit clears the hold. Dismissal sends nothing and keeps the read-only copy visible.
The same rule applies to advice displaced by a changed base or a refresh of another unit.
The existing recovery caption and the rule for dropping a medicines list on refresh stand.

**Submitted text with an uncertain outcome.** A correction sent from its own document
or advice editor can also end up beside an earlier approval after a refusal, a lost reply
or navigation. A final action elsewhere waits for a fresh decision on that unit if the
earlier approval could be released. The clinician can check and confirm the version shown,
edit it or reject it. The text stays read-only and the app makes no claim about whether
the earlier request succeeded. A failed attempt to replace an automatically displaced
correction keeps the original, stricter hold.

**Navigation during a final decision, 15 Dec recheck.** Immediately after authorisation
and before dispatch, check that the same screen, view and edits are current and the decision
is still allowed. Leaving before dispatch cancels the send. A dispatched decision that can
finalise review holds that generation across navigation. On return, wait for the request
to settle and read the review again. A known refusal settles the write. If the outcome is
uncertain, a read at the original revision can precede a late commit. Keep editing and
decisions disabled until a newer revision is seen. The conditional write at the earlier
revision can then no longer succeed. **Try again** sends one GET. If the revision never
advances, a correction requires a new generation. The hold lives in this tab's workspace
and does not affect other generations.

**Combined with the 15 Dec screen changes (W10 integration, 18 Dec 2026).** The SPA's
35-second HTTP budget ends the wait for a final decision: a decision with no answer by then
has an uncertain outcome and is held as above, because the server can still commit it.
While the outcome is uncertain the tabs are disabled too, so only the document on screen
can be read (CSO decision 36, 18 Dec 2026). A 410 is the one known refusal that does not
show the write failed: it ends the review (§10) and can follow a committed write. The
generation is then expired in this tab, a screen waiting for that answer reads nothing more
for it, and the only sentence shown is the expiry one, which says nothing about the decision.

The gate closes the paths the app provides. PR 2 renders copy and download controls only where
`can_release` is true. Selecting text is not blocked: HAZ-04 counts manual copy-across as
friction, and blocking it would push a clinician to click through. The residual: selection, a
screenshot and the browser's developer tools still work before review.

### 15. What a document edit may not change (Codex round 1, finding 3)

A whole-document edit is free text, so it could delete or contradict what code put there. One
class is protected: **any block that code renders from an attested step unit or from the notes'
structured facts, and any fixed line that is completed in the patient record.** The final text
of a document, after PART C's banner is removed, must still hold each of these verbatim
whenever the rendered document has it (`required_block_missing` otherwise, naming the block):

| Block | In | Why |
|---|---|---|
| the medicines box, with its heading | A, B, C | rendered from the attested 5a; a medicine change goes through 5a, which re-renders all three |
| the safety-net block, with its heading, label and pinned line | A, B | rendered from the attested 5b; an advice change goes through 5b |
| the advice section, and the pinned seek-help line | C | rendered from 5b; the leaflet must never lose the signpost (CSO, 1 Oct 2026) |
| the contradictions block | A, B | the notes still disagree, whatever the clinician concludes; the conclusion goes in the prose |
| the RESUSCITATION STATUS box | A, and B where it is shown | code-rendered from the notes (ADR-009 (e)) |
| the "Held back" line that points to that box, with its heading | A, B | |
| the `LANGUAGE:` line | A | HAZ-12; it goes with PART C's translation header |
| the translation header | C | HAZ-12 |
| the identifiers line | A | completed in the patient record; refusing an edit here also keeps patient identifiers out of text the system stores |
| the "Re:" line and the sign-off | B | completed in the patient record |

- "Verbatim" means every line of the block, whole, in order and together. A word changed, or
  text added to one of its lines, is not verbatim.
- A document that needs one of these changed is rejected and written by hand, unless the change
  belongs to 5a or 5b, where it is made and re-rendered.
- **Not protected:** the "(source not verified — check the notes)" marks and "Not documented"
  in prose and header fields. The review exists to resolve those. A mark on a medicine line is
  inside the medicines box and is cleared through 5a. So, from PR 3, is the note under the
  medicines status line.
- A block that code should have rendered and that cannot be found in the rendered document
  closes the generation (`rerender_mismatch`); it is never left unprotected.
- The same check runs on a document accepted as rendered, where it always passes. A PART C
  edit that is only the banner is refused as empty: every check is on the text that would be
  released.
- **A block a review can change must end where the rendered one ends** (11 Dec 2026; "The
  review follow-ups, PR A", follow-up 8). That is the medicines box and the safety-net block, in
  A, B and C. In a final text the line after such a block is blank (empty, or spaces only), or
  the text ends there. A line typed directly under one, or the blank line under it deleted, is
  `required_block_missing`: the block's end is part of the block.
- **What the refusal says** (14 Dec 2026; "PR B2: the view's sentences and line ranges"). It names
  one block, by its place in the view's list. In a review where neither step unit was ever changed it
  also says why, where it knows more than that the block is missing or changed: it is out of the order
  it was rendered in (S9), or only its blank line is missing (S10). What is refused did not change.
- **A required block is never found inside another one** (11 Dec 2026; "After Codex round 1 on
  PR #24"). The medicines box and the safety-net block carry free text, which can read as
  another block. Each block is located, and counted in a final text, outside the others. Since
  12 Dec 2026 ("After Codex re-check 1 on PR #24") the blocks are placed together, by search: a
  text qualifies when an arrangement of all of them exists.
  **Replaced the same day** ("After Codex re-check 2 on PR #24: the anchored-block design"): at
  render no block is searched for at all, because the code that lays a document out reports
  where it put each one; and a final text must hold the blocks in the order they were rendered.
- **A consequence for PART C.** For two discharge statuses the medicines box in PART C is a note
  to the clinician ("add them before this leaflet is given"): `not_documented` and
  `referenced_not_listed`. That note cannot be deleted from PART C (it is the medicines box)
  and cannot be released in it (it is in square brackets). So PART C cannot become final while
  5a holds either status. The way through is 5a: list the medicines, or say none are required.

### 16. The status endpoint never presents generated text as reviewed (Codex round 1, finding 4)

As amended on 15 Dec 2026, the default `GET /generations/{id}` returns status metadata.
This stops a cached v1 client displaying originals to an operator after cut-over. It cannot
withdraw a document already loaded in an older tab. Close old tabs as part of cut-over.

The canary explicitly requests `?include=unreviewed_generated_draft` and checks the job,
label and review path. An authenticated owner can still request those originals before or
after review. The query expresses intent and grants no permission. `outputs_label` stays
`unreviewed_generated_draft` even after `draft` becomes false. Only review supplies finals
and `can_release`. The SPA never requests this opt-in.

**Provenance (15 Dec).** A clinician's change of discharge status uses neutral wording in
all three documents. It must not attribute an override to the notes. The pipeline checks
both raw and NFC quote lengths, handles untrusted line identifiers before rendering and
withholds affected quotes at storage. Review omits an unlocatable citation and never
returns a whole quote for a partly withheld source. The original notes remain outside review.

### The four §7.4 hazards

| §7.4 hazard | Analysis | Design response |
|---|---|---|
| 1. Click-through attestation | A confirm button becomes a reflex. Five confirmations per generation make that more likely, not less. | The step units are attested where they sit in PART A, so there are three documents and no extra screens. 5a cannot be accepted while an entry is marked: each mark needs its own act. PART C cannot be accepted with a note to the clinician in it. Text selection is left open so that the gate is not the only way to the text. **Residual:** an unmarked generation can still be accepted with five clicks. |
| 2. False assurance from the record | `reviewed_at` proves a click. | The record says what was done, by hash: `accepted_unchanged` and `edited` are decided by the server, never claimed by the client, and `rev_changed` says which entries and which sections. A reader can tell an acknowledgement from an edit. **Residual:** `accepted_unchanged` on a correct draft and on an unread draft look the same. |
| 3. Fatigue across tabs | Fifteen discharges, five units each. | Inline blocks. One list edit confirms every marked entry. The order rule means a late medicine correction re-renders the documents by code, not by retyping it three times. **Residual:** not measured; the January clinician study is where it would be. |
| 4. Downstream trust | A document marked "reviewed" is read less carefully. | No released text carries a review mark. PART C loses its draft banner and gains nothing in its place. The review status is shown to the reviewing clinician on screen only. A test holds the released text free of the word. |

Their hazard-log entries are the CSO's, at W11. The hazard log is not edited here.

### Not decided, or not built

- **Regenerate 5a** is not built before 13 Dec. A rejected 5a is corrected by hand, or the
  generation is abandoned. ADR-009 (c) writes the regeneration path as "8a → 7 → 8b";
  `orchestrate.py` says 5a → 8a → 8b, reusing step 7. **That discrepancy is open.** It is
  corrected when regeneration is built.
- **Trace attempt padding** (`#A10` sorts before `#A2`) matters only once regeneration writes a
  second attempt. Carried.
- **A partial job state** and regeneration outside the gate (ADR-009 question 5 and (f)):
  revisited, kept out. The run stays fail-closed; the gate has no surface that shows a partial
  generation as partial.
- **Items 11 and 12** (the "notes disagree" note where no discharge medicines are documented,
  and the wording of "source not verified") are PR 3. They change the pipeline. **Built**
  (10 Dec 2026): "PR 3: the medicines wording".

### Screen changes for review on 15 December 2026

The [screen guide](../../ui-spa/README.md) records the deadline checks, bounded comparison,
retry times, corrections to the medicines editor and release controls. The service's expiry
ends access even if physical deletion is later. An open tab removes expired content using
its local clock and treats a definitive expiry reply as terminal for the originating job.
The limits on waiting apply to the client. A timed-out decision can still be recorded.
A timed-out final decision therefore leaves the review read-only until a newer revision is
seen (§14).

These are local implementation changes. Shina approved the §6 reset policy. The revised
wording and clinical changes still need CSO review and a hazard-log reassessment before W11.
Revisit the safety case if clinical risk has changed. Earlier dated entries below describe
the decisions as they stood at the time.

## Consequences

- **Change control.** The gate bears on HAZ-04 and the hazards in §4.4, HAZ-15, HAZ-01 and
  HAZ-03 (decision 8), HAZ-06 and HAZ-09 (a clinician clears a mark), HAZ-11 (a new writer to the
  audit table), HAZ-12 (the translation header stays in PART C), HAZ-17 (PART C is corrected by
  hand), HAZ-19 (expiry is enforced on the review routes) and HAZ-24 (decision 7).
- **`pipeline_version` does not change** in PR 1 or PR 2. PR 3 changes it (the values are in
  "PR 3: the medicines wording").
- **Owed at W11, not edited now:** the DPIA (R-08; §3.3 for `REV#` and for edited text held 24
  hours; the worker-monitoring section for what `REV#` records about a clinician), the privacy
  notice, the model card (§8, §9) and the README.
- **To check on a deployed stack at W11, on the author's yes:** the attribute whitelist on an
  `Update` inside a transaction, including that a condition's attributes count; a `REV#` item
  reaching the ledger; POST through CloudFront; a cross-user 404 arriving as JSON, given the
  distribution's 404 rewrite.
- **Carried to PR 2, and built there:** copy and download keyed on `can_release` only, never on
  a final text being present; `stale` handled as in decision 2; every refusal message, worded by
  the CSO; the SPA reads documents from the review view, not from the status endpoint's
  `outputs`, and shows which blocks of a document cannot be edited (`required_blocks`).
- **Carried to the PR #21 follow-ups PR** (it changes `review_app.py`; PR 2 changes no file
  under `src/`): the line range of each required block in the view, so the SPA can show a
  protected block where it sits (today it can only name it); the dispatcher's failure on notes
  that hold a lone surrogate (`_sha256(notes)` raises; the SPA refuses to send such notes).
  **The lone surrogate is closed** in "The review follow-ups, PR A" (11 Dec 2026). **The line
  range is closed** in "PR B2: the view's sentences and line ranges" (14 Dec 2026): the view gives
  it, and the screen names a block from it. No line is shaded.
- **Not built:** a run-time check of a released text against the audit record. The view does
  not carry `rev_final_sha256`; a test pins the downloaded bytes to it through the fixtures.
- **To check on a deployed stack at W11, added by PR 2:** a print preview of a released and of
  an unreleased document through CloudFront (jsdom applies no print media, so the tests read
  the print rule as text).
- **Owed, its own PR:** the SPA toolchain (vite 8, vitest 5.0.3 or later and the matching
  `@vitejs/plugin-react`, with `npm audit` clean). It changes how the live SPA is built.
- **Carried to PR 3:** 5a's `reconciliation_check` is not recomputed after a 5a edit. Nothing
  reads it until PR 3 adds the "notes disagree" note. **Closed in PR 3** (10 Dec 2026): the
  note is computed from the status and the entries and never read from the stored value, and
  the view's `reconciliation_check` is computed from the current content.
- **The January clinician study** is not ruled out: the review screen renders from one JSON
  view. Nothing is built for it.

## The SPA, as built (PR 2, 5 Dec 2026)

`ui-spa/`. No file under `src/` changes, so nothing here moves `pipeline_version` or the review
function. The plan delta and its rulings (a1 to a8, W1 to W14, c1 to c5, T1 to T11) and the
rulings on the sixteen choices made while it was built are the author's, 5 Dec 2026.

**One file of sentences.** Every sentence the gate shows a clinician is in
`ui-spa/src/review/messages.json`, worded by the CSO. The SPA imports it and
`tests/test_review_messages.py` reads it. That test walks the AST of `review_app.py` and
`review_render.py` for every literal code in `Refuse(...)`, `ReviewError(...)` and every error
body, and requires a sentence for each status and code, and no spare one. It does the same for
the required blocks, the status's two reasons, the eight warning kinds (the `_warn` calls and
`MN.CHECK_OF`), the marks, the fail-safe reasons, the checks, the statuses and the tags, and it
holds the limits a sentence quotes (120, 4,000, 60,000, 50,000) to the server's constants.

**A refusal is read by HTTP status and code together** (ruling a4). The loader passes a
`ReviewError`'s code on as 409, on GET and POST alike; a decision passes the same code on as
422. A 409 `render_failed` means the generation cannot be reviewed and takes the
`rerender_mismatch` sentence; a 422 `render_failed` is about the one change. Each sentence
also says what the screen does next: no review screen (`closed`), read the view once and show
what is recorded (`refresh`), or keep the editor (`stay`).

**Nothing is sent twice.** After `stale`, `finalised`, a server failure or no answer at all the
SPA reads the view once and shows it. What the clinician had typed is kept beside it,
read-only, and is never sent. A draft is bound to the hash of the content it was typed
against: when that hash changes, the draft is set aside the same way. Every editor starts again
from the view after such a refresh, even when the view that comes back is the one already on
screen (a decision that never reached the server). An edited medicines list is dropped, not
kept: it is a list, not text, and the screen does not promise "unsent text" for it.

**The one thing that is read again on request.** If a read of the view gets no answer, or the
server fails it, the screen says so and offers "Try again". That sends one GET of the view and
nothing else; a GET is safe to repeat. Nothing is read again by itself.

**The gate** (decision 14). Copy and Download are rendered where the view's `can_release` is
true and nowhere else: not where a final text exists, not where the generation is finalised.
What leaves is the final text byte for byte. Print is default-deny: one rule hides everything,
and only a released document's final text carries the marker that shows it.

**The gate covers the app's own controls, and says so.** Text on the screen can still be
selected and copied by hand, before review as after it (decision 14: blocking selection would
push a clinician to click through). And **Reject needs no attestation tick**: the tick attests
what is confirmed. Rejecting a document withholds that document only. If another document
is approved, the final rejection releases the approved subset. The screen warns when a GP
letter could be issued without the summary containing the full list of medicines.

**What cannot be edited** (ruling a2). The view gives the names of a document's required
blocks, not their lines, so the editor lists them, each by the label or heading the document
prints ("the "NOTES CONFLICT" block"), and the server refuses a text without them. "Start this
edit again" resets the editor to the generated text. (Since PR B2 the view gives each block's lines
too, and the list names a block from the first of them.)

**PART C under two statuses** (decision 15). While 5a says `not_documented` or
`referenced_not_listed`, PART C cannot be confirmed or edited on the screen (it can still be
rejected), and the screen says the way through is the medicines list. The two statuses are held by a test to the statuses
whose PART C medicines box is a note to the clinician.

**Why an entry is marked** (ruling T2). A fail-safe mark sets `citation_status` to
`citation_unverified` even where the entry's citation verified, so on an entry with fail-safe
reasons the screen shows the reason sentences and not "the source ... could not be verified".
From PR 3 the documents make the same distinction: such an entry's line reads "flagged by an
automatic check", not "source not verified".
The view's citations carry no verified flag, so the screen calls them the draft's own
citations. Checks are shown on any entry the draft wrote, marked or not. An entry the clinician
confirmed unchanged keeps its checks and fail-safe reasons, under "Confirmed by you": the draft
still says what it said, and they are why the entry was marked. An entry the clinician changed
or added shows none: they describe values that are no longer there. (Since decision 65 it shows one,
"This medicine is in the list more than once.", which describes the list: "Codex re-check 4 on PR #34"
below.)

**Warnings** (ruling a3). Each document lists its review warnings: the heading as the document
prints it, the sentence number where there is one, and the kind in plain words, under "These
are checks, not a complete list of problems.", which is shown with no warnings too.

**HAZ-15.**

- The patient label is typed by the clinician and held in React state. It is in no request,
  no storage, no URL, no title and no message to another tab, and it is in no copied,
  downloaded or printed text.
- The browser hashes the notes as the dispatcher does (after Python's `str.strip()`: 29
  characters, which include U+001C to U+001F and U+0085 and do not include U+FEFF) and keeps
  the hash, not the notes. The check runs for each generation before its view is read. A
  different hash and a missing `input_sha256` both mean the drafts are not shown; the list of
  generations calls that "Not shown", not "Failed", because the generation did not fail.
- If the browser cannot compute the hash, no generation is started: one that could never be
  shown would be spend for nothing.
- Editor state is keyed by job id (ruling a5): one generation's unsent text, open editor or
  attestation tick is never shown or sent under another.
- The stale flag shows at 60 minutes. The newer-generation flag crosses tabs through
  `BroadcastChannel`, which carries a job id and a time and nothing else.
- The list of generations belongs to the tab; a reload clears it.

**The fixtures are real views.** `tests/build_review_views.py` drives the real review function
on the invented generation of `tests/review_fixture.py` through each state the screen shows and
writes `ui-spa/src/test/fixtures/review-views.json`, with the `REV#` items' final hashes and
the notes-hash cases as Python computes them. A pytest test requires the committed file back
from a fresh build, with the clock and every id fixed.

### After Codex round 1 on PR #22 (5 Dec 2026)

Codex's first review of the SPA found eleven P1 and three P2. The author ruled them as five
classes; each is a rule the SPA now keeps.

**A. What the clinician attests is exactly what is sent.**

- A decision is built from what is on screen when the button is pressed. There is no draft that
  is not on screen: typed text lives in an open editor. Closing the advice or a document editor
  sets the text aside, read-only (captioned "This is what you typed. Check the screen above to
  see whether it was saved."; until re-check 5 it read "Your unsent text is below. It was not
  saved.", below); closing the
  medicines editor discards its field edits and keeps the confirm ticks, which are always shown.
  While an editor is open its button says what pressing it does: "Discard changes" on the
  medicines list, "Close editor" on the advice and on a document.
- Confirm sends the text shown. A document showing the clinician's edited final text is
  confirmed again as an edit with exactly that text: an accept would put the generated draft
  back. A document showing the generated text is an accept.
- Any change to what is shown clears that unit's attestation tick. Any change to the unit's
  base (its hash, the view's revision, a step unit's content) rebuilds the unit, tick included.
- A draft is stored with the hashes it was typed against: a document's own and both step
  units'. A step change can leave a document's rendered hash as it was (the case that showed
  decision 6's finding), so all three are compared, on every view taken, the first one after a
  return to the generation included.
- A document can be edited only while `documents_open` is true (and PART C only when not
  blocked). The discharge summary's editor is drawn below the two step units, never in their
  place.
- A decision that waits behind the lost-edits dialog is sent only if nothing changed meanwhile:
  every other control is disabled while it waits, any change that still gets through cancels
  it, any new view cancels it, and it is sent only at the revision and hash it was built on.

**B. Every answer belongs to its request, and a superseded answer changes nothing.**

- A status answer, a review view and a decision's answer are used only if their `job_id` is the
  id that was asked for. A job id from the dispatcher is a ULID, and is never added to the
  tab's list twice. Something that is not a ULID is an answer that cannot be read. An id the
  list already holds cannot be a lost first attempt's generation (that one was never added), so
  it is an answered anomaly: the next attempt has a new key.
- An answer that arrives after its request was superseded (a switch to another generation, an
  unmount, a newer request, a StrictMode re-run) changes no state, no draft, no list order and
  no flag. A view never replaces one with a higher `review_rev`. The list of generations cannot
  be used while POST /generate is in flight, and keeps the order the generations were started in.
- The Idempotency-Key is bound to the notes **and the label**. Any change to either gives a new
  key and takes the retry sentence down; the key reference holds the notes hash, never the notes.

**C. Every sentence is true on the path that shows it.**

- A view is read strictly. A value that decides what is sent or what is protected (a discharge
  status, a tag, a recorded action, a clinician state, a required block name, a citation role)
  must be one the SPA knows, or the view is unreadable and there is no review screen: the
  screen says that it and the server are at different versions, and offers no "Try again",
  because reading again cannot mend that. A value
  that is only explained to the clinician (a warning kind or heading, a mark, a check, a
  fail-safe reason) may be unknown: it is never shown as text and gets a fixed sentence. A line
  id that is not well formed, and a model version or error code that is not a plain token, are
  not shown. A test holds each of these sets and patterns to the server's own.
- After a decision whose answer was lost, or that the server failed (a 5xx, or an answer nobody
  can read: the server can fail after the write), the screen shows what is recorded and says
  that it **cannot tell** whether the decision is part of it. Each case has its own sentence
  ("The connection failed…", "The server did not answer clearly…"). There is no "not recorded"
  (corrected by Codex re-check 1, below: this ADR first read an unchanged revision as "not
  recorded") and no "recorded" (withdrawn after Codex re-check 2, below: this ADR first compared
  the refreshed view with what was sent). Typed text is captioned as what was typed, with a
  pointer to the screen. (Until Codex re-check 5 a second caption, "It was not saved", was used
  where the server refused with a code that wrote nothing or the text was never sent; it is
  withdrawn, below.) What a lost or refused decision
  left behind stays on screen if the refresh shows the review finalised.
- A 2xx from POST /generate that cannot be used is treated as no answer: the worker may have
  started, nothing is claimed, and the key is kept.
- A refusal with no code the SPA knows is read by its status: a 401 is "signed out", whatever
  its body.
- A reset notice names the decision it removed: confirmed or edited, or rejected.

**D. No request is sent again by the browser.** Every request sets `redirect: 'error'`; a
redirect is treated as no answer.

**E. The lost-edits warning lists what would be lost.** It is a line diff in order: removed
lines and moved lines as well as added ones, each said in words ("Removed:", "Added:") as well
as shown struck through or underlined.

### After Codex re-check 1 on PR #22 (5 Dec 2026)

Codex's re-check at `1877bf9` found seven P1 and two P2, and CI was red. The author ruled them
as eight rules (and the CI failure as its own). Each is a rule the SPA now keeps.

1. **A tick is bound to what it was given against.** An entry's confirm tick is kept only while
   the entry has the values that were on screen when it was ticked. Any change to the entry
   clears it, removing the entry clears it, and closing the editor keeps it only if the restored
   entry is the one that was ticked: a tick given against a changed dose never moves to the dose
   that was discarded.
2. **A view is taken only as the answer it claims to be, and it resets every tick.** A 201 is
   taken only if it carries this generation's id and a revision greater than the one that was
   sent; otherwise it is an answer nobody can read. Every view that is taken rebuilds every
   unit, so the three attestation ticks are cleared, and it clears every entry tick it does not
   itself record.
3. **After a lost or failed answer the screen never says "not recorded".** A read can be
   answered before the write it follows has committed, so a view that does not show a decision
   shows nothing about it. A read that was ignored (an older revision) or superseded settles
   nothing. That a decision was lost is kept with the generation BEFORE the view is read, so
   leaving cannot lose it. (This rule also said when the screen may say "recorded": only when
   every part of the decision is in a later view as sent. Re-check 2 found that a view cannot
   show that, and the claim is withdrawn: see ruling 2 below.)
4. **Only the two step blocks exist.** PART A's `blocks` must have exactly the two step keys,
   each range two integers with `0 <= start_line < end_line <=` the number of lines in the text,
   and the two ranges must not overlap; otherwise the view is at another version. The units are
   drawn from the two known keys, never from the entries of the server's object.
5. **Nothing changes while POST /generate is in flight.** The label and the notes are disabled,
   and a change that still reaches them is ignored. A 5xx with none of the dispatcher's codes
   (a gateway timeout) gets a new key, as ruled, and says what is known: the generation may
   have started and will not appear in the list.
6. **A replay keeps its first start time.** The time Generate was first pressed is kept with
   the key; a retry that replays the same generation uses it for the list, the
   newer-generation flag and what other tabs are told.
7. **A draft is also bound to the unit's recorded decision.** A newer saved edit can leave all
   three hashes as they were, so the decision (its seq and action) is stored with the draft, and
   a newer one sets the draft aside. After a refusal or a lost answer EVERY open editor starts
   again from the refreshed view, not only the decided unit's.
8. **Fields are normalised before they are compared.** Whether a medicines change differs from
   what is recorded (an accept or an edit, and whether the lost-edits warning is needed) is
   decided on fields cleaned as the review function cleans them, so space typed at the ends of a
   field is not a change. The fixtures carry the server's own cleaning of nineteen inputs.

### After Codex re-check 2 on PR #22 (6 Dec 2026)

Codex's second re-check at `e152bb1` found seven P1 and two P2, on holds (c), (e) and (g). The
author ruled them (rulings 1 to 9 of 6 Dec 2026). One is a change of design.

**The change of design: the screen never says that a decision whose answer was lost "was
recorded".** Every round had found a fault in that claim. Proving it needs two facts a view does
not carry: which request wrote the state on screen, and on what base. So after a lost answer, a
failed answer or an answer nobody can read:

- the unit gets the "cannot tell" sentence for its path, and the screen shows what is recorded;
- what was typed stays beside it, captioned "This is what you typed. Check the screen above to
  see whether it was saved.";
- both stay until the unit is decided again from this screen;
- no later view is compared with what was sent. The two "recorded" sentences are withdrawn.

Unchanged: a 201 is the server saying it recorded the decision. (This round also kept a second
caption, "It was not saved.", for an answered refusal that wrote nothing or text never sent, and
took it away beside the same text recorded. Re-check 5 withdrew it: see below.)

The other rules the SPA now keeps:

1. **A step control shows its own step.** Two well-formed ranges can be the wrong way round, and
   the advice would then be confirmed over the medicine lines. A view is read only if 5a's range
   starts on the medications heading and 5b's on the safety-net heading, each exactly as
   `review_render` renders it, and:
   - 5a's range holds at least one more line. The rest is the medicines box, which the pipeline
     prints from stored entries the view does not carry whole, so it is not checked;
   - with advice the clinician edited, 5b's range is exactly the lines of `advice_text`, a blank
     line, the pinned label line and the pinned line (or the pinned line alone, with no advice):
     `review_render` builds that block from those and nothing else;
   - with the draft's own advice, 5b's range is the pinned line alone, or ends with a blank line,
     the pinned label line and the pinned line. The lines before are the draft's quotes with
     their citations, which the view does not carry.

   A view is never refused for what the clinician typed. The three server strings are in
   `messages.json`, and pytest holds them, and the rule on every route, to `review_render`.
2. (The change of design, above.)
3. **A decision in flight is kept with the generation.** Before the POST is awaited, the SPA
   stores that a decision on that unit is in flight, with what was typed for it. If the screen is
   left before the answer comes, no screen will hear that answer. On return the typed text is
   set aside, captioned as typed, never "It was not saved."; a medicines list is dropped. That
   path has no sentence on the unit: "the connection failed" would not be true. The record goes
   when the answer is heard in the mount that sent it, or when the unit is decided again.
4. **One normalisation for what is sent.** A medicines field is sent as `null` exactly when the
   server's own rule would empty it. JavaScript's `trim()` decides nothing that is sent or
   compared with the server: it removes U+FEFF, which the server keeps, and a tick given against
   that value was sent with another.
5. **One entry, one row.** A view whose medicines entries repeat a non-null `entry_id` is not
   read: the review function refuses such a list, so the view is not the server's, and one tick
   on it would change two rows. No id can read as another row's key.
6. **The view's own tick comes back with its values.** An entry the view records as confirmed
   was confirmed with exactly the view's values. When the row has those values again (the editor
   closed, a field typed back, the entry put back) it is confirmed again; with any other value
   it is not. A tick the clinician gave in this session is still bound to what it was given
   against (re-check 1, rule 1).

Two readings were recorded with no change of code:

- **An older view after a return.** The review function reads the record with a consistent
  read, so a read made after a revision was seen cannot return an older one. The rule within a
  mount (a view never replaces one with a higher revision) stays.
- **A dispatch code at another status.** The dispatcher sends `dispatch_failed` only with 500
  and `worker_invoke_failed` only with 503. Either code at any other status is an answer the
  SPA cannot read, and gets the sentence that says only what is known. A test holds the two
  pairs to the dispatcher's code.

### After Codex re-check 3 on PR #22 (6 Dec 2026)

Codex's third re-check at `94ab599` found four P1 and two P2. The author ruled them (decisions A
and B, rulings 1 to 4 of 6 Dec 2026).

**Decision A: what the SPA is held to.** A view whose own fields contradict each other (its
text against its unit fields; an entry's state against its marks) is not something the SPA can
be made safe against field by field: the SPA cannot check everything the server knows, and each
round found another way the server could contradict itself. The place to stop that is the review
function, which holds the whole draft. A finding that needs such a view is a follow-up, for the
review function where the server can check it. Every other answer stays in scope for the SPA: an
answer to another request, and a late, repeated, out-of-order, missing, refused or unreadable
one.

- **Not yet built (a follow-up for the review function):** the review function will check that
  PART A's safety-net block shows the advice it records (5b's advice quotes, or the pinned line
  alone exactly when there is no advice) and refuse the view otherwise. Until then a view whose
  block and `advice_text` disagree, on the draft's own advice, is read by the SPA: its check of
  that route is the heading and the pinned ending, as at re-check 2. **Built** (11 Dec 2026):
  "The review follow-ups, PR A", follow-up 6. The SPA's check is unchanged.

Two rules the SPA now keeps:

1. **A tick the clinician took off stays off.** If a recorded tick has a checkbox (a confirmed
   entry that still carries a mark, which the review function never sends) and the clinician
   unticks it, the untick is kept for that row until the clinician ticks it again or the editor
   starts again from a new view. A field edit, a value typed back, the entry put back and
   Discard changes do not bring the view's own tick back over it.
2. **Every aside is made one way.** Text is set aside by one function, wherever it happens: an
   editor closed, a refusal, a lost or failed answer, an answer not heard, a view that moves a
   draft's base.
   - Only a typed change is set aside. An editor whose text is still what it opened with sets
     nothing aside, and never replaces text that was set aside before. An editor with a change
     of the clinician's own replaces it.
   - (Withdrawn at re-check 5 with the caption it served:) "It was not saved." is never said
     beside the same text recorded, decided as the aside is made and against each later view.

(Decision B is about the WS7 test helper for the C2 set-up check, which this PR also touches; it
is recorded in the PR, not here.)

### After Codex re-check 4 on PR #22 (6 Dec 2026)

Codex's fourth re-check at `b003171` found three P1 and one P2. The author's rulings (1 to 3 of
6 Dec 2026) apply decisions A and B and re-check 1's rule 3; no new decision was needed.

**A text whose fate is unknown is never "not saved".** (Withdrawn at re-check 5 with the caption
it served, and the record of unheard texts with it: see below.) The write of a decision can land after
any read of the view. So a view that does not show a text says nothing about a text this screen
sent and never heard the answer to.

- For each unit the SPA keeps the texts it sent whose answer it did not hear: lost, a server
  failure, an answer nobody can read, or never heard because the screen was left. Each is kept as
  the server would store it for that unit, with the generation, so it survives leaving and
  returning.
- Text that is set aside and is one of them gets the caption that makes no claim, as text the
  view holds does: when it is put in an editor again and the editor closed, when it is sent again
  and refused, and when a view moves its editor's base.
- A unit's texts are cleared by its next 201. That request was made at the newest revision, so an
  earlier one either was recorded before it, and the 201's view shows it, or can never be
  recorded, because its revision is behind.
- A text the server refused with a code that wrote nothing is not kept: "It was not saved." is
  true of it.

**Not built (a follow-up for the SPA, P2 under decision A):** a tick the clinician took off is
lifted by any refresh of the screen, a read that brought an older view and was ignored included.
It should be lifted only by a view that is taken, or by a new tick. It needs an entry recorded as
confirmed that still carries a mark, which the review function does not send.

### After Codex re-check 5 on PR #22 (7 Dec 2026)

Codex's fifth re-check at `8173e52` found four P1. The author made two decisions (C and D) and
three rulings of 7 Dec 2026.

**Decision C: the set-aside text makes no claim.** Each of the last three rounds found a new path
on which "It was not saved." was said beside text that was saved: an answer to another request
taken as this unit's, a decision still in flight, a write that lands after the read. Whether text
was saved is a fact about the server that the screen cannot always know. So the caption stops
claiming it, as "recorded" did at re-check 2:

- every aside is captioned "This is what you typed. Check the screen above to see whether it was
  saved.";
- "Your unsent text is below. It was not saved." is withdrawn;
- what served only the choice between the two captions is removed: the record of texts sent and
  never heard, and the comparison of set-aside text with the view;
- the rules about what is set aside stay: only a typed change; an editor as it opened sets
  nothing aside and replaces nothing; a decision nothing was typed for leaves earlier text where
  it is; leaving keeps what was typed; an aside stays until the unit's next 201, or until an
  editor with a change of its own replaces it;
- the unit sentences are unchanged, the refusal sentences included: they report the server's
  answer to that request.

(Decision D is about the WS7 test helper for the C2 set-up check, which this PR also touches: a
fault the base's helper would also miss is a WS7 follow-up, not a hold on this PR. It is recorded
in the PR, not here.)

## PR 3: the medicines wording (10 Dec 2026)

`task/w10-meds-wording`: checklist items 11 and 12. Shina (author/CSO) ruled the wording and
the rules R1 to R4 on 10 Dec 2026, before any code, and ruled on the plan the same day (the
mark predicate, and the pin on a confirmed entry). It changes three files of the pipeline
package (`reconcile.py`, `assemble.py`, `render.py`) and two of the review function
(`review_render.py`, `review_app.py`). No step prompt, no schema and no SPA source changes.

**The wording.** Fixed text: change it only with a new CSO decision.

| | Where | Text |
|---|---|---|
| W1 | PART A and PART B, at the end of the medicine line of an entry the 5a fail-safe marked | (flagged by an automatic check — check the notes) |
| W2 | PART C, on the same entry's line | [to be confirmed — flagged by an automatic check] |
| W3 | PART A and PART B, directly under the medicines status line | [the line above and the medicines below disagree — confirm] |
| W4 | PART C, directly under its medicines status line | [to be confirmed — the line above and the medicines below disagree] |

**Item 12: a fail-safe mark has its own wording (R1).** Until now an entry the fail-safe marked
(ADR-012) read "source not verified", also where its citation had verified. W1 and W2 go on an
entry that holds a fail-safe block, whatever its reasons, in place of the unverified wording:
one mark per entry, after the "notes disagree" and "inferred" notes, which keep their order.
An entry whose citation did not verify and that holds no fail-safe block keeps "(source not
verified — check the notes)" and "[to be confirmed — source not verified]". This is the key the
review screen already uses (ruling T2).

"Marked by the fail-safe" is one predicate, `reconcile.failsafe_marked` (the block is there),
and every reader of it calls it: the A and B line (`assemble.med_line`), the C line
(`render.medicine_line`), PART B's "Continued unchanged" count (`assemble._clean_continued`)
and the gate's marks (`review_render.entry_marks`). The fail-safe always sets
`citation_unverified` with its block, so the last two change nothing 5a can produce. They are
there so that a stored entry holding a block beside a `verified` status could not print W1
while PART B counted it as unchanged and the gate let 5a through.

A confirmed, edited or added entry re-renders with no mark of either kind, because
`recon_for_render` builds it fresh, with no fail-safe block. A test pins that.

One difference is left, in a state 5a cannot produce: a fail-safe block with no reasons prints
W1 on the page, and the screen, which keys on the reasons, shows its "unverified" sentence.

**Item 11: the status line and the list disagree (R2).** W3 and W4 appear exactly when the
discharge status is `none_required` or `not_documented` and at least one entry is active (any
tag but stopped or withheld). It is 5a's own rule, and one function decides it,
`reconcile.active_where_none_documented`. Every reader calls it:

| Reader | What it does with the answer |
|---|---|
| 5a (`reconcile.reconciliation_check`) | `reconciliation_check` is `drugs_where_none_documented` |
| 8a, PART A and PART B (`assemble.meds_box_a`, `meds_box_b`) | W3 under the status line |
| PART C (`render.medicines_box`) | W4 under the status line |
| the gate (`review_render.status_conflict`, its first half) | 5a is refused: `status_contradicts_entries` |
| the review view (`review_app`) | `reconciliation_check`, from the current content |

The note is computed from the status and the entries each time a box is rendered. It is never
read from a stored `reconciliation_check`. It is never printed for `listed` or
`referenced_not_listed`. Under `listed` with no entry the box prints its "not documented" line
and no note.

The generation is still released (ADR-012, "Known limits"): 8b does not fail the job. What
stops the draft is the gate. 5a cannot be accepted, or sent back unchanged, while the status
contradicts the list (decision 7), so no document can be decided while the note shows. The note
is inside the medicines box, a required block (decision 15), so a hand edit cannot remove it.
W4 is a bracketed note, so PART C cannot be final with it (decision 9).

**The carried item (R4).** The review view's `reconciliation_check` is computed from the
current 5a content with 5a's own function. The stored value describes the list before any edit
and is no longer read; it is not rewritten either. 5a's own output does not change:
`reconciliation_check` takes the same value as before on every input.

**Unchanged (R3).** "(source not verified — check the notes)" on a contradiction row, on a
header field and after a prose section; the note under a PART C section that draws on
unverified facts; every other fixed line.

**The frozen scorer.** None of the six files frozen at `76276c9` changes.
`evals/score_patient.py` assembles PART C through `render.assemble_part_c`, so the PART C it
scores carries W2 and W4. On invented fixtures the gate on A + C, the non-English check and
HAZ-03 give the same result as on the same PART C in the base wording, and each of the three
is shown to fail on those fixtures (`tests/test_meds_wording_scorer.py`). Prose FK, which
decides bar line 7, does not move.

**Full-C FK is not comparable across this commit.** PART C holds more words where a note is
printed, so full-C FK rises: on the three invented fixtures from 4.36 to 4.64, from 4.04 to 4.59
and from 4.27 to 4.78. It is a reported figure, never a bar. A comparison of full-C FK uses one
wording version, as scorer v4's flag counts are not comparable across `76276c9`.

**The other readers.** `evals/make_patient_sheets.py` and `evals/score_assemble.py` call the
same code and print the new wording. `evals/score_meds.py` (D4) never reads 5a's
`reconciliation_check`: its `drugs_where_none_documented` is its own finding, from the gold and
the entries' tags. Nothing is claimed here about D4. The R1 tooling is unchanged and unwired;
none of it imports these constants or functions.

**Change control.** This is a change to the pipeline and to clinical behaviour: the wording on
a medicine line the fail-safe marked, a new note in the medicines box of all three documents,
and one more case in which the gate holds an entry.

- `pipeline_version` changes, from
  `e9ffeaec0b020141ee8acdf1ea59d7288f8e17ed684d1569fef6b4ce2516c11e` to
  `430990138f9ab7e3c10c83a910fef7d97e5f174384ef42ce57f22da37f1a4195`. A WS7 baseline frozen after
  this change is keyed by the new value.
- A hazard-log re-assessment entry is needed before this goes live at W11, and a safety case
  addendum if the CSO finds it changes clinical risk. Both are the CSO's.
  `docs/WS4-HAZARD-LOG.md` and the safety case are not edited here. The hazards it bears on:
  - **HAZ-04** (an unreviewed draft): a mark is a control only if it is read. W1 says what
    made the mark; the gate holds 5a while the status and the list disagree.
  - **HAZ-06** (fabrication of a safety-critical field): a medicine listed where the notes
    document none is now noted in all three drafts. It is still released.
  - **HAZ-09** (silent resolution of a contradiction): the draft's status line and its list
    disagree. W3 and W4 say so and choose no side.
  - **HAZ-13** (a rule scoped too narrowly): each of the two rules is one function with every
    reader calling it. The limit stays that the note reads the status and the tags, not the
    notes.
  - **HAZ-17** (the patient version): PART C's notes to the clinician change. PART C cannot be
    final while it carries one.
- Nothing new is stored, and nothing new reaches the audit table, the trace or a log. The
  documents hold new fixed strings. 5a's output is the same.

**Not done.** The refactor of 8b's PART C half ("Considered and rejected") stays out (the
author, 10 Dec 2026). At W11 the model card takes the new wording wherever its v2.0 text
describes the marks; today it quotes none.

### After Codex round 1 on PR #23 (10 Dec 2026)

Codex's first review at `d029d6f` found two P1 and two P2. The rulings are the author's
(Shina, author/CSO), 10 Dec 2026. No pipeline file changes in this round, so `pipeline_version`
stays as above.

**Carried to the PR #21 follow-ups PR, not held here (findings 1 and 2).** Both are in code
that PR 3 does not change, and both classes are older than PR 3.

- **Finding 1: an earlier draft, sent again, can keep a removed medicine under the medicines
  block.** A document's final text must hold each required block verbatim (decision 15). It
  is not checked that the medicines section ENDS where the current 5a ends. Take a generation
  under `none_required` with one active medicine. After a 5a edit removes that medicine, the
  medicines block is the status line alone. The earlier draft of PART A or PART B holds that
  line too, at the top of its longer block, so sent back as a hand edit it is accepted with W3
  and the removed medicine still in it. `final_document` and `has_lines` are unchanged since
  PR #21, and the class falls under the ruling of 4 Dec 2026 that free text next to a protected
  block is allowed. The follow-ups PR already owns the required blocks' line ranges. It checks
  where the medicines section ends against the current 5a, with Codex's regression test: the
  earlier draft submitted after the last active medicine is removed. **Built** (11 Dec 2026):
  "The review follow-ups, PR A", follow-up 8.
- **Finding 2: the text of a pipeline note inside a model-written 5a value.** A value the
  model wrote (a frequency, say) can hold the text of one of the pipeline's fixed notes. The
  line then prints that text twice, and when the entry is confirmed as written the copy inside
  the value stays. A parenthesised one (the PART A and B marks) then passes PART C's final
  check, which refuses square brackets only (decision 9). The old marks have had this exposure
  since 5 Nov 2026, and PART C's final check is unchanged since PR #21; PR 3 adds W1 to the
  strings. It is fixed as its class at the review boundary, outside the pipeline package:
  (i) an entry whose model-written value holds any of the pipeline's fixed note strings cannot
  be confirmed as written, only changed or removed; (ii) a clinician-typed value may not hold
  one; (iii) PART C's final text holds none of them, the parenthesised PART A and B marks
  included. One screen sentence is worded by the CSO then. **Not built in PR A** (it needs that
  wording): carried to the pull request after it.

**The version boundary (finding 3).** The review function re-renders the stored units with
the code it is deployed with, and requires the released documents back byte for byte
(decision 7). So a draft made by an earlier renderer cannot be reviewed after a deploy that
changes rendering, as this PR does:

- every review request for it is refused with `rerender_mismatch` (409). It fails closed:
  nothing is reviewed and nothing is released from that draft;
- the clinician starts a new generation. The screen says: "These drafts cannot be reviewed or
  released. Start a new generation, or write the documents by hand.";
- choosing the renderer by the draft's recorded `pipeline_version` is not built;
- nothing is affected before W11, because no pipeline draft exists in production until the
  cut-over. From then on, a deploy that changes rendering closes the review of the drafts made
  before it. A draft lives 24 hours.

**A report-only figure is not asserted (finding 4).** `tests/test_meds_wording_scorer.py` no
longer holds the full-C FK values or requires the new one to be higher: a report-only figure
could otherwise fail CI while every decided result was the same. The test keeps prose FK equal
across the two wordings, and every decided verdict. The full-C figures above are a record of
one measurement on three invented fixtures.

## The review follow-ups, PR A (11 Dec 2026)

`task/w10-review-followups`. Eight follow-ups that PR #21, PR #22 and PR #23 owed to the review
function, each fixed as its class, on the server side only. Shina (author/CSO) split the owed
list into two pull requests on 11 Dec 2026, approved the plan for this one the same day, and
ruled on six points of it, on one cell of a table, and on four additions. No file under
`src/generate/pipeline/` or `ui-spa/` changes. The review view keeps its shape, and every refusal
uses a code that already had a sentence.

**Not in this pull request, carried to the next (it changes the view and the SPA and needs CSO
wording):** the text of a pipeline note inside a model-written 5a value (PR #23 round 1,
finding 2); the line range of each required block in the view (PR #22, ruling a2); and a clearer
sentence for the blank line under a block (follow-up 8 below).

### The eight

1. **A log line never carries an AWS error's text** (Codex re-check 1 on PR #21). The status
   handler's two reads and the dispatcher's four log calls logged the service's error whole,
   with its free-form `Message` (and, for a cancelled transaction, each reason's). Each now logs
   one line: the event, API Gateway's request id and the error's code. The request id is logged
   only in its one shape, the same pattern in the three handlers, else `unavailable`. The review
   function's lookup line already held only the code; it gains the request id. (Its three
   write-failure lines gained it after Codex round 1, below.)
2. **The "Held back" pointer is located from the decision that made it** (Codex re-check 1). It
   was found by scanning what 8a printed, so a pointer 8a failed to print was not required. It is
   now derived from step 6's `section_held_back` checks, for a heading with no section, and
   located together with its heading. A derived pointer that is not there closes the render
   (`block_not_found`); so does a pointer the document shows that was not derived. The condition
   repeats 8a's, because 8a's cannot be called for this alone; a test runs the real 8a over ten
   shapes of composition and fails when the two part. The other ten blocks were already derived
   from their decisions.
3. **Every combination of cancellation reasons has one answer** (Codex re-check 1; the author's
   table). Each operation must carry an explicit, known code: a reason with no code is no longer
   read as "did not fail". The table is below.
4. **The test fake's plain update validates and evaluates a condition as a transaction does**
   (Codex re-check 1). It had passed conditions DynamoDB would reject or find false.
5. **Every regular-expression check of a caller-supplied value is a `fullmatch`** (Codex
   re-check 1). `match` with a `$` passed an id with a final newline, which then reached
   DynamoDB before its 404. The patterns' text is unchanged.
6. **The documents show the advice the view records** (Codex re-check 3 on PR #22, finding 1;
   the author's rulings of 6 and 11 Dec 2026). The view states the advice in `advice_text` and
   prints it in PART A, B and C. In each document the block must show exactly that advice: the
   draft's quotes (each printed in A and B as a quoted line with its citation) or the clinician's
   lines, and the pinned line alone exactly when there is no advice. Otherwise the view is
   refused. PART C is held to it as well as PART A (the author's answer 2), and PART B, whose
   block is PART A's lines.
7. **No caller value reaches a string operation, an encode, a hash or a store unchecked** (the
   author's ruling a8 of 5 Dec, and answer 5 and addition A of 11 Dec 2026). A string UTF-8
   cannot encode (a lone surrogate, which JSON carries as an escape) is refused as the bad field
   it is. In the dispatcher a body that is not a JSON object, `notes` or an `output_type` that
   is not a string, and an Idempotency-Key that is not a string, are refused too.
8. **A block a review can change must end where the rendered one ends** (Codex round 1 on
   PR #23, finding 1; the author's rulings of 10 and 11 Dec 2026). See decision 15. The class is
   the medicines box and the safety-net block, in A, B and C: typed advice can hold the label
   line and the pinned line, so the safety-net block could be matched as the first lines of a
   longer, earlier one just as the medicines box could.

### The refusals

Every code and every sentence existed before this pull request.

| Case | Status and code | The screen says |
|---|---|---|
| The draft's documents do not show its advice (6) | 409 `advice_not_readable` | "These drafts cannot be reviewed or released. Start a new generation, or write the documents by hand." |
| A stored advice edit that its render does not show, on load (6) | 409 `not_reviewable` | the same sentence |
| An advice edit whose render would not show it (6). It holds by construction. | 422 `render_failed` | "This change could not be built into the documents. It was not saved. Change it and try again. If it keeps happening, start a new generation or write the documents by hand." |
| A pointer, or the end of a box, that the draft's render does not have (2, 8) | 409 `rerender_mismatch` | "These drafts cannot be reviewed or released. Start a new generation, or write the documents by hand." |
| The same, in a render made from an edit (2, 8) | 422 `block_not_found` | "This change could not be built into the documents. It was not saved. Change it and try again. If it keeps happening, start a new generation or write the documents by hand." |
| A final text whose medicines box or safety-net block does not end (8) | 422 `required_block_missing`, block `medications` or `safety_net` | "The {block} is missing or changed. Put it back exactly as it was, or press "Start this edit again"." |
| A cancelled write that no row of the table explains (3) | 500 `review_write_failed` | "Something went wrong on the server. The screen shows what is recorded. Try again; if it keeps happening, start a new generation." |
| An id with a final newline (5) | 404 `not_found` | "This generation was not found." |
| A 5a field, the advice or a document that UTF-8 cannot encode (7) | 422 `edit_invalid`, with the field | the field's own sentence: "... cannot be saved ..." |
| A review request body that UTF-8 cannot encode (7) | 400 `bad_request` | "The app sent something the server did not accept. Nothing was saved. Reload the page." |
| The dispatcher: a body, `notes`, `output_type` or key it cannot use (7, A) | 400 `bad_request` | "The app sent something the server did not accept. Nothing was generated. Reload the page." |
| The status endpoint: a read that failed (B) | 500 `lookup_failed` | "The status could not be checked. Trying again." |

The three `edit_invalid` sentences are true of an unencodable string and do not name that reason,
as they do not name a control character. Deleting only the blank line under a medicines box or a
safety-net block is refused with the `required_block_missing` sentence: it counts as true,
because the block's end is part of the block (the author's answer 4). A sentence that names the
blank line is carried to the next pull request's wording review.

### The cancellation table (follow-up 3)

One reason per operation, in the order `REV#`, `RES#`, `GEN#`; `GEN#` reads `None` when the
transaction was not flipping the row. The codes are `None`, `ConditionalCheckFailed` (CCF),
`ValidationError` (VAL) and `TransactionConflict` (TXC). The first rule that matches is the
answer:

1. The wrong number of reasons, or any reason without one of those four codes: 500
   `review_write_failed`.
2. VAL on `REV#` or on `GEN#`: 500 `review_write_failed`, whatever `RES#` says.
3. VAL on `RES#` (so on `RES#` alone): 413 `review_state_too_large`.
4. CCF on `RES#`, or TXC on any operation: 409 `stale`.
5. CCF on `REV#` and nothing else: 409 `review_record_exists`.
6. CCF on `GEN#` and nothing else: 409 `finalised`.
7. Anything else: 500 `review_write_failed`. That includes no operation failing, and CCF on
   `REV#` and on `GEN#` together (it answered `review_record_exists` until this change).

### Two additions (the author, 11 Dec 2026)

- **A. `output_type` is not caller text.** The dispatcher stored it on the `GEN#` row as sent,
  at any length. That was a path for caller text into the hash-only audit table (ADR-002) and,
  through its stream, into the WORM ledger. It is now absent, or exactly
  `summary,gp_letter,patient` after the strip; anything else is 400 `bad_request`, and the row
  stores the constant. The SPA never sends it. The same code is on `main`, so the live stack has
  this path until the W11 cut-over; the author records it on `main` as a known issue.
- **B. A failed read at the status endpoint is never "expired".** A failed read of the `RES#`
  item was answered as status `expired`. Both of that handler's reads, for a `ClientError` and
  for a `BotoCoreError`, now answer 500 `lookup_failed`. `expired` is kept for an item that is
  missing or past its `ttl`, or whose `ttl` is present but is not an integer (fail closed).

### What this does not change

- **The residual of 4 Dec 2026, restated for follow-up 8.** A final text must hold each protected
  block verbatim, and the medicines box and the safety-net block must now also end. It is still
  not refused when the text holds a second, conflicting list or advice elsewhere: a stale box
  left in place above a correct one, or a medicine typed below the blank line under the box.
  Requiring a heading to appear once would catch the first case, but its refusal sentence
  ("missing or changed") would be untrue there, so it needs CSO wording. Recorded for the CSO's
  W11 hazard-log entry.
- **Recorded, not fixed:** the dispatcher does not catch `BotoCoreError`, so the Lambda runtime
  logs botocore's traceback (to W11's logging hygiene); the status handler and the dispatcher
  log `user_sub` (to W11, the DPIA's worker-monitoring section); the test fake's plain update
  raises `ResourceNotFoundException` for a missing item, where DynamoDB would create it or fail
  the condition (to the next change to `tests/conftest.py`).
- **The worker's invoke payload.** 50,000 characters of notes outside ASCII become about 300 KB
  once JSON-escaped. The dispatcher invokes the worker asynchronously, and the limit for an
  asynchronous `Invoke` is 1 MB (raised from 256 KB on 24 Oct 2025; the Lambda API reference for
  `Invoke`). It fits. A payload over 256 KB is billed as extra requests.

### Change control

Clinical behaviour (CLAUDE.md (h2): the review gate). It needs a hazard-log re-assessment entry
before it goes live at W11. It bears on HAZ-04 (follow-ups 2, 3, 6 and 8), HAZ-01 and HAZ-03
(6), HAZ-06 (8), HAZ-02 (2), HAZ-24 (2 and 6) and, weakly, HAZ-14 (7). Follow-ups 1 and 5 and
the two additions are about what the logs and the audit table hold and about a true answer:
the DPIA's ground. Follow-up 4 is test code. `pipeline_version` does not change:
`430990138f9ab7e3c10c83a910fef7d97e5f174384ef42ce57f22da37f1a4195`.
(So it stood until re-check 2 on this pull request. The anchored-block design changes two files
of the pipeline, and `pipeline_version` with them: "After Codex re-check 2 on PR #24", below.)

### After Codex round 1 on PR #24 (11 Dec 2026)

Codex's first review at `0030ba7` found three P1, four P2 and three P3 ("Do not merge"). The
rulings are the author's (Shina, author/CSO), 11 Dec 2026. Cowork checked the three P1 against the
code and each was there as Codex described. No file under `src/generate/pipeline/` or `ui-spa/`
changes, no code and no sentence is new, and `pipeline_version` stays as above.

**A stored decision is held to the rules in force on load (P1 1, with P2 5).** A decision is
stored with the hashes of what it was made on. Those bind it to the content; they do not show
that the rules still allow it. A PART A edit saved before follow-up 8, holding a medicine that 5a
had since removed, kept its place and was released once B and C were accepted, although the same
text sent fresh was refused. Now, on every load and before anything stored is used:

- the stored 5a edit is turned back into the edit a clinician would send for it and put through
  the same function as a fresh edit (the types, each field's length and characters and that it
  can be encoded, the tags and the status, every marked entry confirmed, changed or removed, and
  the status rule). What comes out must be the stored content to the letter;
- the stored advice is a string or null (false, a list and an object used to be read as "no
  advice"), and a string that the advice rules accept and return unchanged;
- each decision that is still current is held too: its recorded action is the one its content
  would be given now; a 5a decision that is not a rejection passes the marks and status rules; a
  document decision that is not a rejection has a final text, which is accepted against the
  current render (the required blocks, where they end, PART C's rules) and returned unchanged; a
  rejection has no final text. (Amended by re-check 1, below: a stored final text is judged by
  the path that made it, not as a typed edit.)

A stored decision that fails closes the review: `409 not_reviewable`, "These drafts cannot be
reviewed or released. Start a new generation, or write the documents by hand.", on GET and POST
alike. A decision that is no longer current is dropped, as before, and is not judged.

- **A review that is already finalised** (the row's `draft` is false) and whose stored text fails
  gets the same 409. No view is served, so no final text and no `can_release` reach the SPA: the
  screen shows that sentence and nothing can be copied or downloaded from that review. The audit
  record is unchanged: the `REV#` items and `draft = false` still say what was decided. The
  status endpoint still serves the generated drafts, labelled as unreviewed. The clinician
  starts a new generation.
- **The same holds at any later deploy that tightens a rule.** A review in progress, or a
  finalised one inside its 24 hours, whose stored state no longer passes is closed. Nothing is
  live before W11.
- **A finalised review is judged before anything is dropped** (PR B; the author's ruling 5 of
  13 Dec 2026). A rule that changes a unit's content hash puts the stored acceptance out of
  date, and a decision that is out of date is dropped, not judged: the review would stay
  released. So a finalised review closes (`not_reviewable`) when its current 5a content holds
  an unresolved mark, or its advice is the draft's and cannot be confirmed
  (`State.hold_finalised`).

**Where a required block is located (P1 2 and P1 3).** A model-written 5a value can hold a line
break (the facts schema's fields are plain strings), and advice is typed. So the medicines box
and the safety-net block can carry lines that read as another required block. The locator took
the first run of matching lines, ignoring space at the line ends, and checked the ending
afterwards. Three failures followed: an indented copy of PART B's GP-actions heading and pointer
inside a 5a value was located in place of the genuine pair, which could then be deleted; a
pointer line inside a medicine, with nothing held back, closed a reviewable generation; and an
indented copy of PART C's advice heading and pinned line inside a 5a value was chosen first, did
not end, and closed a reviewable generation. The rule now, at render and in a final text alike:

1. **One order.** The medicines box is located first, then the safety-net block, then the rest
   as the view lists them. Those two are the required blocks that carry free text, so a copy of
   another block can sit inside one of them and nowhere else that code renders; and the box comes
   before the safety-net block in A, B and C, so a copy of the safety-net block inside the box is
   passed over, and a copy of the box inside typed advice comes after the real box. (Document
   order for every block would mean repeating 8a's layout in the review function.)
2. **Outside the blocks already located.** A candidate that overlaps one is passed over.
3. **Where it ends.** For a block that must end, a candidate qualifies only if the line after it
   is blank or the text ends there. The ending is checked while the candidate is chosen, and the
   lines kept are that candidate's own.
4. **The "Held back" pairs** are matched to the letter, as 8a prints them, and the pointer lines
   are counted the same way: outside the other required blocks. A pointer line inside a medicine
   is the box's text, protected with the box, and is not a pointer.
5. **One pair of blocks shares a line by definition** and is exempt: PART C's pinned line is the
   last line of PART C's advice section.
6. **In a final text, the same walk.** Each block is given the first place where its lines stand
   to the letter, where it ends if it must, outside the places given to the blocks before it. The
   block reported missing is the first in the view's order. The rendered text always passes,
   because this is the walk that located its blocks. (Replaced by re-check 1, below: the blocks
   are placed by search for an arrangement, and the block reported is the first with no place of
   its own. Replaced again by re-check 2: no search; the rendered order.)

The same class from typed advice is closed with it: a copy of PART C's medicines box, or of
PART B's "Re:" line, typed as advice no longer stands in for the real one.

- **Not caught, and recorded with the residual of 4 Dec 2026:** a copy inside a *second* copy of
  a block that the clinician pasted elsewhere in the text. (The author's decision 2 of 12 Dec
  2026, about 15:55, records an example and why it stays: "After Codex re-check 3 on PR #24".)
- **Carried to the next pull request:** the same imitation inside model-written step-7 prose, as
  a copy before the real block (the locator takes the first place that qualifies). It predates
  this pull request. It goes with its root, a model-written 5a value that holds a line break,
  under the class of PR #23's finding 2.

**The other seven.**

- **P2 4, the citation suffix.** The documents-show-the-advice check accepted anything in the
  brackets after a draft's quote. The suffix must be 5b's own: `[L007]`, or `[L007–L009]` for a
  quote across lines (the first and the last line id, joined by an en dash; the pattern is
  `- "(.*)" \[L\d{3}(?:–L\d{3})?\]`, built from the pipeline's line id). Which lines are cited is
  still not compared.
- **P2 6, the Idempotency-Key.** A header that is present with a value that is not a string,
  null included, is `400 bad_request`. The absent-key default applies only when the header is
  missing.
- **P2 7, a body JSON cannot parse.** On a string `json.loads` raises `JSONDecodeError` (a
  `ValueError`), a plain `ValueError` for an integer over the interpreter's digit limit, and
  `RecursionError` for a body nested too deep. Each is `400 bad_request`, in the dispatcher and
  in the review function.
- **P3 8, the order of the checks on the notes:** a string; not empty after the strip; encodable;
  then the length. Notes that are too long and cannot be encoded are `400 bad_request`.
- **P3 9, the test fake** refuses `status` and `ttl` without an alias, in a condition and in an
  update expression: both are DynamoDB reserved words. The full reserved-word list is a
  follow-up for the next change to `tests/conftest.py`.
- **P3 10, two descriptions.** The three `review_write_failed` log lines now carry the request
  id and the job id with the error's code, as the lookup line does. And at the status endpoint
  `expired` covers three cases, not two: a `RES#` item that is missing, one past its `ttl`, and
  one whose `ttl` is present but is not an integer (fail closed).

### After Codex re-check 1 on PR #24 (12 Dec 2026)

Codex's re-check at `81e5c15` found round 1's findings 3 to 10 resolved and 1 and 2 "changed":
each fix had closed its case and opened another. Three new findings, each introduced by a
round 1 fix: two P1 and one P2 ("Do not merge"). The rulings are the author's (Shina,
author/CSO), 12 Dec 2026. No file under `src/generate/pipeline/` or `ui-spa/` changes, no code
and no sentence is new, and `pipeline_version` stays as above.

**A stored form is judged by the path that made it (new P1 1).** Round 1 held a stored final
text to the rules for a typed edit. But the function stores what no clinician could send, so it
finalised valid documents and then refused to reopen them. The class: the check on load must
accept everything this function itself stores. For a stored final text, by its recorded action:

- `accepted_unchanged`: the accepted text is derived again from the current render, and the
  stored text must be it, to the letter. It is the rendered text, which may hold a character the
  model wrote that no typed edit may hold (a tab in a medicine), and may be longer than an edit
  may be.
- `edited`: the stored text is the canonical form the edit path stores: what was typed, without
  PART C's banner, with space at the end taken off and one final newline added by the server.
  So a text typed at the limit of 60,000 characters is stored as 60,001. The stored text less
  that newline is put through the edit path again, and what comes back must be the stored text.
- Both keep the required-block and PART C checks.

The other two places where a stored value is fed back as fresh input were looked at for the same
fault and have none: every row of a 5a edit, the unchanged ones too, goes through the typed
rules before it is stored; and the advice rules return their own output unchanged. Property
tests hold all three: whatever a POST stores, the next GET returns the POST's own view and the
next POST is judged on its merits.

- **Recorded, not in this pull request:** a character the model wrote that a typed edit
  refuses, inside a required block, means that document can be accepted or rejected but not
  edited; and a medicine that holds one cannot be kept in a 5a edit. Both were so at the base.
  They go with the next pull request's root class (a value the draft wrote).

*The next paragraph and its six points are replaced by "After Codex re-check 2 on PR #24: the
anchored-block design", below. They are kept as the record of what was built at `cfb55a0`. One
claim in them was false and is corrected where it stands.*

**Placement by search, not first fit (new P1 2).** The non-overlap rule means this: a document
qualifies when there is an *arrangement* — a qualifying place for every required block (its
lines; its ending if it must end) with no two places overlapping. PART C's pinned line on the
last line of PART C's advice section stays the one exemption. Round 1 gave each block its first
place in a fixed order, which is not the rule: it refused a text in which an arrangement exists
(advice that quotes PART C's medicines box, with the advice section moved above the real box).

- **The search** runs at render and in a final text alike. It is exact, and it was tested
  against the rule written out by brute force on three thousand small texts. First fit answers
  at once in an ordinary text. Otherwise the blocks that have a place clear of every other
  block's places are set aside, and the *e* that are left are settled in at most 2^e × e steps.
  *e* is 0 where no text reads as two blocks at once, and cannot pass the number of required
  blocks in a document (19 at most: six in PART A and one pointer for each of its thirteen
  headings).
- **Which arrangement the render keeps,** when there is more than one: the first in the order
  the blocks are located (decision rule 1 of round 1) — the medicines box at the earliest place
  that still leaves an arrangement for the rest, then the safety-net block likewise, then the
  others as the view lists them. It is the arrangement first fit found whenever first fit found
  one, so no block of any draft is located anywhere new. The lines kept for a block are the
  document's own lines at its place.
- **Which block a refusal names** when a final text has no arrangement: the first block, in the
  view's order, that has no place of its own — no qualifying place that is not inside a
  qualifying place of another required block. The sentence is true of it ("The {block} is
  missing or changed. Put it back exactly as it was, or press "Start this edit again"."):
  nowhere in the text does it stand as a block. Either its lines are not there, or they do not
  end as they must, or every place they stand is inside another block, and lines inside the
  medicines box are the box's text, lines inside typed advice are advice.
- **Why there is always such a block.** If every block had a place of its own, those places
  would be an arrangement: two of them could overlap only by one lying inside the other, and
  then the inner one would not be a place of its own. "Only by one lying inside the other" holds
  for any text made from blocks none of which ends with the lines another begins with, and that
  is true of every block this code renders (a test holds it for the fixture renders). For a
  set of blocks of which it were not true, the function still gives one answer: the first
  block, in the order located, that cannot be placed once those before it are.
  **Corrected at re-check 2: the claim "true of every block this code renders" was false.** The
  fixture renders did not show it, and no set of fixtures could: a model-written medicine can
  hold a line break, so the last lines of a medicines box can read as the first lines of the
  advice section (Codex built one from the invented multi-line medicine). The rule no longer
  rests on any such claim.
- **One answer changed its block, not its refusal.** With the real medicines box deleted and a
  quotation of it inside typed advice, round 1 named the advice section. The block with no place
  of its own is the medicines box, and that is what is named now.
- **The accepted residuals stay:** a copy inside a second, pasted copy of a block; and the
  imitation inside model-written prose, carried to the next pull request.

**TRIPWIRE (Shina, author/CSO, 12 Dec 2026).** This class has now come back twice: round 1's
P1 2 and P1 3, and re-check 1's P1 2. If a third review finds another way the locator places a
block wrongly, the answer is a design change — blocks anchored to their place in the rendered
text — and not another patch. **It fired at re-check 2, the same day; the design change is the
next section.**

**Only documents in `finals` (new P2 3).** A `finals` entry is allowed only under a document's
key, with a retained decision that is not a rejection. A step unit's key, a key that is no
unit, or a document with no decision at all closes the review (`409 not_reviewable`). A document
whose decision is no longer current is still dropped with its text and is not judged (round 1);
that is the one state the function itself can leave behind, when a deploy changes a render.

### After Codex re-check 2 on PR #24 (12 Dec 2026): the anchored-block design

Codex's re-check at `cfb55a0` found re-check 1's P1 1 resolved, and its P1 2 and P2 3
"changed". Three new findings: one P1 and two P2 ("Do not merge"). The rulings are the author's
(Shina, author/CSO), 12 Dec 2026, about 10:20 and 10:35.

**The tripwire fired.** New P1 1 is the third time the locator placed a block wrongly. Typed
advice quoted the pinned sentence on a line of its own, indented, before the real one. The
search took the quotation for PART C's pinned line. PART C could then not be accepted as
rendered (422), and a review saved by the head before reopened as `409 not_reviewable`. The
answer is the design change the tripwire committed to, not a better search.

**A. The code that lays a document out says where it put each protected block. At render no
block is searched for.**

- 8a and PART C's assembly each have a side function that returns the document and, beside it,
  the line span of each protected block, recorded while the lines are built:
  `assemble.clinical_with_spans` and `render.part_c_with_spans`. A span is
  `{"block", "start", "end"}`: 0-based lines of the document, end exclusive, in the document's
  order. A "Held back" pointer also carries its heading.
  - PART A: the identifiers line, the LANGUAGE line, the contradictions block, the
    RESUSCITATION STATUS box, the medicines box, the safety-net block, and each pointer.
  - PART B: the "Re:" line, the contradictions block, the RESUSCITATION STATUS box where B
    shows it, the medicines box, the safety-net block, the sign-off, and each pointer.
  - PART C (the text below the banner): the translation header, the medicines box and the
    advice section, each from its heading to the last line of its box.
- **One layout each.** `assemble_clinical` and `build_clinical` return the side function's
  output without the spans; `assemble_part_c` returns the side function's text. There are not
  two copies of either layout. So 8a's step output, the trace's 8a item, 8b's whole comparison
  of 8a, the replay tools and the scorer's call are what they were, key for key and byte for
  byte. Only the review function calls the two side functions.
- **The review checks each reported place; it does not look for another.** At each span the
  document's lines must be the block's lines (space at the end of a line ignored, as a step-7
  box section may carry some; the pointer pair to the letter). The layout must report exactly
  the blocks the review derives, each once. The medicines box and the safety-net block must end
  there. No two spans may overlap. Anything else is `block_not_found`, which is
  `rerender_mismatch` on a draft. The lines kept for a block are the document's own.
- **The pinned line is the last line of PART C's advice section**: derived from the section's
  span, never found by itself. That line must be the pinned sentence.
- **"Held back" pointers.** The headings 8a reports, in the order printed, must be the headings
  derived from step 6's `section_held_back` checks (`held_pointers`). A pointer 8a fails to
  print closes the review (round 1, item 2), and so does one it prints that was not derived.
  The count of pointer lines read from the text is gone: a line of that text can only be 8a's
  pointer, part of the medicines box or of the advice (those are protected whole), or model
  prose, and 8a refuses that sentence in prose (`resus_text_outside`).
- **The step units' line ranges inside PART A** (what the SPA shows 5a and 5b at) are the
  anchored blocks' places. They were found by a search for exactly one copy (`_block`); the
  place now comes from 8a.
- **One count is kept, and it only refuses** (the author's ruling of 12 Dec 2026, about 12:45).
  A step unit's lines must stand exactly once in PART A, matched to the letter as `_block`
  matched them, or the render closes (`block_not_found`; `rerender_mismatch` on a draft). The
  count chooses no place. Why: model prose in PART A can hold the medicines block to the
  letter, label and all. Without the count such a draft opens, as it did for one push
  (`716f5c1`); the author had accepted that at about 11:50 and withdrew it. If the clinician
  then edits 5a, the real box is rendered again from the decision and the copy in the prose
  stays as generated, so the summary the clinician signs would show two medicines boxes, one
  of them stale. This pull request makes no draft reviewable that the base refused. On 596
  invented renders the answer is the same as at `cfb55a0` in every one. (A second copy of the
  advice block cannot reach the count: a second "SAFETY NET:" heading is refused earlier, as
  `advice_not_readable`.)

**This is a change to the pipeline** (CLAUDE.md (h): a file under `src/generate/pipeline/`
changes).

- `pipeline_version` moves, from
  `430990138f9ab7e3c10c83a910fef7d97e5f174384ef42ce57f22da37f1a4195` to
  `a1355c09e7a57a01095e818f715d9802b3ac7852172f9c7fbbf18eef0733fb5f`, because the bytes of
  `assemble.py` and `render.py` change. No step prompt and no part of the facts schema changes.
- **No character of any document changes.** The lines are built and joined by the same
  expressions; a span is counted beside them. It was shown on every input the focused tests
  render, at `cfb55a0` and at the new head (a hash of each input and each output of 8a and of
  PART C's assembly), and the pull request's body gives the offline check on the saved m0.2
  batch.
- None of the six scorer files changes, and none of the R1 tooling. `evals/score_patient.py`
  calls `render.assemble_part_c`, whose return value is unchanged. The R1 tooling imports
  neither file; the `pipeline_version` it would read moves.
- The WS7 baseline is not yet frozen (the author's statement, 12 Dec 2026). A baseline frozen
  after this change is keyed by the new value.
- It needs a hazard-log re-assessment entry before it goes live at W11, as the review gate
  already does. The hazard-log and safety case decisions are the CSO's.

**B. A final text keeps the rendered order.**

- Each protected block must stand in the final text to the letter, at or after the line where
  the block rendered before it ends: in the rendered order, with no overlap. The medicines box
  and the safety-net block must also end (a blank line or the end of the text). Free text may
  stand before, between and after the blocks.
- The pinned line is not placed by itself. It is the advice section's last line: where the
  section stands to the letter, the line is in it.
- **How it is decided: each block takes the earliest place after the one before it.** That is
  exact. Whether a place qualifies depends on the text alone, never on where another block was
  put. Take any ordered arrangement that exists: the earliest place for the first block ends no
  later than that arrangement's does, so the arrangement's place for the second block is still
  free, and so on down the order. One pass per block; nothing is searched, and nothing in the
  cost is exponential. It is tested against a brute-force oracle that holds "the pinned line is
  the last line of the section" as a condition of its own, on texts where the pinned sentence
  is scattered like any other line. (Re-check 2's note on the old oracle: it derived the pin
  from the section, which hid the fault.)
- **Which block a refusal names**, in two steps:
  1. the first block, in the rendered order, that has no place of its own: no place where its
     lines stand to the letter, ending as they must, that is not inside such a place of another
     required block. The sentence is true of it ("The {block} is missing or changed. Put it back
     exactly as it was, or press "Start this edit again"."): nowhere in the text does it stand
     as a block. This is `cfb55a0`'s accepted rule.
  2. only if every block has a place of its own: the first block, in the rendered order, that
     cannot be placed after the ones before it. The block is there, but not where it was: it
     was moved above a block it was rendered below, or it shares lines with the block before
     it. Putting it back as it was is what the text needs. The CSO accepts today's sentence for
     a moved block for now; the word "moved" is carried to PR B's wording review. (**In PR B2**,
     14 Dec 2026, S9 says that the block is not where it was, and names the one that moved; and S10
     tells a missing blank line apart in step 1. Both only in a review where neither step unit was
     ever changed. In any other these two steps stand as they are: ruling D.)
  - `pinned_line` is named in place of the advice section when the section stands nowhere whole
    and its other lines do: only its last line differs. (Corrected after re-check 3, below: the
    other lines must stand at a place of their own. As first written, a copy of them inside the
    medicines box counted.)
  - The ruling at 10:20 named only step 2. The plan showed that step 2 alone names the wrong
    block where a copy of an earlier block stands inside a later one (PART B's "Re:" line typed
    over, with a copy typed as advice: it named the medicines box, which was intact). The author
    ruled the two steps at 10:35.
- **Moving a protected block out of its rendered order is refused.** `cfb55a0` accepted PART C
  with the advice section moved above the medicines box.
- **Known behaviour, carried to PR B** (the author, 12 Dec 2026). A block moved down names the
  first block it was moved past, not itself: the identifiers line moved to the end of PART A
  names the LANGUAGE line. A block moved up names itself. Nothing is saved either way. PR B
  adds "moved" and fixes the named block in the same change, because the sentence would be
  wrong otherwise. Candidate rule: name the blocks outside the longest run that is still in the
  rendered order. (**PR B2** builds that rule, with one block named and its two neighbours, for a
  review where neither step unit was ever changed. In any other this behaviour stands, as a known
  issue: ruling D.)
- **Named differently from `cfb55a0`**, besides a moved block: PART C's pinned line alone moved
  out of its section names `pinned_line` (it named the section); PART C's whole advice section
  deleted names the section (it named `pinned_line`); and of two missing blocks the first in
  the rendered order is named, so a pointer rendered before the other block is named first.

**The version boundary.** A decision stored by an earlier head whose final text has protected
blocks in another order closes the review on load (`409 not_reviewable`), as every stored text
the rules refuse does. Nothing is live before W11, so no clinician holds such a review.

**C. No claim about fused pairs is left (new P2 2).** Re-check 1's section said that no block
this code renders ends with the lines another begins with. That was false, and it is corrected
where it stands, above. The ordered rule needs no such claim: a medicines box whose last lines
read as the first lines of the advice section is accepted when the two stand apart, in order,
and refused when one run of lines is made to serve as both. A test holds both halves.

**D. A final text needs a well-formed document decision (new P2 3).** Before anything is
dropped, each key of `finals` must be a document's, and the decision under it must be a decision
as this function stores one: an object of exactly `seq` (a whole number from 1; after re-check 3,
below, from 1 to 99 and equal to the document's counter), `action` (one the record knows),
`bound` (a sha256) and `steps` (the two step hashes). Null, an empty object, a
string, a field missing, a field more: the review closes (`409 not_reviewable`). A well-formed
decision whose hashes are behind is still dropped with its text and is not judged (round 1).

**E. Not in this pull request: the edit-accounting timeout.** Codex measured that a line-dense
valid edit of 38,000 characters or more takes the review function past its 10 seconds, in
`changed_document`'s `SequenceMatcher`. The code is the same at the base. It is its own small
pull request before W11, and it goes on the W11 live checks.

**Removed with the search:** `arrange` (with its inner `_can_place`), `_disjoint`, `_rides`,
`fused_blocks`, `location_order`, `_share_lines`, `_overlaps`, `locate`, `Located`, `has_lines`,
`has_block` and `_block`. `occurrences` is kept, reduced to exact matching: it lists where a
block's lines stand in a final text, for the naming rule's first step, and chooses nothing.

**Change control.** Clinical behaviour: yes (the review gate). Pipeline change: yes, with no
document text changed. It bears on the hazards the protected blocks are controls for: HAZ-04,
HAZ-01 and HAZ-03 (the safety-net block and the pinned line), HAZ-02 (the pointer), HAZ-06 and
HAZ-09 (the medicines box, the contradictions block), HAZ-12 (the LANGUAGE line and the
translation header), HAZ-15 (the identifiers line and the "Re:" line), HAZ-17 (PART C) and
HAZ-24.

### After Codex re-check 3 on PR #24 (12 Dec 2026)

Codex re-checked the pull request at `1218ca6` and replied "Do not merge". Of re-check 2's
findings it found the tripwire (new P1 1) resolved, the fused pair (new P2 2) resolved, and the
malformed document decision (new P2 3) changed: an impossible sequence number still passed.
It raised three findings. The author (CSO) ruled each of them, as its class, on 12 Dec 2026 at
about 14:55. While those rulings were built, Claude Code found one case the first rule did not
cover, and the two audits the rulings asked for found four older places. It stopped before the
push. The author ruled all five at about 15:55 (decisions 1 to 5, below).

**1. A refusal named an unchanged pinned sentence (P1, blocking under merge rule (f)).**

- The case. A medicine's frequency holds the line "Advice and getting help". There is no
  advice, so PART C's advice section is that heading and the pinned line. The clinician deletes
  only the real heading. The refusal named `pinned_line`, and the SPA said that the standard
  seek-help line was missing or changed. The line stood, unchanged, at the end of the
  document. The base, `81e5c15` and `cfb55a0` named the advice section. Nothing was written or
  released either way.
- The class. The `pinned_line` clause of `missing_block` counted a place of the advice
  section's other lines (every line but its last) wherever they stood, inside another protected
  block included. Step 1 of the naming rule already refuses that kind of place.
- The rule at about 14:55: the section's other lines must stand at a place that is not inside
  a place where another required block stands, which is step 1's test.
- **Decision 1 (about 15:55): the rule now.** "Not inside" left the medicine of re-check 2's
  new P2 2, whose last lines read as the advice section's first lines. There the section's
  other lines stand on the last lines of the medicines box and the blank line under it: a
  place that shares lines with the box and is not inside it. With only the real heading
  deleted, `pinned_line` was still named. So: **`pinned_line` is named only when the advice
  section is the block to name, stands nowhere whole, and its other lines stand at a place
  that shares no line with any place where another required block stands.** Otherwise the
  advice section is named. Naming the whole section is never untrue, so the stricter check
  can only fall back to the true name. Step 1 keeps "not inside", unchanged.
- The edge of the rule. Free text is not a place where another required block stands, and
  touching a block is not sharing a line with it. A heading parted from its pinned line by a
  typed line still names `pinned_line`.
- The test oracle repeated the code's assumption. Its pinned rule is written again from the
  ruling, on the text itself, without the code's helpers. The random test counts the class.
- On the 594 texts of the earlier comparison (582 damaged, 12 as rendered) the block named is
  the same at `1218ca6` and at this head in every one. On 357 more texts, made the same way
  from three renders whose medicine holds the section's other lines, acceptance is the same in
  every one and the block named differs in 6, all from `pinned_line` to the advice section:
  the real heading changed or deleted (4; `cfb55a0` named the section) and the whole section
  deleted (2; the section is named, as in every other render since the anchored-block design).
  On 119 more, from the render with decision 1's medicine, it differs in 3, of the same two
  classes (2 and 1).

**2. A stored decision numbered 100 passed on load (P2).**

- The case. A stored PART A decision with `seq` 100 and its counter at 100 was read back, and
  the review went on to finalisation. The writer stops at `REC.MAX_SEQ`, 99: `_post` answers
  `review_limit`, and `review_record.sort_key` refuses the key. It needs a malformed stored
  state; no request makes one.
- **The class: what the reader accepts must be exactly what the writer can store.** Held on
  every load:
  - the counters (`seqs`): each key a unit, each value a whole number from 1 to 99 by exact
    type (not `true`, not `1.0`). Before anything is dropped, because a counter never is;
  - a decision's number is its unit's counter. One write sets both, and a decision is only
    ever replaced by the next or dropped;
  - a decision is an object of exactly `seq`, `action` and `bound`, and for a document its
    `steps` as well.
- When. A decision that a final text is stored under is held before anything is dropped,
  current or stale. Every decision that is kept and has no text (a step unit's, a rejected
  document's) is held after. A stale decision with no text is dropped and not judged, as
  before (round 1's ruling): it is not accepted. Its counter is held.
- A refusal closes the review: `409 not_reviewable` on every route, before and after the flip.
- The new checks refuse nothing this function stores: a long real review is read back after
  every write, and one earlier test that had stored a counter ahead of its decision now moves
  both.
- **Decision 4 (about 15:55): `finalised_at`.** It was not checked at all: any stored value
  that was not empty made the view say the review was finalised, with `can_release` for each
  decided document, while the audit row was still a draft. Now it is null, or exactly what the
  flip writes: a string that reads as a UTC time and is that time's own `isoformat`. A value
  that is not null also needs the flip's conditions (both step units decided and not rejected,
  all three documents decided, one of them not rejected), judged on the decisions as stored,
  before anything is dropped. So a decision that a later deploy puts out of date does not close
  a review that was finalised properly. The writer and the load ask one function for those
  conditions. No finalised review this function stores is refused.
  - Not checked, and why: that `finalised_at` and the audit row's `draft` agree. The two rows
    are read one after the other, so a review that another request finalises between the two
    reads would be refused.
- **Decision 5 (about 15:55): the state's own keys, and an edit that is the draft.** The stored
  state has exactly its seven keys. A stored 5a edit, or stored advice, that is the draft
  closes the review: the writer stores null for an edit that changes nothing (and records the
  unit as accepted unchanged; it does not refuse the edit). The load asks the writer's own
  comparison.

**3. The pointer self-check did not hold the physical order (P3).**

- `_anchored` held the headings of the "Held back" pointers to the derived order in the
  report. Two pointers that stood the other way round in the document, each reported at its
  true place in the derived order, passed. No 8a layout does that; it was a gap in the
  self-check.
- Now the pointers' reported places must also rise in the derived order. The pointers are the
  only blocks with a derived order: every other block is one of a kind, and its place in the
  order is taken from where the layout reports it.

**Recorded and not fixed (the author, about 15:55: decisions 2 and 3).** The author asked for a
list of every search of a final text or a render, and a table of what the writer stores against
what the reader checks. Both are in the pull request's body.

- **Decision 2, under the residual of 4 Dec 2026: a block that stands only inside a second,
  pasted copy of another block.** The ordered pass gives each block the earliest place after
  the one before it, and a second copy of a block is free text. Example: typed advice quotes
  PART C's medicines box; PART C is then sent with the real box deleted and the advice section
  pasted twice. The box takes the place inside the first copy of the section, the section takes
  the second copy, and the text is accepted. Every line of the box is in it. It passed at
  `cfb55a0` too, and the base accepted more (the box deleted and the section once). It is not
  refused, because refusing it would let a chance copy close a document as rendered: a block
  whose real place happens to lie inside lines that read as another block would have no place
  to take.
- **Decision 3, to the edit-accounting pull request: `changed_document` reads a section label
  inside a protected block as the start of that section.** With a medicine that holds the line
  "Advice and getting help", a line typed under the medicines box is recorded as a change to
  `safety_net`. The same at the base. It touches the audit summary's fixed words only; nothing
  is shown or released. That pull request rewrites the same function.

**No pipeline change.** No file under `src/generate/pipeline/` changes in this round, so
`pipeline_version` stays `a1355c09e7a57a01095e818f715d9802b3ac7852172f9c7fbbf18eef0733fb5f`.

**Change control.** Clinical behaviour: yes (the review gate), as before. P1 and decision 1
change only which fixed word a refusal carries. P2, P3 and decisions 4 and 5 only close a
review that was open before.

### After Codex re-check 4 on PR #24 (12 Dec 2026)

Codex re-checked the pull request at `c9aeb03` and replied "Needs the listed fixes". It found
re-check 3's three findings resolved and no finding that blocks the merge, and no false 409 for
any state the writer produces. It raised four P2 and one P3. Each needs stored state that no
request can produce, and each behaves the same at the base and at `1218ca6`. Together they
showed that "what the reader accepts is exactly what the writer can store" was too strong: the
reader checked fields and some pairs, not every relation the writer keeps. The author (CSO)
ruled on 12 Dec 2026 at about 17:15: fix all five as one class, then close the class.

**The class.** The stored state as a whole must be one the writer's history can produce, not
just a set of well-formed fields. The invariants below were derived from the write paths
(`_post`, `_decide_step`, `_decide_document`, a reset in `drop_stale`, the flip). **The reader
holds the stored state to the invariants in this table**, on every load, before anything is
dropped where that matters. A state that breaks one closes the review: `409 not_reviewable` on
every route.

| Invariant | The write that keeps it | The reader's check |
|---|---|---|
| The version is the whole number 1 (finding 5: `true` and `1.0` passed) | `_empty_review` | Exact type, then the value |
| The state and its revision are stored together, and a stored revision is at least 1 | One update sets both; the first revision is 1 | On load, before the state is read |
| The counters add up to the revision (finding 3) | Every write raises one counter and the revision; a reset keeps the counters | `hold_counters` |
| A counter for a document means a counter for both step units | A document is decided only when both step units are (`unit_order`); a counter is never removed | `hold_counters` |
| A stored 5a edit means a 5a counter; stored advice means a 5b counter (finding 4) | The write that stores an edit is a decision on that unit | `hold_counters` |
| *(PR B2; re-check 5)* A stored 5a edit or stored advice whose unit's stored decision is a rejection means that unit's counter is at least 2 | `_decide_step`: an edit is a decision of its own, so the rejection came after it | `hold_counters`, before the drop, for a current and a stale rejection |
| *(PR B2; re-check 5)* A counter for a document means the same of each step unit whose stored decision is a rejection | `_decide_document` refuses while either step unit is undecided or rejected (`unit_order`), so that unit had a decision that was not a rejection before this one | `hold_counters`, the same |
| A decision's number is its unit's counter, and it has exactly its unit's fields | One write sets the decision and the counter | `as_stored`: under a final text, before the drop; every decision kept; all five when the review says it is finalised |
| `finalised_at` is not null exactly when all five units hold a decision as stored and the flip's conditions hold of them (findings 1 and 2) | The flip sets it in the write that makes them true; nothing is written after | `hold_finalised`, both directions, on the decisions as stored. Their hashes may have gone stale |
| A final text stands only under a document's decision that is not a rejection | A rejection takes the text away in the same write | `hold_final_keys`, before the drop, for a current and a stale rejection |
| *(PR B2; re-check 5; the author's ruling 4 of 14 Dec 2026)* A document's decision that is not a rejection has its final text, current or stale | `_decide_document` stores the two in one write; `drop_stale` takes both away together | `hold_final_keys`, before the drop |
| A decision that is kept and is not a rejection has its final text, and the text is what its action stores | `_decide_document` | `hold_retained`, `stored_final` |
| A kept step decision's action is the one its content would be given; a stored edit is not the draft | `_decide_step` | `hold_retained`; `is_draft_5a`, `is_draft_advice` |

- **Not checked, because it needs another row** (as decided for `finalised_at` against the
  draft flag): that the audit row says reviewed when the state says finalised, and that its
  `reviewed_at` is `finalised_at`; that the `REV#` items a counter stands for exist. The audit
  row is read separately from the results row.
- The historical `steps` of an unchanged acceptance or rejection may legitimately differ
  after a step change. The 15 Dec amendment to §6 requires a current 5a hash for approval of B.
- **Unchanged, by ruling:** a stale decision with no final text is dropped and not judged,
  unless the review says it is finalised. **Narrowed in PR B2** (the author's ruling 4 of 14 Dec
  2026): that now holds of a step unit's decision and of a rejected document's. A document's stale
  decision that is *not* a rejection and has no final text closes the review, in progress or
  finalised. It refuses nothing the writer stores: the decision and its text are stored in one write
  and dropped together.
- **Finding 1** was a placeholder: with PART A and PART B accepted, a stored time and
  `units.part_c = true` read as a finalised review with A and B releasable. A placeholder is
  no decision as stored, so it never satisfies the flip now. The case that must keep working
  does: a properly finalised review whose decisions a later render put out of date reopens.
- **Finding 2** was the converse: a finalised review with its time taken out was read, and with
  the audit row a draft it could be finalised again.
- **Two invariants no finding named** came out of the audit: the order of the counters, and a
  final text under a stale rejection. The second is held before the drop, which made the same
  test on a kept rejection unreachable; that test is removed from `hold_retained`.
- **No check refuses a state the writer produces.** Two property tests check every invariant
  after every write of a real review and read each state back: 21 decisions ending in the flip,
  and the way to the 99th decision of one unit and past it.

**The pinned line, where typed advice quotes the whole medicines box (accepted).** Codex's
answer to a question the author asked: there, changing, deleting or moving only the pinned line
now names `safety_net`, where `1218ca6` named `pinned_line`. The section's other lines hold the
quoted box, so their place shares lines with a place where the medicines box stands. The
sentence stays true, because the advice section has changed. It follows decision 1.

**The class is closed with Codex** (the author, about 17:15). From re-check 5 on, a finding that
needs stored state no request can produce, and that falls outside merge rules (a) to (g), is
recorded and not fixed, unless the code does not do what was decided. (Re-check 5 raised three.
The author put exactly those three in PR B2: the rows marked above. The rule stands.)

**No pipeline change.** `pipeline_version` stays
`a1355c09e7a57a01095e818f715d9802b3ac7852172f9c7fbbf18eef0733fb5f`.

## PR B: a value the draft wrote (13 Dec 2026)

`task/w10-review-notes`, from `feat/agentic-pipeline` at `90ad457` (the merge of PR #24). The
review function and the SPA. No file under `src/generate/pipeline/` changes.

**The finding and the class.** PR #23, Codex round 1, P1 2, as the author ruled it on 10 Dec
2026: a pipeline note's text inside a model-written 5a value prints twice, and a parenthesised
note survives confirmation into PART C's final text. PR #24 carried three more items into the
same class: a value the model wrote with a line break; a character the model wrote that a typed
edit refuses; and an imitation of a required block inside model-written prose. The class is
one: **the model writes values and prose, and a value it wrote can hold what no clinician could
have typed into the same box.** Until this pull request such a value could be confirmed as
written and reach PART A, B and C.

Shina (author/CSO) ruled the rules R1 to R6 and every clinician-facing sentence (S1 to S8) on
13 Dec 2026, before any code, and split the owed work into two pull requests. He ruled nine
more items on the plan the same day (about 15:50). Codex found P1 2. Cowork drafted the rules
and the wording.

### The rules

- **R1. One function.** A value the draft wrote can be confirmed as written only if the
  clinician could have typed it. `review_render.typed_faults` decides both: a typed 5a field
  (`_text_field`), typed advice (`clean_advice`), a field of a generated entry
  (`not_typable_fields`, which calls `_text_field`) and the draft's advice (`advice_faults`) are
  the same call. It answers with fixed words: `not_text`, `too_long`, `tab`, `line_break`,
  `other_control`, `bracket_or_brace`, `flag_wording`, `not_encodable`. The check gained one
  thing: the flag wording (R3).
- **R2. Every text field of every generated 5a entry, and the draft's advice.**
  - A 5a entry that fails carries a review mark, `not_typable`. It is the review's own mark,
    not one 8a or 8b print, so `entry_marks` does not give it: `generated_5a` adds it. It is
    unresolved, so the accept path refuses it (`marks_unresolved`), and it is never confirmed:
    the entry is changed or removed. The view names the fields that hold it
    (`not_typable_fields`, field names only).
  - The check is made on the value **as the draft wrote it**, before anything is stripped:
    PART C prints a dose as written, so a tab or a line break at its end is in the document.
  - *Ruling 9.* The view gives each held field's value as the draft wrote it, unstripped. A
    held entry sent back with values that pass the typed check is recorded as edited, even
    where they are the held values with their ends stripped: the value as written fails the
    check, so a value that passes it is a change. The edit summary (`changed_5a`) names the
    held fields, and `stored_5a` reads such an edit back. Without this, the same text typed
    again was read as unchanged, and the entry could only have been removed and added by hand.
  - Sent back as the view gives it, a held entry is refused by the typed check on its held
    field: 422 `edit_invalid` with the entry and the field (S4), as at the base.
  - The draft's advice that fails cannot be accepted: 409 `advice_not_typable` (the editor
    stays). It is edited or rejected. The view says so before the button is pressed
    (`can_confirm`).
  - **Stored decisions.** A stored acceptance that these rules refuse closes the review
    (`not_reviewable`), as any decision the rules in force refuse. The mark changes 5a's
    content hash for any generation with such an entry, so a review in progress across the
    deploy loses its 5a decision and every decision bound to it; and a *finalised* review is
    judged before anything is dropped (ruling 5; "After Codex round 1 on PR #24", above). The
    branch is not live.
  - *Ruling 6.* Every hash of stored content on the load is taken where a failure closes the
    review. A stored value UTF-8 cannot encode gives 409 `not_reviewable`. It gave 500
    `review_error` on every request.
- **R3. The flag wording is one list**, `review_render.FLAG_WORDING`, outside the pipeline
  package and built from the pipeline's own constants (imported, never edited). Twenty-one
  entries:
  - `render.py`: `NOTE_CONFLICT`, `NOTE_INFERRED`, `NOTE_UNVERIFIED`, `NOTE_FAILSAFE`,
    `NOTE_STATUS_DISAGREES` and the two bracketed `STATUS_LINES`;
  - `assemble.py`: `INFERRED_MARK`, `STATUS_INCONSISTENT`, `UNVERIFIED_MARK`, `FAILSAFE_MARK`,
    `NOT_EXTRACTED`, `NOTE_CONFLICT`, `NOTE_INFERRED`, `NOTE_STATUS_DISAGREES`,
    `C_UNVERIFIED_NOTE` and the banner's opening (the text before its first placeholder);
  - taken in on the plan (ruling 4): `MED_STATUS`'s `not_documented` and
    `referenced_not_listed` lines, `route.FLAGGED_NOT_QUOTED` and `compose.HELD_MARK`.

  Matching: **letters and digits only.** Each note has its outer bracket or parenthesis
  removed; the value and the note are both put in one form (`match_form`), which keeps the
  characters for which `str.isalnum()` is true after NFKC and casefold, in order; the value
  holds the note when the note's form is a substring of the value's form. The match ignores
  every other character, inside a word or between words: a space, a punctuation mark, a dash,
  a control character, a format character. Not every symbol: one that the two steps turn into
  letters or digits is kept as those ("After Codex round 1 on PR #25", its follow-on rulings
  and "After Codex re-check 1", below; corrected in PR B2, where casefold was left out).
  **The list holds no text that a released
  PART C must keep.** It is held against values and against PART C's final text only, never
  against PART A or PART B. Every other wording constant of the two files is a written
  exclusion with its reason (`FLAG_WORDING_EXCLUDED`): the required-block texts of A and B,
  the translation header, titles and labels, wording for the patient or the GP, and "Not
  documented".
  - **The drift test** (`tests/test_review_values.py`). Every module-level string of
    `render.py` and `assemble.py`, by itself, as a key or a value inside a tuple, a list, a
    set or a dict, or imported by name, must be a constant the list was built from, to the
    letter, or be written down in `FLAG_WORDING_EXCLUDED` by its place and its exact value, a
    table's members one by one. There is no filter on spaces or length, and no exclusion by
    rule (so it stands after Codex re-check 1 on PR #25; until Codex round 1 a string without
    a space was not looked at, and until re-check 1 one rule passed every lower-case
    identifier and a table was excluded whole). A new string, a new member of a table or a
    changed value fails until someone classifies it. *Outside the test, and recorded:* a note
    written inline in a function body; a compiled pattern; a docstring.
- **R4. PART C's final text** holds no square bracket and none of the flag wording, accepted or
  typed. Same code, `clinician_note_in_part_c`; its sentence is S7. It is checked for square
  brackets only, in any width (the NFKC form); a single brace stays allowed in a document, as
  before (the document rule is double braces).
- **R5. The control characters of a document edit**, as amended on the plan (rulings 1, 2 and
  7). A line break, always. A tab, anywhere. Any other control character only if the draft of
  that document already holds that character: the text the clinician was shown to edit
  (`generated_body` of the current render). The test is per character, not per place. So a
  character the model wrote can be kept, and one that was typed or pasted is refused, which
  keeps S8 true. *Read from the code:* no step restricts characters and the dispatcher only
  strips the ends of the notes. The resuscitation box quotes an uncited note line through
  `validate.normalise`, which keeps code points 0x00 to 0x08, 0x0E to 0x1B and 0x7F; 5b's
  quotes and step 2's values keep the same set; 5a's values and the prose of steps 6 and 7 can
  hold any character.
- **R6. The medicines box and the safety-net block stand exactly once in every document** at
  render, as PART A's two step units did (`_stands_once`; the ruling of 12 Dec 2026). The
  lines held: in PART B, `MEDICATIONS:` and `meds_box_b`, and `SAFETY NET:` and 5b's `part_ab`;
  in PART C, the medicines heading and `render.medicines_box`, and the advice heading and 5b's
  `part_c`. A draft whose model prose copies either block, in A, B or C, is closed at load.
  The render's `block_not_found` reaches the caller as 409 `rerender_mismatch`, with the
  sentence of every draft that cannot be reviewed.
  - *Ruling 3.* A copy counts only where it stands outside the other of the two blocks. A copy
    of PART C's advice section inside a medicine the model wrote with line breaks is the
    box's text, and R2 marks that entry, so no decided document can hold the copy. A
    quotation of PART C's medicines box inside typed advice is the advice's text. Both cases
    of 12 Dec 2026 stay open.
  - *In PART A the exclusion opens no draft the base closed.* The ruling expected one: a 5a
    value with a line break that copies PART A's safety-net block inside the box. Read from
    the code and held by a test: that copy gives PART A two `SAFETY NET:` headings, which the
    review still refuses (`advice_not_readable`), and which the worker's own check refuses
    before any review (`gate_cannot_read_a`). So the case does not arise.
  - Other blocks are fixed for a generation: a copy of one stays the accepted residual of
    4 Dec 2026.

### The sentences, by key (`ui-spa/src/review/messages.json`)

| | Key | Where |
|---|---|---|
| S1 | `medicines.marks.not_typable` | the mark's reason, on the entry, with `{fields}` |
| S2 | `medicines.marked_entry_not_typable` | in place of `marked_entry` on such an entry; no confirm tick |
| S3 | `review.marks_unresolved_not_typable` (`one`, `all`, `some`, `them`) | 409 `marks_unresolved` when a named entry has the mark; unchanged otherwise |
| S4 | `review.edit_invalid.entry_field`, `medicines.hint_fields` | 422 `edit_invalid` with an entry and a field; the editor's hint |
| S5 | `review.edit_invalid.advice`, `advice.hint` (its first two sentences) | 422 `edit_invalid` for the advice; the hint |
| S6 | `advice.cannot_confirm`, `review.by_status.409.advice_not_typable` | on the advice unit; the new refusal |
| S7 | `review.by_status.422.clinician_note_in_part_c` | PART C's final text |
| S8 | `review.edit_invalid.text` | 422 `edit_invalid` for a document |
| | `medicines.entry_named` (`{name} (entry {n})`, ruled after Codex round 1) | each entry a refusal lists |

S1 and S6 are the texts as widened on the plan ("another hidden character"). pytest holds each
sentence to the letter (`tests/test_review_messages.py`), and holds what S1 and S6 list to the
fixed words of `typed_faults`.

### The view and the screen

- Each 5a entry gains `not_typable_fields`; `select_safety_net` gains `can_confirm`. The SPA
  reads a view only if the fields are ones it has a label for and are named exactly when the
  mark is there.
- An entry with the mark shows S2, S1 among its reasons, and no confirm tick.
- **The editor never sends a value the clinician did not see.** A text box drops a line break
  from what it shows while the state behind it keeps it. Each control character in a box is
  drawn as its Unicode control picture (␉ for a tab, ␤ for a line break), one for one, and a
  picture in a box reads back as its character (`hidden.ts`). No words are added. The advice
  box does the same for every control character but the line break, so that S6's "Change it
  with Edit advice" can be done. The cost: a control picture typed into one of these boxes is
  read as its character.
- A held field is compared to the letter when the screen chooses between an accept and an
  edit, so the same text without the tab at its end is sent as an edit (ruling 9).
- A value that holds a control character is never emptied, trimmed or normalised by the
  screen: it is sent exactly, and a list or advice in which one was typed is sent as an edit
  ("After Codex round 1 on PR #25", below).
- A refusal that lists entries names each one `{name} (entry {n})` (`medicines.entry_named`).
- Such a refusal describes the list as it was sent, and is cleared as soon as the medicines
  list on the screen changes ("After Codex re-check 1 on PR #25", below).
- The advice unit shows S6 when the view says so. Confirm advice is not disabled; its refusal
  is the same sentence, shown once.

### Recorded, not fixed

- U+0085, U+2028 and U+2029 are not control characters to the check, so it passes them. The
  gate splits lines on the line feed only, so they cannot imitate a block for the gate; a text
  viewer may still break a line there.
- A document edit may keep a tab anywhere, and any other control character only if the draft
  of that document holds that character; such a character may then be kept, deleted, moved or
  repeated anywhere in that document's text (R5 is per character, not per place). The
  clinician cannot see it in the document editor: the medicines and advice boxes draw a
  control character as its picture, and the document editor does not.
- **What the flag-wording match does not see, as one class** (the author's ruling 4 on Codex
  re-check 1, widening the residual of 18:15). The match keeps the characters for which
  `str.isalnum()` is true after NFKC and casefold. So a character that it keeps, inserted
  into a note's wording or put in place of its letters, hides the note:
  - look-alike letters of other scripts (Cyrillic, Greek);
  - a digit for a letter;
  - letters that look like a dash (U+30FC, U+4E00);
  - a Latin letter with an accent;
  - blank letters: the Hangul fillers U+115F, U+1160, U+3164, U+FFA0;
  - symbols NFKC expands into letters ("™" becomes "TM");
  - the two marks that only casefold makes letters of: U+0345, a combining mark that becomes a
    Greek iota, and U+037A, which NFKC turns into a space and U+0345 (PR B2; Codex re-check 2
    on PR #25).

  Codex showed two of them recorded, finalised and reopened with PART C releasable ("source
  not verified ™ check the notes"; U+1160 inserted). Closing the class needs Unicode's
  confusable-skeleton data (UTS #39), for later. Tests pin each kind as it stands.
- The cost of that match: a text that repeats a note's words in order, with only characters
  the match does not keep between them, is the note, and so is one in which that
  sequence starts or ends inside a longer word ("footnotes disagree: confirm"). It is refused
  in a value and in PART C's final text. S4, S5 and S7 stay true of the refusal.

### Measurement

For a counts-only replay over a saved batch's step outputs (Cowork writes it; the author runs
it; it runs no scorer, and CLAUDE.md (h)'s "the renderer" is R1's `render_patient.py`): pure
functions of `review_render` that take step outputs only. `generated_5a`, `not_typable_fields`,
`typed_faults` and `flag_wording_in` for (a) entries that get the mark, by trigger and field;
`generated_advice` and `advice_faults` for (b) advice that cannot be confirmed;
`block_copies` for (c) generations R6 closes, by document and block; `draft_controls` for (d)
documents whose draft holds a control character other than the tab and the line break.

### After Codex round 1 on PR #25 (13 Dec 2026)

Codex reviewed the head at `9abdca6` and said "Do not merge": three P1, one P2, one P3. Cowork
checked each against the code and all five held. Shina (author/CSO) ruled all five the same
day at about 17:30.

**P1 1. A visible control picture could delete a dose.** The screen copies Python's strip to
decide what is empty and what has changed, and that strip removes a tab and a line break from
the ends of a value. So "␉" alone in the dose box was sent as no dose, and the server recorded
the medicine without one; and "␉" after an unchanged value was sent as an accept. *Ruled as
its class:* every step between a box and what is sent, for a value that holds a control
character once the pictures are read back.
- The screen never changes such a value before sending it: no null for it, no trim, no
  normalisation (`drafts.ts`: `payloadOf`, `normalPayload`, `snapshotOf`, `adviceChanged`;
  `hidden.ts`: `holdsControl`).
- Such a value is compared to the letter, so a list or advice in which one was typed is always
  sent as an edit, and the "lost edits" warning, which reads the same choice, is shown for it.
  A tick given against a value is not carried to that value with a control character added.
- The server's typed check then refuses it: S4 for a field, S5 for the advice. Both name tabs,
  a line break ("on one line", for a field) and a character that cannot be sent.
- A value the clinician typed with a control character always makes an edit. A held value
  the draft wrote, left untouched, is equal to itself to the letter: the list is sent as an
  accept and refused with S3, and the draft's advice with S6 (the build's reading, kept by
  the author's follow-on ruling 2).

**P1 2. Flag wording reached a released PART C through U+2011.** The code listed seven
dashes, from the wording of R3, which was Cowork's; the non-breaking hyphen was not one of
them. *Ruled as its class, at about 17:30:* one normal form for every check that matches the
flag wording: Unicode NFKC; every format character (category Cf) removed; every Unicode dash
(category Pd) and the minus sign made one hyphen-minus; every run of white space made one
space; casefolded. Built so at `1f2c043`, with one step of the build's own (a control
character that is not white space removed too). The bracket and brace check of the typed
check, and the bracket check of PART C's final text, read the NFKC form, so a full-width
bracket is a bracket. S7 is unchanged and stays true.
- **Follow-on ruling (about 18:00): the match reads letters and digits only.** That form
  still leaked. It dropped a control character only when it was not white space, and Python
  counts U+001C to U+001F, U+0085, the vertical tab and the form feed as white space: they
  became word breaks, and "source not veri", U+001F, "fied — check the notes" in PART C's
  text was not matched. It was the second patch on one class (the seven dashes, then this),
  so the design changed and not the patch. `review_render.match_form`: Unicode NFKC, then
  casefold, then only the characters for which `str.isalnum()` is true, in order; a text
  holds a note when the note's form is a substring of the text's form. A list of what to
  ignore is never complete; what is kept is one closed rule. It replaces `normal_form`,
  which nothing but the match read, and supersedes the build's own step. The two bracket
  checks still read the NFKC form.
- **A false-match count** (`tests/test_review_values.py`, counts only): the match run over
  every synthetic text the repository may be read for — the canary scenarios' notes; every
  document, advice, field value, citation, note and normalising case of the review
  fixtures; every string value of `tests/fixtures/*.json` — outside text the pipeline itself
  printed as a note and the values this pull request's fixtures plant to be refused.
  9,846 texts, 304,210 characters; 90 printed notes and 5 planted values taken out; 0
  matched.
- The residuals and the cost are under "Recorded, not fixed", above.

**P1 3. The still-marked refusal could name two entries the same way.** "Example SR" and
"Example", a tab, "SR" both read "Example SR" in the sentence. *Ruled, with its wording:*
every refusal that lists entries names each one `{name} (entry {n})`. The name is drawn as the
entry's heading draws it (control pictures), and `n` is the number in that heading. With no
name, the heading's "Entry {n}" alone. It is used in every case of S3, in `{held}`, and in the
status reason that lists entries.
- *Why `n` is the heading's number.* A refusal's index is a place in the list the server was
  asked about: the view's list for an accept, the list as sent for an edit. The screen's
  headings count the entries that are not removed, in order, and the list as sent leaves the
  same entries out. So place `i` is the entry whose heading reads "Entry {i + 1}". Tests hold
  both halves: the server's indices with an entry removed or added
  (`tests/test_review_values.py`), and the names against the headings on the screen
  (`round1.test.tsx`).

**P2. The drift test skipped a string without a space.** A new constant "[confirm]" or
"(unverified)" was never classified. *Ruled:* no filter on spaces or length; an exclusion by
rule only where the rule cannot hold wording. One rule: a single lower-case identifier. Four
written exclusions were added for the strings it does not cover (the tag words, and the three
tables of placeholder tokens). Codex's three probes, and seven more, are regression tests.
(The rule and the whole-table exclusions were withdrawn after re-check 1, below.)

**P3. This ADR understated R5.** Corrected under "Recorded, not fixed".

**Existing assertions that changed.** Every SPA assertion that prints a name in a refusal
(P1 3). In `recheck2.test.tsx`, two rows of U4.4 and one line of U4.5, which said a field of a
tab, or of U+001F, alone is sent as null (P1 1). The seven-dash test and the three drift tests
of `tests/test_review_values.py` (P1 2, P2).

No pipeline change: `pipeline_version` is unchanged.

### After Codex re-check 1 on PR #25 (13 Dec 2026)

Codex re-checked the head at `f0501a8` and said "Do not merge": one P1 that holds under merge
rule (d), two P2 and one P3. Shina (author/CSO) ruled all four the same day at about 18:50.

**P1. A refusal that numbers entries stayed on the screen after the list changed.** Amoxicillin,
then two entries named ramipril, the first of them held. The refusal says "ramipril (entry 2)
cannot be confirmed as written: change or remove it". Entry 1 is removed; the headings
renumber; entry 2 is now the other ramipril, which has a confirm tick, and the sentence still
stood. *Ruled as its class:* every message on the medicines unit that names entries by number
or by name — the still-marked refusal in all its cases, the two status reasons, and "{field}
in entry {n} cannot be saved" — describes the list as it was sent, and must not outlive it. It
is cleared as soon as the medicines list on the screen changes in any way: a field typed, a
tick given or taken, an entry removed, added or put back, a change word, the discharge status.
Pressing Confirm again gives a fresh refusal, true of the list as it then is.
- As built: `text.ts` (`describesTheList`) says which refusals those are; `drafts.ts`
  (`listOnScreen`) is the list as one comparable word, to the letter; `MedicinesUnit`
  compares it before and after every change; `ReviewScreen` clears the sentence.
- Nothing else on the screen changes. Opening the editor is not a change of the list, and
  closing it is one only if a change is discarded. A message that describes no list stays
  (the record being too large), and so does another unit's. (Since decision 63 "too large" and "too long"
  are about the edit that was sent, and go with it: "Codex re-check 4 on PR #34" below.)

**P2. The drift test still let wording escape.** A new constant "unverified" or "confirm"
passed the lower-case identifier rule, and a new "[confirm]" inside `render.TAG_TEXT` passed
under the table's exclusion. *Ruled:* every excluded string is bound to its place and its exact
value, a table's members one by one; no exclusion by rule is left. `FLAG_WORDING_EXCLUDED`
lists the 231 strings of the two files that are not on the list (47 constants);
`excluded_strings()` gives them one at a time. Codex's three cases and nine changes to
excluded tables are regression tests.

**P2. A held value deleted and retyped exactly is sent as an accept.** *Ruled acceptable; no
code change.* The value sent is the draft's to the letter, so S3 ("cannot be confirmed as
written: change or remove it") and S6 are true of it. It is part of the reading of round 1's
finding 1: the screen compares values, not keystrokes.

**P3. The docs overstated what the match ignores.** *Ruled:* record it, and correct the docs.
The residual is one class, under "Recorded, not fixed", above. Every claim that every symbol
is ignored is corrected, here, in the README and in `match_form`'s docstring. (The corrected
sentence said what the match keeps "after NFKC" and left casefold out; PR B2 corrects that in
the same three places.)

No pipeline change: `pipeline_version` is unchanged.

### What moved to PR B2

The "moved" and blank-line sentences of `required_block_missing`; the required blocks' line
ranges in the view (PR #22, ruling a2); and the three P3s of Codex re-check 5 on PR #24. After Codex
re-check 2 on this pull request, its three findings too. All built: "PR B2: the view's sentences and
line ranges", below.

### Change control

Clinical behaviour (CLAUDE.md (h2): the review gate). It needs a hazard-log re-assessment entry
before it goes live at W11. Nothing on this branch is live before W11. It bears on, by the
short titles of `docs/WS4-HAZARD-LOG.md` §4.2: HAZ-04 (Automation bias — no review gate),
HAZ-06 (Fabrication of a safety-critical field), HAZ-01 (Invented safety-netting advice),
HAZ-24 (Partial generation shown as complete), HAZ-13 (Rule-scope creep / false assurance),
HAZ-08 (Prompt injection via the notes: flag wording in a value can come from the notes
themselves) and HAZ-14 (Service unavailable at discharge: R6 closes more drafts).

No pipeline change. `pipeline_version` stays
`a1355c09e7a57a01095e818f715d9802b3ac7852172f9c7fbbf18eef0733fb5f`.

Nothing new is stored beyond the review view's fixed words and field names; nothing new reaches
the audit table, the trace or a log.

## PR B2: the view's sentences and line ranges (14 Dec 2026)

`task/w10-review-view`, from `feat/agentic-pipeline` at `8730776` (the merge of PR #25). The review
function and the SPA. No file under `src/generate/pipeline/` changes.

It builds what PR #22, #24 and #25 left for it, all of it ruled before any code. Shina (author/CSO)
ruled on 4 Dec 2026 that the view gives line ranges (ruling a2), on 13 Dec the two sentences S9 and S10,
and on 14 Dec, about 13:00, four rulings on the plan: 1, the blocks' names; 2, S10 and a removed
medicine; 3, S9 and a pasted copy; 4, a document's decision without its final text. At about 14:50 Shina
confirmed the two points where the build had gone past the letter of rulings 2 and 3. After Codex round
1 on PR #26 Shina ruled D and on findings 4 to 10 (about 15:12), and E and F (about 15:30); those
rulings replace part of what was built, and the text below is as it now stands. Ruling G (15 Dec, about
12:30) is on the six findings of re-check 1. Codex found the stored-state rows (re-check 5 on PR #24),
the three items of its re-check 2 on PR #25, and the ten of round 1 and the six of re-check 1, below.
Claude Code found the cases behind rulings 2, 3 and E, and that ruling 4's state opened in a review in
progress too. Cowork drafted S9, S10 and the corrections C1 to C8 and K1 to K6.

**What is refused does not change.** For every final text, whether a document edit is refused, and
with which code, is what it was at `8730776`, in both kinds of review below. What changes is the block a
`required_block_missing` refusal names, what its detail carries, and the sentence on the screen.
`tests/test_review_blocks.py` keeps a copy of `8730776`'s `missing_block`, with every function it
calls, and holds the two to one answer on generated edits of whole drafts and on small texts. (Every
draft in the tests is invented.)

### Two kinds of review (ruling D)

S9 and S10 tell a clinician how to make a text pass. A text they were shown earlier may still hold a
medicine, or advice, that they have since taken out, and it would pass with that in it. Ruling 2 met the
first such case with a rule about the text: the kind of line that stands under the medicines box. The
build met two more (advice that holds the pinned line itself; a value the model wrote with a line
break). Codex round 1 then found a whole medicines box inside such a value, a box quoted in advice that
was typed and later replaced, and a pinned line with a space before it. Each one, followed, ended in a
release with the removed thing in it. No rule about the text can find them all, because the review does
not keep every version it has shown: advice that was typed and then replaced is stored nowhere. So the
design changed (the author's rule of 8 Dec 2026: when a class comes back three times, change the design).

**A refusal says S9 or S10 only in a review where neither step unit was ever changed**
(`State.steps_unchanged`). As the review is stored before the request, 5a and 5b each have a counter of
exactly 1 and no stored edit: each was decided once, by accepting the draft.

- **In any other review** the refusal is the one `8730776` gave: the block its two steps named, as
  missing or changed, with its place in the view's list. No reason, and no neighbour.
- **The guarantee, exactly.** Within this review, while neither step unit has ever been changed, every
  text the screen has shown carries the draft's own boxes. So no S9 or S10 can lead back to something
  taken out through 5a or 5b.
- **What it does not cover.** Text pasted from *another generation*: the notes corrected, and generated
  again. There a medicine is gone from the list without a decision in this review. For the medicines box
  ruling E, below, catches the case that was found. Any other case is recorded with the residual of 4 Dec
  2026: a second copy, or a list that conflicts, is free text.
- **It is stricter than "never changed" in two ways.** A step unit decided twice counts as changed,
  whatever the two decisions were. That is safe, and it is needed: a change that was taken back leaves no
  edit stored, only the counter at 2. And confirming a marked medicine counts as changed, which is right:
  it takes the pipeline's mark out of the box. In the saved m0.2 batch 19 of the 90 drafts need a change to
  5a, so those reviews never see S9 or S10.
- **It is read when the text is sent**, and the handler alone passes it. A caller that does not pass it
  (the check of a stored final text, a direct call) gets what a changed review is told. It has no part in
  whether a text is refused.
- **The cost, a known issue for the hazard-log entry.** In a changed review a block that was only moved is
  again told that it "is missing or changed", and the refusal may name a block that did not move. That is
  `8730776`'s behaviour ("After Codex re-check 2 on PR #24"). Nothing is saved either way.
- **What it does not do: a second known issue for the hazard-log entry** (Codex re-check 1, finding 1;
  ruling G). Ruling D guarantees that no S9 or S10 leads back to what was taken out through 5a or 5b. The
  earlier sentence is as it was at `8730776`, and says two things: put the named block back, or press
  "Start this edit again". "Start this edit again" gives the draft as it is now. Putting back *only* the
  named block can leave removed content elsewhere in the text, as free text, and the text is taken. So
  **text pasted from an earlier version of the documents can carry content removed through 5a or 5b as
  free text, and repairing only the block a refusal names lets it through to release.** Codex's case is
  PART C's: a medicines box quoted in advice that was later replaced. The medicines box is named and put
  back, and the released leaflet still holds the removed advice. The test written for it found the same in
  all three documents. And where the blocks of now all stand in the pasted text, in their order, nothing is
  refused at all. It was so at `8730776`: it is the residual of 4 Dec 2026 (a second, conflicting list or
  advice elsewhere in the text is not refused), reached by a paste. HAZ-01, HAZ-04, HAZ-06. A test pins it,
  and it is not fixed (`test_the_residual_only_the_named_block_put_back_can_release_what_was_taken_out`).

It was confirmed from the writer, over every order of up to four decisions on the two step units: the
condition was never true once a document had been rendered differently (a test holds every order of up
to three). And no text the screen has shown is ever told S9 or S10: in an unchanged review it is the
draft's own, whose blocks stand in their order with their blank lines, and in any other neither is said. A
test holds that over random reviews through the writer. It is no claim that the draft is taken. It can be
refused for something else: where 5a's status is `not_documented` or `referenced_not_listed`, PART C's
medicines box is a note to the clinician, and the unchanged draft gets `clinician_note_in_part_c`.

### What a refusal says

| The text, in an unchanged review | `reason` | The sentence, by key (`ui-spa/src/review/messages.json`) |
|---|---|---|
| Every block stands somewhere as a block of its own, and they are not in the order they were rendered in | `out_of_order` | S9: `blocks.out_of_order` (`between`, `first`, `last`) |
| The medicines box or the safety-net block stands to the letter, and no blank line follows it | `no_blank_line_after` | S10: `blocks.no_blank_line_after` |
| The same, and the line straight under the medicines box is of a kind the box itself prints (ruling E) | none | as before: `blocks.frame`, then `blocks.ways.medications` |
| Anything else; **and every refusal in a changed review** | none | as before: `blocks.frame`, then the block's `blocks.ways` |

- **The detail** is `{"block", "at"}`; `reason` for S9 and S10; and for S9 `before` and `after`, each
  `{"block", "at"}`, one of them left out where there is no such neighbour. `at` is the block's place in
  the view's `required_blocks`. Two "Held back" pointers of one document share the word `held_back`,
  and their places tell them apart. Fixed words and indices only (C2).
- **The screen holds each block a refusal names to its own view** (C2). If the block at that place is
  not the one the refusal says, or the reason is one the app does not know, it guesses nothing: the
  fallback sentence, and the view is read again. That sentence stays through the read: whether the server
  refused is read from its status and code (`isRefusal`), not from which sentence was chosen (finding 7).
  A code that came must be one the app knows for that status; only with no code is a status that has one
  meaning read by itself (re-check 1, finding 5).
- **A refusal goes with the text it was about** (finding 4, ruled as its class; ruling F). It is true of
  the text that was sent. So a block that is missing, moved or without its blank line, a note left in the
  patient version, a text that cannot be saved, and every 413 (a text too long to send, or too large to
  keep with the generation: re-check 1, finding 3) are cleared as soon as that document's text changes, on
  "Start this edit again", and when its editor closes (`describesTheText`; the other half of "After Codex
  re-check 1 on PR #25"). They stay through anything else done in another unit. Any decision that is sent
  clears the one message on the screen, as before; so an S9 or S10 is gone before a step decision could
  make it the wrong thing to follow. *The cost, accepted:* S9's two names go at the first keystroke. Saving
  again gives a fresh sentence.

**Which block S9 names** (`_longest_runs`, `_out_of_order`). Take the longest run of blocks still in the
rendered order: each at one of its places, each starting at or after the line where the one before it
ends. {block} is the first block outside the run. {before} and {after} are its nearest neighbours in
it. The sentence is true: had a place of {block} fitted between the two, the run would be longer.
Every block before {block} is in the run, so only the document's first block has no {before}.

- *A place* is where the block's lines stand to the letter, ending as they must, outside every place
  of another block. (The decision to refuse does not use this narrower list. It is as it was.)
- *Ties.* Runs can be equally long: two neighbours changed places, and either may be called the one
  that moved. The run that keeps the draft's earlier blocks wins, so the lower of the two is named.
- *A pasted copy (ruling 3).* A second copy of a block is free text (the residual of 4 Dec 2026), and
  nothing tells which of two copies "is" the block. So S9 is said only where it is true whichever is
  meant: no copy of {block} starts between any copy of {before} and any copy of {after}. Where the
  nearest neighbour on a side fails that, the next block of the run on that side is named instead,
  once on each side.
- *Then every other run as long, and only then the sentence as it was before.* Ruling 3 goes from its one
  step straight to the earlier sentence. The plan had said that this closes every case with one pasted
  copy, and it does not (the count below). Shina confirmed the next run as long on 14 Dec, about 14:50. A
  run that leaves the *same* block out is another run: what is untrue of one can be true of the other, and
  the first build passed those over (Codex round 1, finding 9).
- *Recorded.* With two or more pasted copies the earlier sentence can still appear, and it is untrue
  there. It goes with the residual of 4 Dec 2026.

**The count** (Codex re-check 1, finding 4; ruling G: a number comes with its population and a test).
The population is every text that holds five different blocks of one line each, and one or two more copies
of any of them, in every order, in an unchanged review. `COUNTED` in `tests/test_review_blocks.py` counts
it.

| | One more copy | Two more copies |
|---|---|---|
| Texts | 1,800 | 16,800 |
| Accepted | 25 | 365 |
| Refused, with S9 | 1,775 | 16,365 |
| Refused, with the earlier sentence | 0 | 70 |
| ... had only the nearest neighbours been tried | 94 | 1,761 |
| ... and with ruling 3's step, but no other run as long | 31 | 665 |

On small texts the rule is held to an oracle that tries every run, every copy and every step (C3).
On edited drafts each S9 is held to be true of every copy.

**When S10 is said** (`_more`). The box stands to the letter outside every other block's lines, and
either it has no place that ends as it must, so that only its blank line is missing; or every block
has a place, and counting the box where it stands would put more blocks in order. In the second case
the blank line under the box was deleted and a whole copy stands somewhere else. "Is not where it was"
is untrue there of a box the clinician can see where it was.

**Ruling E: a medicine straight under the box.** In an unchanged review, where the line straight under the
medicines box is of a kind the box itself prints, the refusal keeps the sentence that points to the
medicines list: a line that starts "- ", the note that the status and the list disagree (`assemble`'s and
`render`'s `NOTE_STATUS_DISAGREES`), or PART B's count of the medicines continued
(`assemble.B_CONTINUED`). A property test on the real renderer holds that set to every pair of boxes in
which one is the first lines of the other (C4). Two cases reach it, both found by Claude Code: a medicine
typed there, which S10 would leave in one document and in no list; and the text of an earlier generation
whose notes named one medicine more.

**Ruling E's reach is S10's, and no wider.** It is asked only where S10 would be said. Where the refusal
says S9, of whatever block, it is not asked, and a medicine straight under a medicines box changes nothing.
And any other kind of line there gets S10, a medicine typed without a bullet or indented among them (Codex
re-check 1, finding 2; recorded, below).

**Ruling 2 is narrowed by D and E.** It said where S10 is not used, so that a removed medicine is not led
back into a document. Ruling D now does that work for everything taken out in this review. Of its
exceptions the first stays, for the reason in ruling E. The other two, both the build's, are gone: the
repeated pinned line under the safety-net block, and the comparison with the draft's own box. Nothing in
an unchanged review reaches them. Its reason for giving the safety-net block no exception was wrong where
the advice holds the pinned line itself. Under D that no longer matters within a review; and in the text
of another generation that block can be the first lines of a longer one only there.

### The ranges and the names

- **The view** gives `required_blocks` as `{"block", "start_line", "end_line"}`: 0-based, the end
  exclusive, in the review's own order (`review_render.block_ranges`). The lines are those of the
  document's `text` exactly as the view sends it, as PART A's `blocks` are. PART C is sent with its
  banner, so its ranges count the banner.
- **A block's name** is the opening words of its own first line in the draft (ruling 1), in the template
  for that block and document. The screen searches for nothing. The rule (C1): of the colons, the
  commas and the dashes (U+2014, no other) in the line, the one that stands first decides, and one
  that is the line's last character is not looked at. A colon: the line up to and including it. A
  comma or a dash: what stands before it, less the spaces at its end. None: the whole line.
- **Every name is what it was, letter for letter, except one.** A "Held back" pointer was named by its
  second line, which every pointer shares, so two pointers of one document had one name. It is now
  named by its heading: `"TREATMENT:" heading with the "Held back" line under it`. The tests hold the
  names to every first line the renderer can print, taken from its own constants and functions.
- **The list beside the editor** is keyed by place, so two pointers are two rows. Nothing is shaded.
- **A view is read only if its ranges can be right** (`validate.ts`). Each entry is exactly a block this
  app has a name for in that document and two whole numbers inside the text. No two blocks share a
  line, except PART C's pinned line, which is the last line of its section. PART A's two step units
  stand at the lines `blocks` gives them.
- **The SPA and the review function deploy together at W11.** Each refuses the other's earlier shape:
  the review does not open, and no wrong view is shown.
  (Not so when this was written: nothing checked the version. It is so since 24 Dec 2026: see "The
  version check" below.)

### The stored state (Codex re-check 5 on PR #24)

Three stored states that no history of writes can produce were read back. Three rows close them, in the
table under "After Codex re-check 4 on PR #24", each derived from the write that keeps it.

- Ruling 4 narrows a rule of 12 Dec 2026, as that section now says. A decision out of date *with* its
  text is dropped as before, and the text is not judged.
- No state the writer produces is refused. The neighbours of each row that the writer does produce
  open, and every state that thirty random reviews go through is read back.

### Codex re-check 2 on PR #25

- **The drift test's collector** read a module's top-level statements and no further, and passed over a
  dictionary key that was not a string. It now reads every expression Python runs when it imports the
  file: the module's statements at any depth (`if`, `for`, `while`, `try`, `with`, `match`), and, with a
  definition, its defaults, its decorators, a class's bases and keywords, and its annotations unless the
  file postpones them, as both pipeline files do (Codex round 1 on PR #26, finding 8). It never reads the
  body of a function, a class or a lambda, nor a comprehension's own names. A key is read at any depth, and
  a string in a definition whether or not a name holds it. A name bound only in a branch that did not run
  fails the test until it is looked at. The two files still hold 252 strings: 21 on the list, 231 excluded.
- **Three retry tests** answered the second request with a refusal the review function does not give
  there. Each now has the function's own answer to the list the screen sends, and that list is
  asserted.
- **What the match keeps** is said one way, here, in the README and in `match_form`: the characters for
  which `str.isalnum()` is true after NFKC *and casefold*.

### After Codex round 1 on PR #26 (14 Dec 2026)

Codex reviewed `d879f4d` and said "Do not merge": five P1, four P2 and one P3. It found the refusal
decision itself held against the base. The rulings are Shina's (author/CSO), about 15:12 and 15:30.

| Finding | What was done |
|---|---|
| 1, 2, 3 (P1): S10 or S9, followed, released a removed medicine or removed advice | Ruling D, above: a change of design, not a fourth rule about the text |
| 4 (P1): S9 and S10 outlived the refused text | Fixed as its class; F |
| 5 (P1): a stored resuscitation block that begins "MEDICATIONS:" is named as the medicines box | Recorded, to the SPA follow-ups. It needs a malformed stored unit, which the pipeline never writes |
| 6 (P2): ranges that cannot be right still pass (two blocks' ranges exchanged; an empty list) | Recorded, to the SPA follow-ups. It needs a view whose own fields contradict each other |
| 7 (P2): C2's fallback sentence was replaced after the view was read again | Fixed |
| 8 (P2): the drift collector missed what a definition binds in the module | Fixed as its class |
| 9 (P2): S9 skipped runs as long that leave the same block out; so did its oracle | Fixed, in both |
| 10 (P3): this section still asked for a confirmation that had been given, and claimed too much of earlier texts | Corrected, above |

Findings 5 and 6 are one class: the screen can name a block from a first line that is not that block's kind.
The decision of 6 Dec 2026 (a finding that needs the server's own fields to contradict each other) and the
closing rule of 12 Dec send them to the follow-ups.

### After Codex re-check 1 on PR #26 (15 Dec 2026)

Codex re-checked the head at `6b64183` and said "Ready to merge": nothing it found meets the merge-hold
rule. It raised six findings that are not holds. Shina (author/CSO) ruled on them the same day, about 12:30
(ruling G): one small last round, and no further re-check.

| Finding | What was done |
|---|---|
| 1 (P2): the class test put back both boxes, and the pull request claimed more of the earlier sentence than that shows | The claim is corrected, and the residual is pinned by a test and recorded as a known issue, above |
| 2 (P2): ruling E is asked only where S10 would be said, so an S9 can leave a typed medicine in one document | Recorded, below. Ruling E's reach is stated, above |
| 3 (P2): "too large to save with this generation" outlived the text it was said of | Fixed as its class: every 413 for a document is about its text |
| 4 (P2): the two-copy residual was given without its population or a test | Both given, above. The figures given before, which no committed test reproduced, are gone |
| 5 (P3): a code the app does not know counted as a refusal where its status has one meaning | Fixed (`isRefusal`). Nothing on the screen changes by it: such a status (400, 401, 404, 405, 410) closes the review or keeps its message before this is asked |
| 6 (P3): this section said that an unchanged review's draft is taken, and a docstring gave a bound that does not hold | Corrected, both |

### Recorded, not fixed

- A moved block in a changed review, above: a known issue for the hazard-log entry.
- Content removed through 5a or 5b that an earlier text carries back as free text, above: the second known
  issue for the hazard-log entry.
- Text pasted from another generation, beyond ruling E's case, above.
- Two or more pasted copies, above, with the count.
- Codex re-check 1, finding 2, with the residual of 4 Dec 2026. In an unchanged review an S9 can lead to a
  typed medicine kept as free text in one document only: the line stands straight under one medicines box,
  a second whole box stands below it, and S9 is said of another block. A medicine typed under the box
  without a bullet, or indented, gets S10. Neither involves anything removed through 5a or 5b.
- Codex round 1, findings 5 and 6. To the SPA follow-ups.
- A block pasted between PART C's advice heading and its pinned line still names the pinned line, as
  "After Codex re-check 3 on PR #24" records.
- A line under a box that holds only a tab or a no-break space is not a blank line to the rule, so S10 is
  said, although the editor shows the line as empty. Doing what S10 says is accepted. To the SPA
  follow-ups.
- A stored medicines edit beside an out-of-date decision that says `accepted_unchanged` still opens (the
  closing rule of 12 Dec 2026).

### The cost

The naming runs only on a text that is already refused. At the 60,000-character limit the two worst
texts made of a document's own blocks took 1.4 ms and 1.5 ms (0.2 ms and 1.3 ms at `8730776`). The densest
text made for it, eighteen blocks of one character on 31,100 lines, took about 0.16 s. A test holds it at
the limit.

### Change control

Clinical behaviour (CLAUDE.md (h2): the review gate). It needs a hazard-log re-assessment entry before
it goes live at W11. Nothing on this branch is live before W11. Two known issues go with that entry, both
under "Two kinds of review": ruling D's cost; and removed content that an earlier text carries back as
free text (HAZ-01, HAZ-04, HAZ-06). It bears on, by the short titles of `docs/WS4-HAZARD-LOG.md` §4.2:

- HAZ-01 (Invented safety-netting advice) and HAZ-03 (Paediatric fall-back improvised): the safety-net
  block, and PART C's advice section with its fixed seek-help line;
- HAZ-02 (Resus carve-out inference): the RESUSCITATION STATUS box and the "Held back" pointers to it;
- HAZ-04 (Automation bias — no review gate): what the gate tells the clinician who is reviewing, and
  when it stops saying it;
- HAZ-06 (Fabrication of a safety-critical field): the medicines box, and rulings D and E;
- HAZ-09 (Silent contradiction resolution): the NOTES CONFLICT block;
- HAZ-12 (Untranslated patient version): the LANGUAGE line and PART C's translation header;
- HAZ-14 (Service unavailable at discharge): three more stored states close a review, and an SPA and a
  review function of different shapes open none
  (Not so when this was written: nothing checked the version. It is so since 24 Dec 2026: see "The
  version check" below.);
- HAZ-15 (Wrong-patient association): the identifiers line and the "Re:" line;
- HAZ-24 (Partial generation shown as complete): a document's decision without its text closes the
  review, where it opened with that document missing.

No pipeline change. `pipeline_version` stays
`a1355c09e7a57a01095e818f715d9802b3ac7852172f9c7fbbf18eef0733fb5f`.

Nothing new is stored. The refusal's detail gains fixed words and indices, and the view gains line
numbers. Nothing new reaches the audit table, the trace or a log.

## Codex round 1 on PR #34 (18 Dec 2026)

Codex reviewed the W10 integration candidate at `eaadfa1` and said "Do not merge": four P1, seven P2 and
one P3 finding. The rulings are Shina's (author/CSO), decision 44 of 18 Dec 2026. Each finding was first
reproduced as a failing test.

*(This rule is replaced by the one in "Codex re-check 1 on PR #34" below, decisions 47 and 48 of 19 Dec
2026; the text here records round 1 as it was built.)*

**An unanswered decision holds finishing (finding 1; the 8 Dec rule: the design changes).** This class
came back for the fourth time: whole-gate finding 3, two blocker-3 findings (TI-W10-03, `c0e023a`), then
`5f9eda2` and `e59fd94`. The hold had been made from text set aside, so a decision with nothing typed (a
medicines change, a rejection), or with text emptied or made equal to the draft, left no hold once the
screen was left and opened again. The rule now:

- While any decision this tab sent for a review has no answer, the tab sends no decision that could
  finish that review (Confirm on the last document; Reject where it would release). Typed text, an
  editor, the document shown and the screen (leave and return) do not touch it.
- The record (`JobDrafts.unanswered`) is made at dispatch, with the revision the decision was sent at,
  and lives with the generation, which the app keeps for the life of the tab. A reload loses it: then
  only the server's revision check guards (decision 19, Part 3c, open, not built here).
- It clears only on that request's answer, heard by whichever screen sent it. A 201 or a 410 ends it. A
  known refusal ends it, and the unit is decided again or dismissed before finishing, whichever screen
  heard it (decision 45, 19 Dec 2026, TI-W10-30; round 1 had done this only when the screen that sent it
  had gone). Any other answer leaves the outcome unknown until a view beyond the revision it was sent at
  (Try again, or any later read); the unit is then decided again or dismissed. A decision that carried
  typed text is set aside as typed, as before (`c0e023a`); a plain confirmation needs nothing further; a
  medicines list refused with "stay" stays in its open editor on that screen, where the pending-changes
  rule holds finishing for it. Where the unit's refusal sentence is on screen, it is the one alert there:
  the sentences below are not added beside it, only "Dismiss this correction".
- The server cannot refuse the race cheaply: both requests carry the same `review_rev`, and the
  conditional write rightly lets one of them win. Only the tab knows that the first was sent. A server
  guard would need a request id from the client, a stored record of it and a new refusal with its own
  wording.

The four sentences (decision 44), word for word:

- beside a held final control: "An earlier decision on this review has not been answered yet. Nothing
  that would finish the review can be sent until it is."
- while an outcome is unknown, with Try again beside it: "An earlier decision may still take effect. You
  can keep working, but nothing that would finish the review can be sent until Try again shows a newer
  version of the review. If it stays unchanged, start a new generation."
- directly under the medicines list: "Check the medicines list above to see whether your last change was
  saved. Confirm the list again, or dismiss the correction, before finishing."
- on a document: "Check this document to see whether your last decision was saved. Decide it again, or
  dismiss the correction, before finishing."

Decision 45 (19 Dec 2026, TI-W10-31) adds the two that round 1 left open, word for word:

- beside a held final control while another unit must be decided again: "Check {units}: your last
  decision there may not have been saved. Decide again, or dismiss the correction, before finishing."
  {units} names the medicines list, the safety-net advice and each document as the screen does in its
  other sentences ("the GP letter"), joined as the screen joins documents;
- directly under the safety-net advice: "Check the safety-net advice above to see whether your last
  decision was saved. Decide it again, or dismiss the correction, before finishing." The advice's
  decisions with nothing typed are now decided again after a known refusal or an unclear outcome, like
  the other units.

**Pipeline (findings 2 and 3).** *(The first sentence was not true: the kind was decided on step 3's
output, after step 3 had cleared every quote over 200 characters. Corrected in "Codex re-check 1 on PR
#34" below.)* A contradiction's kind is decided once, on everything step 2 wrote and
before anything is withheld (`assemble.contradiction_kinds`), and the worker stores the decision (fact id
to kind, no text) as `contradiction_kinds` in the units; the review's re-render uses it, because the
scrubbed facts cannot give it again. 5a now requires step 1's flags: a citation that names a flagged line
is never verified (`flagged_line`), so its entry is unverified and marked, and an unchanged acceptance of
5a is refused until the entry is confirmed, changed or removed. Step 3's member of that class (a field
value supported only by a flagged line prints unmarked) is TI-W10-28: changing step 3's verifier moves the
resuscitation route (HAZ-02), so it has its own PR and review. `pipeline_version` becomes
`9f3f35d7fe084424925677372c19f626d53a6d31f48b83c3235c559386195216`.

**The review function and the status endpoint (findings 4, 5, 6, 10, 11).** The status endpoint checks
the `ttl` again once its response is built. A render after a 5a change keeps the original medication
warnings of every part, counted in C's banner before PART C and its hash are made. A quote is shown as the
draft's evidence only when its own citation verified; a citation whose lines exist but whose quote did not
match shows "{role}, notes line {lines} (the draft's quote did not match, so it is not shown)"; one the
notes cannot place, or with any id that is not a line of the notes, is left out whole and counted, and with
every citation left out the entry says "The draft's citations for this entry could not be found in the
notes, so none is shown. Check the entry against the notes." (decision 45, 19 Dec 2026, TI-W10-29; it
replaces decision 44's "None of the lines the draft cited for this entry is in the notes.", which was not
true of a sole citation such as L005 with L999). "The draft cited no line of the notes for this entry."
stays for an entry that cites nothing. The duplicate-medicine check
is worked out for the list as it now stands, entries added by hand included.

**The screen (findings 7, 8, 9).** Typed text is compared as the server would release it (PART C without
its banner; the end cut to one line break). A clipboard failure is kept with the generation and shown with
every released document until a copy works. A review read checks its mount and its own request just
before it is sent.

**Recorded, not fixed (finding 12, P3, pre-existing).** An edit to only the GP letter's unlabelled opening
is recorded as `sections_changed=["header"]`; the generated opening's layout position should decide it.

These change clinical behaviour (the pipeline and the review gate). Each needs a hazard-log entry in the
v2.0 drafts before W11; Shina (author/CSO) decides those and any safety case addendum.

## Codex re-check 1 on PR #34 (19 Dec 2026)

Codex re-checked `114767c` and said "Do not merge": three P1, six P2 and one P3 finding. The rulings are
Shina's (author/CSO), decisions 47 and 48 of 19 Dec 2026. Each finding was first reproduced as a failing
test.

**Finding 1's class, as the rule the code keeps (re-checks 1, 2, 7, 8 and 9; decision 47).** The class
came back for the fifth time: a second request on a unit replaced the first one's record (re-check 1), a
refused medicines change lost its hold when a refresh dropped its editor (re-check 2), a 201 heard by a
screen that had gone left its unit marked (re-check 7), a Dismiss left the held controls as they were
(re-check 8), and an unclear answer claimed a write a newer view had already ruled out (re-check 9). The
rule replaces round 1's, and `ui-spa/src/review/holds.ts` is the only code that writes what it keeps:

- (a) Every decision this tab sends has its own record, kept with the generation for the life of the tab.
  No other request replaces it, and nothing removes it but its own answer, heard by whichever screen hears
  it: a 201, a 410, or a refusal this app knows (which marks the unit). An answer that does not say whether
  the decision was recorded leaves the outcome unknown until a view at a revision beyond the one it was
  sent at: one read later, one already seen when the answer settles, or a 201's own view.
- (b) While any record is unsettled, no decision that could finish the review is sent.
- (c) A unit whose last decision was refused, or whose outcome a newer view left unclear, carries a mark:
  every such decision, an accept and a typed change included (decision 48, R-B), and an unknown outcome
  settled by a newer view marks its unit even where that view shows the decision as sent. Only a later
  decision on that unit answered 201, wherever it is heard, or "Dismiss this correction", clears it. No
  refresh, editor close, second request, document switch or navigation does. While any unit carries a
  mark, nothing that could finish the review is sent, except the decision on the marked document itself:
  deciding it is how its mark is cleared ("Decide it again", below). Decision 46's "stay" exception is
  withdrawn: a medicines change refused with "stay" is marked whether or not its editor stays open.
- (d) Every change to a record, a mark or the clipboard warning is announced to every mounted review
  screen of the generation, which draws itself again whole.
- What it replaces: the per-unit record (`JobDrafts.unanswered`), the decide-again flags (`redecide`) and
  their two exceptions, `finishing` (a decision that could finish the review is now a record marked final;
  the read-only screen and the read that waits for it are unchanged), the "submitted" hold on set-aside text
  (the mark holds instead; the text is still set aside with its caption), and the panel's own copy notice.
  The text of a decision whose screen was left is still kept apart (`inFlight`): its record can be removed
  by its answer before any screen opens to set that text aside.

Which existing sentence shows where (decision 48, R-C; no sentence is new):

- "An earlier decision on this review has not been answered yet. …" only while a decision has had no
  answer at all;
- "An earlier decision may still take effect. …" while a decision's answer said nothing and no newer view
  has been seen; the held final controls then say nothing more, and the sentence shows while the screen is
  busy too, with Try again disabled;
- a refused or unclear typed change or accept shows the unit's own decide-again sentence and, on the held
  final control, "Check {units}: …", where it used to show the set-aside text's sentences;
- where a refusal's own sentence is on the unit, it is the one alert there, with "Dismiss this correction"
  beside it. On the medicines list that button clears the list's mark and nothing else: an open editor
  keeps its rows, and the pending-changes rule then holds finishing until they are confirmed or discarded;
- while the medicines editor is open, "This medicine is in the list more than once." describes the
  editor's rows (below).

The medicines list's decide-again sentence (decision 48, R-E), word for word: "Check the medicines list
above to see whether your last decision was saved. Confirm the list again, or dismiss the correction,
before finishing." It replaces "… your last change was saved. …", which was not true after a plain
confirmation.

**A contradiction's kind is decided on what step 2 wrote (re-check 3; decision 48, R-A).** Round 1
decided it on step 3's output, and step 3 clears every quote over 200 characters, raw or after NFC
normalisation, so an instruction or resuscitation in such a quote was never seen and the row printed
step 2's value. The orchestrator now decides it once, right after step 3, on step 2's output grouped as
step 3 groups it, with step 3's result used only to say whether a row may quote. The same map goes to 8a
(the optional input key `contradiction_kinds`), to 8b's rebuild of 8a and its block check, and to storage;
the review's re-render uses the stored map. Without the key, 8a classifies the facts it is given: the eval
replay tools (`evals/score_assemble.py`, `evals/replay_orchestrate.py`) are unchanged, and since their
records hold step 3's output and nothing from step 2, they classify only what step 3 left. A test reads
every call under `src/` to code that classifies or takes the map and fails if any omits it. (That was not
true: Codex re-check 2 passed it with a direct call, keyword dispatch and an explicit None. See "Codex
re-check 2 on PR #34" below.)
`pipeline_version` becomes `0112cca0ed270c7fbf8ca2a153221898c1b55d98a10709b6d4ab39e58c5a83db`.

**The screen (re-checks 4 to 6).** Text is set aside only when it is a change as the server would release
it (a document) or clean it (the advice), so no-change text never replaces a set-aside correction. While
the medicines editor is open, the duplicate check describes its rows: removed rows out, added and renamed
rows in, names compared as 5a compares them (`d["drug"].strip().lower()`). A copy failure heard by a panel
that has gone reaches whichever review screen of the generation is mounted.

These change clinical behaviour (the pipeline and the review gate). Each needs a hazard-log entry in the
v2.0 drafts before W11; Shina (author/CSO) decides those and any safety case addendum.

## Codex re-check 2 on PR #34 (20 and 21 Dec 2026)

Codex re-checked `f26903b` and said "Needs the listed fixes": no P1, seven P2 and one P3. It reproduced no
release bypass. The rulings are Shina's (author/CSO): decision 52 of 20 Dec 2026, and decision 58 of 21 Dec
2026, which approved the plan and ruled its open points. Each finding was first reproduced as a failing test
(`ui-spa/src/review/recheck2pr34.test.tsx` and the files named below).

**A stored sentence shows only on the view it describes (findings 1 and 2).** A refusal's sentence was kept
and drawn over whatever view was on screen. But every view taken, or read again, starts every unit again
from the view, and a sentence kept with an answer was stored before the read that makes it true. So a dose
refusal moved from ramipril to amoxicillin after Try again, "1 entry is still marked" outlived the ticks it
described, and "The screen now shows what is recorded" stood over the old view while the read was answered.
Now:
- a refusal that describes its view is shown only on the view it was given on. Those are the list's and the
  text's refusals (`describesTheList`, `describesTheText`), every 5b notice, and unit_order (decision 58,
  ruling 1; text.ts `describesTheView`);
- a sentence kept with an answer ("The screen (now) shows what is recorded", "This review is complete", the
  lost and failed sentences) is shown only once a view read after that answer is on screen. It is not shown
  while the read is answered, nor after a read that brought nothing newer (`Recovery.after`, `Holds.views`);
- the unit's mark is untouched, so H3, H4 or H6 shows meanwhile. A sentence about the request alone ("It
  was not saved", a limit) is unchanged.

**One correction, one hold (finding 3).** A displaced correction typed again and refused, or left unclear,
carried a displaced hold and a mark, each with its own alert and its own "Dismiss this correction", and
either alone left C held.
- Now the unit has one hold block. Beside its refusal's own sentence there is only the Dismiss (decision 58,
  ruling 2, as decision 45 does with H4). Otherwise it says displaced_text, never H4 or H6 as well, above the
  text it calls "below".
- Its one Dismiss ends both holds. The displaced guard, which holds an unchanged resubmission, stays until
  that Dismiss or a 201.
- On another document's panel such a unit is named once, by H5, and not again as text set aside. (The plan
  said "in displaced_documents"; H5 was kept because the sequence test holds H5 to its model, which has no
  set-aside text.)
- The case Codex left aside, a resubmission answered 201 after the screen was left: on return the saved text
  was set aside again, still displaced. That hold was no longer true. A 201 heard by any screen now settles
  its unit's set-aside text as the sending screen does, once a view at the 201's revision is taken. That is
  the decision's own text, or text set aside before it was sent (`Holds.saved`, `Unsent.upTo`, drafts.ts
  `settleSaved`). Text typed after that decision stays.

**Nothing outside the lost-edits dialog acts while it is open (finding 7).** H2's Try again was disabled by
`busy`, not by the dialog, so it sent a read whose view cancelled the waiting decision. The read controls
(both Try again buttons) now take `held = busy || pending`, and Copy, Download and Print take the screen's
hold. A search of every control in the screen and its panels found the rest already took `frozen`. The
generation list, Start another generation and Sign out leave the screen, and the waiting decision goes
unsent.

**The sequence test's model is the server's (finding 4).**
- On a step rejection the model cleared every document's decision; review_app keeps each decision that is
  still current. Its `apply` now transcribes review_app's reset rule, as it does `_flips`: State.is_current
  (review_app.py:488-498), which drop_stale (:500-504) applies after each step decision (_decide_step, :862).
  _decide_document (:871-892) drops nothing else.
- Which documents a step edit renders again is read from the real review function's views in the fixtures,
  and the model is held to those views (the advice rejected and reconfirmed, C then rejected and finalised,
  the list rejected, a dose changed, the advice changed).
- The core runs also start from the advice rejected and reconfirmed. That path is run to its end, held by a
  record with no answer (H1) and by another unit's mark (H5). (Re-check 3: the first was never held by H1 on
  C, and the model's numbers, actions and accepted texts were not review_app's. See below.)
- The panel on screen is checked before any tab is switched. After a 410 or a 401 the run asserts the
  screen's ending and that nothing more is sent. (Re-check 3: not where the generation that expired was off
  the screen. See below.)
- The SPA applies no reset of its own: no source file assigns a decision's `state` or `final_text`.
  ReviewScreen's `wasReset` (`take`) is a notice computed from two views, and `documentDecision` reads the
  view. So there is no M8 (decision 58, ruling 3).
- Running the sequence test as its own CI job stays in Backlog 8 (ruling 4).

**The pin test reads every path, and 8a fails closed (finding 5).** Rule B now reads:
- every direct call of `assemble_clinical` or `assemble_patient` (by name, by an alias or through the module);
- every step-runner call that names either step, by place or by keyword (`name=`, `input=`), or hands the
  runner on.
Its input must carry `contradiction_kinds` with a value that is not a literal. Rule A refuses any literal,
not only None. A new rule D reports any other reference to the two steps that could run them unread: either
function as a value outside the registry's entry, a registry lookup, or getattr. Each escape is planted in an
invented module and reported. (Re-check 3 found others that passed: the rules listed the shapes they knew. See
"Codex re-check 3 on PR #34" below.)
A step named by a value computed at run time is not read. For that, 8a's input check (`_check_8a_input`,
which 8b's rebuild also goes through) now refuses a `contradiction_kinds` key that is there and is not a
map: bad_input. Until now None meant "classify the facts given". Without the key nothing changes, which
keeps the replay tools.
The review function's own renders pass the stored map (review_render.py:1498, review_app.py:678). A stored
value that is not a map is not refused there (decision 58, ruling 5). `generated()` re-renders the released
documents and requires them byte for byte, or the review fails closed as rerender_mismatch
(review_render.py:1491-1503).
`pipeline_version` becomes `83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`.

**The P3 (finding 8).** The leak assertion looked for 150 q's, and the instruction quote holds 136 or 138, so
a leak of it could not fail the test. It now looks for the whole quote, raw and in NFC, after checking that
step 2 wrote it. A search of every absence assertion this PR adds found no other needle missing from its own
input.

**The duplicate check lower-cases as Python 3.13 does (finding 6).** toLowerCase uses the runtime's Unicode:
Node 22.13 (Unicode 16.0) called QZ\uA7CB and QZ\u0264 one name, and Python 3.13 (15.1.0) two.
- The SPA now lower-cases from `ui-spa/src/review/pyLower.json`, which `tests/build_py_lower.py` writes from
  Python's own str.lower: the mapping, and the two sets its final-sigma rule reads.
- `tests/test_py_lower_table.py` fails if the file is not this Python's own.
- A search of every place the SPA mirrors a server comparison found no other that depends on the runtime's
  Unicode.

These change clinical behaviour (the review gate, and the pipeline through 8a's input check). Each needs a
hazard-log entry in the v2.0 drafts before W11; Shina (author/CSO) decides those and any safety case
addendum.

## Codex re-check 3 on PR #34 (21 Dec 2026)

Codex re-checked `9848501` and said "Needs the listed fixes": no P1, seven P2 and three P3. It reproduced no
release bypass. The rulings are Shina's (author/CSO): decision 60 of 21 Dec 2026, and decision 61 of the same
day, which approved the plan and ruled its open points. Findings 1 to 3 and rulings 3 and 4 were first
reproduced as failing tests (`ui-spa/src/review/recheck3pr34.test.tsx`). Findings 4 to 10 are about tests;
each has a red commit, or a mutation that the old test passed.

**A 201 settles the text it saved when it is heard (finding 1).** Re-check 2 settled that text only when a view
was taken. If the saved revision was already on screen when the 201 came, no later view need ever come, and the
hold on C stayed although nothing was unsaved. `settleSaved` (drafts.ts) now also runs on every answer the
screen hears, against the view on screen, not the newest revision heard of. Text typed after that decision
still stays.

**A sentence about the screen is shown only while it is so on screen (findings 2 and 3; decision 61).**
- "The screen (now) shows what is recorded" goes while the document shown holds a change that is not recorded,
  and comes back when the change is undone (`locallyEdited`, drafts.ts). On the discharge summary the medicines
  list and the advice count too, since they are shown there. A confirm tick does not count: it is a control, not
  a recorded value. A change open in a document that is not shown does not count. The unit's mark is untouched.
- "This editor closed while you were making a correction" was said while the editor was still open: the text
  was set aside at once, and the editors closed only when the read was answered. They now close as the text is
  set aside.
- While a medicines row is being edited, three of the view's sentences about its boxes follow the boxes
  (`stillTrueOf`, text.ts). A warning goes only when step 5a's own condition for it (reconcile.py:237-240) no
  longer holds, blank as Python reads it: "the earlier dose is missing" stays while the change word is
  Increased or Decreased and the earlier dose is blank; "An earlier dose or frequency is given" stays while one
  is and the change word is none of Increased, Decreased and Changed. "Found in" names only the boxes that
  still hold what the draft wrote. No warning appears that the view did not give. This matters because an entry
  the clinician changed shows no checks once saved, so a warning dropped while still true would not come back.
  (Since decision 65 it shows one, "more than once": see "Codex re-check 4 on PR #34" below.)
  The screen's rule is held to step 5a's own answers for 105 combinations (`row_checks` in the fixtures).
- "Confirmed by you" stands in an entry's heading only while the row holds the values that were confirmed. It
  comes back when the change is undone or the editor is closed. "Changed by you" and "Added by you" stay.
- No sentence is new or reworded.

**The pin test reports what it cannot read (finding 4).** `tests/test_contradiction_map_calls.py` is rewritten
with the default turned round. Every reference under `src/` to the two functions, every literal name of the two
steps, and every input they are given is read and carries the map, is one of the orchestrator's own counted
labels, or is reported. It follows import and local aliases, star and dotted imports, and a dictionary as
Python builds it: the last key wins, with later spreads, `|`, item assignment, `update`, `pop`, `del` and
conditional values. 44 planted omissions are reported and 14 correct partners are not. Over `src/` it reads 13
references and 2 step calls, and reports nothing. Two limits remain: a step name built at run time, and a map
value that comes from outside the function. 8a refuses a value that is there and is not a map, but not a
missing key, which the replay tools need.

**The sequence test (findings 5 to 7).**
- A named path says, at the step itself, which document is shown, how many decisions have been sent and whether
  H1 or H5 is said. The H1 path now leaves and opens the review again while B has no answer, so C is really
  shown and held.
- The model records a decision as review_app does: one counter for each unit, kept through resets
  (review_app.py:905, :915); "accepted_unchanged" or "edited" from the content, not the button (:859, :889); an
  accepted document takes the text rendered now, and a rejection removes it (:886-888, :876). It is held to
  seven more views of the real review function (`counted_*` in the fixtures), final texts included. "Another
  writer" is now a real accept of the discharge summary, or no write where the server would refuse it or it
  would finish the review.
- The model does not follow a document's text after a step change (it moves the hash only), nor a medicines list
  that is the draft's again.
- After a 410 the generation it answers is opened again, whichever was on screen. Its row says Expired, the
  screen says so and shows no document, and nothing more is asked for it.
- The test is in three files, run side by side by vitest, each part with its seed, size, checks and counters
  (decision 61, ruling 6). `src/test/sequence.ts` holds the server, the model, the steps and the checks.

**The P3s (findings 8 to 10).** Three tests again assert, each on its own, that no false sentence, no alert and
no open editor is there. The leak test looks for part of a quote as well as the whole. A stored citation is read
where it is stored, not searched for in the form a document prints.

No code under `src/` changes in this round, so `pipeline_version` stays
`83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`. Findings 1 to 3 and decision 61's rulings 3
and 4 change clinical behaviour (the review gate's screen). Each needs a hazard-log entry in the v2.0 drafts
before W11; Shina (author/CSO) decides those and any safety case addendum.

## Codex re-check 4 on PR #34 (22 Dec 2026)

Codex re-checked `c8935ac` and said "Needs the listed fixes": no P1, two behaviour P2s, three P2s about test
coverage and one P3. It found no reachable release bypass. The rulings are Shina's (author/CSO): decision 63 of
22 Dec 2026, and decision 65 of the same day, which approved the plan and ruled its open points. Findings 1 and 2
are in the base c042fc9 too. Each was first reproduced as failing tests
(`ui-spa/src/review/recheck4pr34.test.tsx`).

**Whose the draft's warnings and citations are (finding 1).** An entry shows the draft's marks, reasons and
citations by its id, whatever the clinician now calls it. Rename ramipril to amoxicillin, and "The notes disagree
about this medicine." and two citations about ramipril stood under "amoxicillin", before the change was saved and
after. The evidence stays, and one new sentence, H7, names its medicine, word for word:

> The draft wrote this entry for {drug}. Any warning or citation from the draft below is about {drug}.

- It shows on every entry the draft wrote whose name now differs from the draft's, saved or not, a cleared name
  included. Every such entry shows the citations block, if only to say "The draft cited no line of the notes for
  this entry.", and that counts as something from the draft (decision 65, ruling 2).
- Names are compared as the duplicate check compares them (`sameName`, drafts.ts), so case and outer spaces are
  no difference. {drug} is drawn as an entry's heading draws a name.
- It stands above the mark, the reasons and the citations. "This medicine is in the list more than once." is about
  the name now on the entry, so it stands above H7 when both show, and stays where it was when H7 does not.
- The review function's view gives each entry `draft_drug`, the name the draft wrote, found by the entry's id and
  as an untouched entry shows it. It is null exactly for an entry the clinician added, and the screen reads no
  view in which that is not so. The view's older `drug` is the name as saved, so it could not say this.

**A refusal about the list edit that was sent goes with that edit (finding 2).** On the medicines list "This text
is too long to save. Shorten it." stayed after the change was undone and the editor closed, in the place of H3.
`describesTheListEdit` (text.ts) names the refusals of that class: every 413, and the four that say the change could
not be built (render_failed, placeholder_unfilled, pinned_line_missing, block_not_found; decision 65, ruling 1).
- Each goes when the list on the screen changes, on Discard changes, and when a newer view is shown. The unit's
  mark stays, so H3 shows.
- Discard changes that leaves the list as it was (only ticks were given) clears those and nothing else. The
  still-marked refusals, the two status reasons and "{field} in entry {n} cannot be saved" are still true of that
  list, and stay until it changes (ruling 4).
- A sentence about the request alone, or a unit's count of decisions, stays, as decision 58 has it. On the documents
  and the advice nothing changes: a document's 413 and the refusals about its text already go when the text
  changes, and every message about the advice when the advice does.

**One name twice, both entries changed or added by hand (TI-W10-68).** The view works out "more than once" for the
list as it now stands, these entries included (decision 44), and the screen dropped it with the entry's other
checks once the list was saved. Ruling 11 of 5 Dec hides those because they describe values that are no longer
there; this one describes the list, so ruling 11 does not cover it (decision 65, ruling 3). Such an entry shows
that check and no other, and no fail-safe reason. In the base neither the view nor the screen said it.

A finished review draws no medicines list, so none of these sentences can show there.

**Two checks that re-check 3 lost are back (findings 4 and 6).** The pin test's rule for the classifier compared the
name only, so a function of the same name in another module passed for it. It again requires what is called to
resolve to assemble.py's own `contradiction_kinds`; seven planted cases fail it and three correct ones pass. A
scrubbed quote, and a malformed line id, are again searched for in the whole of what is stored, beside the check of
the place where a citation is stored.

**Recorded, not built.** Findings 3 and 5 (TI-W10-64, TI-W10-66) go to one follow-up before A9.

No code under `src/generate/pipeline/` changes in this round, so `pipeline_version` stays
`83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`. H7, finding 2's rule and TI-W10-68 change
clinical behaviour (the review gate). Each needs a hazard-log entry in the v2.0 drafts before W11; Shina
(author/CSO) decides those and any safety case addendum.

## Codex re-check 5 on PR #34 (22 Dec 2026)

Codex re-checked `caf0286` and said "Needs the listed fixes": no P1, one behaviour P2, one P2 about test
coverage only and one P3. Re-check 4's findings 1, 2 and 6 and TI-W10-68 are resolved. The rulings are Shina's
(author/CSO), decision 68.

**Nothing checks that the screen and the review function are the same version (finding 1; TI-W10-69).** This
ADR, the SPA's README and the pull request said that each refuses the other's earlier shape. That is not so,
here or in the base c042fc9: the screen refuses a view only where something it needs is missing or wrong.
- An older screen opens a newer function's views and leaves out what it does not know. The screens at c042fc9
  and c8935ac open every saved view of this function, without H7, and without "more than once" on a saved
  entry changed or added by hand.
- A newer screen opens an older function's view whose medicines list is empty. The first medicine added there
  is saved, and only then does the screen say that the versions differ. Codex demonstrated nothing incorrect
  saved or released.
- It takes two versions in use at once. The review function reaches the live stack only through `main`, and
  `main` has no review screen, function or route. So it holds W11 and not the merge of PR #34, an exception to
  decision 63.
- The version check is its own pull request, the next after PR #34, and W11 waits for it: one version number in
  the view and in every request, compared before the screen shows a view and before the function records a
  decision. Until then the two are deployed together and old tabs are closed.
- **Built** on 24 Dec 2026: see "The version check" below.

**Recorded, not built (finding 2; TI-W10-70).** The pin test's rule for the classifier passes when the
orchestrator defines a function of the same name over the import: the test reads the imports, and not which of
the two the call reaches. The orchestrator does no such thing, and eight provenance tests fail when it does. It
goes with TI-W10-64 and TI-W10-66, before A9.

**Corrected (finding 3).** src/generate/README.md said that no code under `src/` changed in re-check 4.
`review_app.py` did.

Only documents change in this round, so `pipeline_version` stays
`83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`.

## The version check (TI-W10-69, 24 Dec 2026)

Codex re-check 5 on PR #34, finding 1: nothing checked that the review screen and the review function are the same
version. The rulings are Shina's (author/CSO): decision 68, that the check is a pull request of its own and that
W11 waits for it; decision 75 of 24 Dec 2026, which approved the plan and ruled its points; and decision 77 of
25 Dec 2026, on Codex's round 1 of this pull request (one P1 and five P2s at 3e64827).

**One whole number, `contract`, starting at 1,** stands for everything the two sides agree on: what the view, a
request and a refusal hold and mean. Its two homes are `CONTRACT` in `src/generate/review_app.py` and `contract`
under `rules` in `ui-spa/src/review/messages.json`; a test holds them equal. It is not `review_rev` (one
review's), `STATE_VERSION` (what is stored) or `rev_schema_version` (the record's).

- **Every view carries it,** at its top level, on GET and on POST. The screen compares it before any other field.
  So a view of another version is refused whatever its medicines list holds, and whichever generation it is of.
- **Every review request carries it in its query,** as `?contract=1`, exactly. No number, another number, two,
  another spelling of the same one or any other parameter is refused, after the sign-in and before the id, the
  method, the body and every read (decision 2). Nothing is read, nothing is recorded, and what was sent is repeated
  neither in the answer nor in a log line.
- **A decision carries it in its body as well,** as `contract`, beside the unit, the action, the revision and the
  hash (Codex round 1, finding 1). The function takes no body without its own number, as a whole number. Missing,
  null, `true`, `1.0`, `"1"` and any other number are 400 `bad_request`, as a key it does not know is. Again
  nothing is read or recorded, and what was sent is not repeated.
- **The size of a body is asked before what it holds** (Codex re-check 1; decision 78). Over 200,000 bytes it is 413
  `payload_too_large`, here and in every function from before the check. The number counts, so the longest decision
  that can be sent is 13 bytes shorter than before the check. That is accepted, and the limit stays. A document may
  have 60,000 characters. Of three bytes each, as in Hindi or Chinese, they make about 180,000 bytes, and in English
  fewer. Only some 20,000 characters of four bytes, such as emoji, bring a document to the limit. Then nothing is
  saved, and the screen says "This text is too long to save. Shorten it." (Worked out once, on 25 Dec 2026. No test
  holds it: TI-W10-72, for the follow-up before A9.)
- **Why both.** The query comes first, a GET has no body, and only the query's refusal says that the versions
  differ. The body is for a function from before the check, which looks at no query. Put back while a review is
  open, it would record this screen's decisions, the last one included, and a mismatch must always hold the
  documents (decision 75). But it takes no body with a key it does not know, so it refuses each of them with
  `bad_request`, or with 413 where the body is over the size limit. On `bad_request` the screen says "The app sent
  something the server did not accept. Nothing was saved. Reload the page." Either way it sends nothing again, and
  lets no document be copied, downloaded or printed. (Tests hold this for `bad_request` on both sides, against that
  function's rule written out. That each of the 32 versions of `review_app.py` from before the check has the rule was
  tried once, on 25 Dec 2026.)
- **A query.** A header would need a line in the API's CORS list, a GET has no body, and a number in the path would
  need new routes. Nothing in `infra/` changes.
- **What closes a review at once** is a 400 `contract_mismatch`, or a view read at another number. It closes with the
  sentence the screen had for a view it cannot use (`screen.view_version`), and no "Try again". No sentence is new.
- **A 201 whose view this screen cannot use does not** (finding 3), because the decision may have been recorded. The
  screen sends nothing again and reads the view once. At its own number, the review stays open and shows what is
  recorded. At another number, or on 400 `contract_mismatch`, it closes. If that read gets no answer, or the server
  fails it, the screen offers "Try again", which only reads.
- **The refusal is 400 `contract_mismatch`,** with the body `{"ok": false, "error": "contract_mismatch"}`, and it
  never changes, whatever the number: a screen has to recognise it whatever number the function is at. A test
  holds it to those bytes. The status is 400 (point 1) because of the screens built before the check, which do not
  know the code. At 400 such a screen says that the app sent something the server did not accept, that nothing was
  saved, and to reload the page. At 409 it says that the server failed, and offers "Try again".
- **When it is a decision that is refused, such a screen says more than that** (finding 2). It keeps the review open.
  It says "Nothing was saved", and also that the decision may still take effect. It offers "Try again", which is
  refused too. Nothing is recorded. (Codex and Cowork each saw this on the screen at 2122fb8. No test here holds what
  such a screen does, and no such screen is live.)

### When the number is raised

**Raise the number, in both homes and in the same commit, with any change to what the view, a request or a refusal
holds or means.** CLAUDE.md section (d), the comment above `CONTRACT` and the test below say the same.

`tests/review_contract.json` records what the two sides agree on, under the number they agree on it by.
`tests/test_review_view_fixtures.py` works it out again and fails if it has changed and the number has not. The
message says what changed, the rule, the two homes and the command that writes the record again. That command
refuses to write it under the same number. (The number in a decision's body was added at 1, and not at 2, because
nothing at number 1 had been merged or deployed: decision 77. The record was made again in a scratch copy without it.)

- **The fields of the view and their types** are those of the 38 fixture views and one more, which the review
  function builds from an invented generation for this test only (decision 75, point 3). It has what no fixture
  view has: a route, an earlier frequency, a quote that is not in the line it cites, and a warning about one sentence.
- **The refusals** are every status and code the function can answer, and the fields of their details (point 2: a
  new code raises the number). The details are those of the 45 fixture refusals and one more, a render that a
  layout step refused.
- **The request** is its query and the keys that each of its parts may hold, `contract` in a decision's body among
  them.
- **The fixed sets of words** are read from the code, never from what the views hold (addition a). The record names
  each, and none was left out. Five are not read from constants alone: the parts of a warning, the fields of a
  refused edit and the codes of a failed step come from the source's own calls, and the medicines check and the
  audience from asking the two functions that answer them.

**What it cannot catch.** Whoever makes one of these changes raises the number:
- a field whose meaning changes and whose shape does not, or a field that the screen receives and does not draw;
- a change to the limits, the rules on typed text, the form of an id, or the document lines that the screen checks.
  Tests hold the two sides equal on these in one commit, and nothing asks for the number;
- a refusal, a refused field, a warning's part or a step's code that is written in a form the test does not read, such
  as `dict(error=...)` or another name for the class; or a new detail on a refusal that no fixture refusal shows. The
  code has none today (Codex round 1, findings 5 and 6: TI-W10-71, for the follow-up before A9).

Nor can it catch a record that somebody edits by hand. The diff shows that: the record has changed, and its number
has not.

### Deploying a new number

The function first, with the new screen built from the same commit and ready (point 5).

- **No screen and no function from before the check is ever deployed,** at W11 or in a rollback (decision 77). A
  rollback goes to v1, which has no review, or to a version that has the check.
- CI deploys the function on a push to `main`. The screen is uploaded by hand.
- **In between,** an open review closes at its next request, and that request records nothing. "Reload the page" brings
  back the old screen until the new `index.html` is uploaded. A generation started then costs money and cannot be
  opened. The sentence's last words, "write the documents by hand", are right throughout.
- **Then a reload brings the new screen,** because `index.html` is uploaded with `no-cache, must-revalidate`
  (`infra/SLICE_4C_DEPLOY_AND_SMOKE.md`) and names the new files. But for about a second after the upload a reload can
  still bring back the old page (finding 4): CloudFront's CachingOptimized policy (`infra/web-template.yaml`) keeps
  each object for at least one second, even with `no-cache`.
- **The screen first is worse.** A reload or a new tab is refused until CI has tested and deployed the function, and
  stays refused if that deploy fails.
- That guide deletes the old files before it uploads `index.html`, so for a moment the page that a reload brings back
  can name files that are gone. The W11 runbook should upload the new files first, then `index.html`, and delete the
  old files last, some minutes after that.
- **At W11 itself the check has nothing to refuse:** `main` has no review screen. Old v1 tabs are closed at the
  cut-over (decision 16).

### What still runs at mixed versions

`POST /generate` and `GET /generations/{id}` carry no number. So an old tab can start a generation, pay for it, see it
become ready, and then be unable to open it. This is stated and not built. The status answer's `review_path` carries
no number either, and nothing follows it: the screen builds its own path, and the canary only compares it.

### What was typed when a review closes

When a review closes, for this refusal or any other, what was typed and not saved is no longer shown, and a reload
loses it. Every deploy that raises the number does this to a review that is open. What was recorded stays on the
server until the 24 hours end.

To keep that text readable is a task of its own, not in this pull request and not before W11, and it is built before
any clinical use (point 4). What it shows, and its sentence, are ruled then: a document's text is the whole
unreviewed draft, and showing it under a closed review is a HAZ-04 question.

### Change control

Clinical behaviour (CLAUDE.md (h2): the review gate). HAZ-04, HAZ-09 and HAZ-14 need hazard-log entries before it goes
live; Shina (author/CSO) decides those and any safety case addendum. No code under `src/generate/pipeline/` changes, so
`pipeline_version` stays `83ea9d4bb56a9fff03d521f1ee8c8b893f47fb0477e5b3ca5669c01a97f65fa3`.

## Considered and rejected

- **One write-once item per unit** (ADR-009 (c)'s key), with documents decided only after the
  step units are locked. A medicine error found while reading PART C could then not be corrected:
  the earlier acceptance would stand in the ledger.
- **A `changed` summary sent by the client.** A path for clinical text into a hash-only table.
- **`PutItem` for the review role.** It replaces a whole item.
- **Re-rendering in the browser.** A second copy of the clinical rendering rules, in another
  language.
- **Refactoring 8b so its PART C half could be called.** It moves `pipeline_version` for no
  change in behaviour. It can ride with PR 3. (It did not: PR 3 was kept to the wording, by the
  author's decision of 10 Dec 2026.)
- **Releasing each document as it is decided.** See decision 5.
- **A patient label stored with the result.** It would catch a reload and another device, at
  the cost of an identifier at rest. The label stays in the browser.
- **Blocking text selection before review.** See decision 14.
- **`ttl > now` in the condition of the `ResultsTable` update.** See decision 10: it would put
  `ttl` on the role's whitelist, on a table where a changed `ttl` cannot be detected.
