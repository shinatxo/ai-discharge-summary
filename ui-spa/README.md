# `ui-spa/` — the SPA

Vite + React + TypeScript single-page app. It signs in against the Cognito User Pool and
talks to the HTTP API on the same origin:

- `POST /generate` — returns 202 and a `job_id`; the dispatcher starts the worker.
- `GET /generations/{id}` — polled until the generation is complete, failed or expired.
- `GET` and `POST /generations/{id}/review?contract=<number>` — the clinician review gate (W10, ADR-013).
  A decision (the POST) holds the number in its body too.
  **This branch only.** Nothing on `feat/agentic-pipeline` is live before the W11 cut-over.

The app is deployed by hand with the `discharge-web` stack. CI builds and tests it and does not
deploy it.

## Run

Node 22.

```bash
cd ui-spa
cp .env.example .env.local
# Fill .env.local with the CFN stack outputs:
#   VITE_USER_POOL_ID, VITE_USER_POOL_CLIENT_ID, VITE_API_BASE
npm ci
npm run dev
```

Open <http://localhost:5173/>, sign in with the demo user, type a patient label, paste
synthetic ward-round notes, and press **Generate drafts**.

## Test and build

```bash
npm test        # vitest run: run mode only. No watch, no --ui, no --api, no browser mode.
npm run build   # tsc -b (the app and its tests), then the bundle
```

CI runs `npm ci`, `npm test` and `npm run build` in the `test` job.

- The tests run in jsdom on **views the real review function returned**:
  `src/test/fixtures/review-views.json` is built by `tests/build_review_views.py` (in the
  repository root) from an invented generation, and a pytest test holds it to a fresh build.
  Do not edit it by hand. To write it again after a deliberate change to the review API, see
  CLAUDE.md (d).
- jsdom applies no print media. The print rule is checked as text and by the marker in the
  page; a real print preview is on the W11 live-check list.

## What the review screen does

### W10 follow-ups on 15 December 2026

```text
Generate → poll status → verify notes hash → read review and expiry
                                                │
  change 5a → check existing 5b again ───────────┤
         └──→ approve GP letter again           ↓
                   decide A, B and C → finalise approved subset
                                                ↓
                check account and expiry → copy, download or print
```

- Release uses the current subject and the earliest expiry known for that job. An
  expired row drops its label, notes hash, edits and documents, including while another
  job is open. Returning to the tab rechecks wall time. A closed review is never marked
  ready. This depends on the device clock and cannot recall an earlier export.
- Budget 15 seconds for each identity or notes hash check and 35 seconds for the HTTP
  response including the body. Polling has an independent five-minute deadline.
  A decision timeout starts one recovery read. The original request can still commit.
  So a final decision that times out keeps the review read-only, tabs included, until a
  newer revision is seen (see "A decision in flight" below).
- Restoring a marked value can bring its checkbox back on the server's refusal.
  It applies only to the submitted row and values. Non-confirmable rows stay untickable.
  Added and restored rows count toward the same 60 active entries. Reconfirming an
  unchanged edit at the character limit discounts only the server's added final newline.
- Warning sentence numbers refer to the draft. A GP letter may refer to the full list
  in a rejected summary. In that case the clinician must ensure the GP gets the list.
- Before losing hand edits, compare only lines between the common ends. The comparison
  table is capped at 4 MiB. If it would exceed the limit or show over 500 changed lines,
  show the document-level warning instead. Cancel to review the saved text first.

### After Codex round 1 on PR #34 (18 December 2026)

ADR-013, "Codex round 1 on PR #34", holds the rules and the sentences, ruled in decision 44.

- **An unanswered decision holds finishing.** Every decision that cannot itself finish the review is
  recorded with its generation when it is sent (`JobDrafts.unanswered`, in `types.ts`). While one has
  no answer, Confirm on the last document and Reject where it would release are held, beside the
  sentence "An earlier decision on this review has not been answered yet...". Leaving and returning,
  another document, an editor and typed text do not touch it; a reload loses it. Its own answer clears
  it, in whichever screen hears it. An answer that says nothing keeps it, with "An earlier decision may
  still take effect..." and Try again; a view beyond its revision then asks for the unit to be decided
  again or the correction dismissed, under the medicines list, under the safety-net advice or on the
  document. A known refusal asks the same, whichever screen heard it; where its own sentence is shown,
  only the Dismiss control is added. A held final control names the units to decide again ("Check
  {units}: ...", decision 45).
- **Typed text is compared as the server releases it** (`releaseText`, `typedChanged` in `drafts.ts`):
  PART C without its banner, the end cut to one line break. Space added at the end of an old letter does
  not replace a displaced correction.
- **A clipboard failure is kept with the generation** (`JobDrafts.copyFailed`) and shown with every
  released document until a copy works, so it outlives a switch of document or leaving the review.
- **A review read checks its mount and its own request just before it is sent.** A read superseded
  before then is never sent; in StrictMode the first of the two reads is no longer sent.
- **A medicine's evidence.** A quote shows only when its own citation verified (`quote_state`). A
  citation whose quote did not match shows its lines and says so; one the notes cannot place is left out
  and counted (`cites_omitted`), and an entry whose citations are all left out says that the draft's
  citations could not be found in the notes (decision 45). A citation with any id that is not a line id is
  left out whole.

### After Codex re-check 1 on PR #34 (19 December 2026)

ADR-013, "Codex re-check 1 on PR #34", holds the rule and the sentences (decisions 47 and 48). It
replaces round 1's unanswered-decision paragraph above.

- **One rule, kept in `src/review/holds.ts`.** Every decision sent has its own record (`JobDrafts.holds`),
  which only its own answer removes, heard by whichever screen hears it. While any record is unsettled,
  or any unit carries a mark, nothing that could finish the review is sent (the document being decided is
  not held by its own mark). A refused decision, or one whose answer said nothing and a newer view then
  passed, marks its unit, an accept and a typed change included; a later decision on that unit answered
  201, wherever heard, or "Dismiss this correction" clears it. Every change is announced, and each
  mounted review screen of the generation draws itself again whole: a Dismiss frees the held controls at
  once, and a copy failure heard by a panel that has gone reaches the screen now shown.
- **What shows.** "An earlier decision on this review has not been answered yet..." only while a decision
  has no answer at all; "An earlier decision may still take effect..." while one was answered with
  nothing and no newer view has been seen (its Try again is disabled while the screen is busy). The
  medicines list's sentence now says "...whether your last decision was saved..." (R-E). Dismiss beside a
  refused medicines change leaves an open editor's rows as they are; the pending-changes rule then holds.
- **Set-aside text.** Only a change as the server would release or clean it is set aside, so an old letter
  with a space added never replaces a displaced correction (and an editor closed on such text sets
  nothing aside).
- **Duplicates while editing.** With the medicines editor open, "This medicine is in the list more than
  once." describes the editor's rows (removed rows out, added and renamed rows in, names compared as 5a
  compares them); once saved, the server's check stands.
- **Tests.** `recheck34.test.tsx` reproduces each finding; `sequence.test.tsx` drives two generations
  through every sequence of one or two of twelve core steps, from a clean start and from the last document
  refused (312), then 300 runs of 12 steps drawn uniformly and 700 drawn with weights towards the rule's
  states (seed 47 for each), and checks the rule after every step.

### After Codex re-check 2 on PR #34 (21 December 2026)

ADR-013, "Codex re-check 2 on PR #34", holds the decisions (52 and 58).

- **A stored sentence shows only on the view it describes.** A refusal about the list or a text, every
  advice notice and unit_order show only on the view they were given on: Try again, or any other view, starts
  the units again, and the unit's mark shows H3, H4 or H6 instead. "The screen shows what is recorded" and
  the other sentences kept with an answer wait for the view read after that answer; while the read is
  answered, or after one that brought nothing newer, they are not shown.
- **One correction, one hold.** A displaced correction that is also marked has one block: beside its refusal's
  own sentence only "Dismiss this correction"; otherwise "This editor closed while you were making a
  correction. ..." (never H4 or H6 as well). Its one Dismiss ends both holds. Elsewhere H5 names the unit, once.
  A 201 heard after the screen was left settles the text it saved, once a view at its revision is shown.
- **The lost-edits dialog holds everything outside it.** Both Try again buttons, and Copy, Download and Print,
  wait while it is open, as every decision control already did.
- **Duplicates are named as Python names them.** The editor's duplicate check lower-cases with
  `src/review/pyLower.ts`, Python 3.13's own str.lower as data (`pyLower.json`, written by
  `tests/build_py_lower.py`), never with the browser's toLowerCase.
- **Tests.** `recheck2pr34.test.tsx` reproduces each finding; `pyLower.test.ts` holds pyLower to Python's
  answers. `sequence.test.tsx`'s model applies review_app's reset rule, held to the real review function's
  views (the `reset_*` fixtures). Its core runs from three starts (312 becomes 468), the last the advice
  rejected and reconfirmed, and that path runs to its end. It checks the panel on screen before switching
  tabs, and after a 410 or a 401 it checks the screen's ending and that nothing more is sent.

### After Codex re-check 3 on PR #34 (21 December 2026)

ADR-013, "Codex re-check 3 on PR #34", holds the decisions (60 and 61). No sentence is new or reworded.

- **A 201 settles the text it saved when it is heard**, against the view on screen, as well as when a view is
  taken (`settleSaved` in `drafts.ts`). A late 201 no longer leaves a hold that is not true.
- **"The screen shows what is recorded" goes while the document shown holds a change that is not recorded**
  (`locallyEdited`), and returns when the change is undone. On the discharge summary the list and the advice
  count too. A confirm tick does not.
- **Every open editor closes as its text is set aside**, not when the read after it is answered, so "This editor
  closed" is true when it is said.
- **An entry being edited.** "The earlier dose is missing", "An earlier dose or frequency is given" and "Found
  in" follow the row's boxes (`stillTrueOf` in `text.ts`), by step 5a's own conditions. A warning that is still
  true stays, and none appears that the view did not give. "Confirmed by you" shows in the heading only while
  the row holds the confirmed values.
- **Tests.** `recheck3pr34.test.tsx` reproduces each finding. The sequence test is in three files that vitest
  runs side by side: `sequence.test.tsx` (the model held to the real review function, the named paths, the 468
  core runs), `sequence.uniform.test.tsx` (300 runs) and `sequence.weighted.test.tsx` (700 runs), over
  `src/test/sequence.ts`. Its model counts, names and stores a decision as review_app does (the `counted_*`
  fixtures), a named path is checked at its own steps, and a generation that expired off the screen is opened
  again and held to its ending.

### After Codex re-check 4 on PR #34 (22 December 2026)

ADR-013, "Codex re-check 4 on PR #34", holds the decisions (63 and 65). One sentence is new (H7,
`medicines.drafted_as`).

- **The draft's evidence says whose it is.** An entry shows the draft's marks, reasons and citations by its id.
  Where its name is no longer the draft's, saved or not, H7 stands above them and names the draft's medicine
  (`draft_drug` in the view, which `validate.ts` requires). "This medicine is in the list more than once." is about
  the name now on the entry, so it stands above H7.
- **A refusal about the list edit goes with that edit**, on the medicines list: see "A refusal goes with what it was
  about" below. The unit's mark stays, and H3 shows.
- **"More than once" shows on an entry changed or added by hand**, the one check that does: it describes the list
  as it now stands.
- **Tests.** `recheck4pr34.test.tsx` holds the three, on saved lists from the real review function (the `renamed` and
  `named_twice` fixtures).

### Controls and safeguards

`docs/adr/ADR-013-review-gate.md` holds the decisions; "The SPA, as built" there is the summary.
In short:

- **Three documents, five decisions.** The medicines list (5a) and the safety-net advice (5b)
  are decided where they sit in the discharge summary; then the discharge summary, the GP
  letter and the patient version. Each decision is one request, with its own attestation.
- **The gate.** Copy, Download and Print exist only where the view says `can_release`. Before that
  there is no control, no link and no clipboard call, and print shows nothing. What is
  released is the clinician's final text, byte for byte, with no banner, label or review mark.
  **The gate covers the app's own controls:** text on the screen can still be selected and
  copied by hand, before review as after it (ADR-013 decision 14).
- **Confirm needs an attestation tick; Reject does not.** The tick attests what is confirmed.
  A rejected document stays withheld. A last rejection can release other approved documents.
  Resolve edits elsewhere before finishing, including any open medicines or advice change.
  When another action closes a document or advice editor, the screen keeps the correction
  beside the current version. Check both. Edit and confirm the replacement, or select
  **Dismiss this correction** to leave the current version in place. The read-only copy
  stays visible. Simply reopening the editor or reconfirming an unchanged step cannot
  remove the hold.
  If a correction was submitted but the answer was lost, refused or missed while away,
  check the version shown against the text beside it. Decide that unit again before
  finishing elsewhere. A failed replacement keeps the original hold.
- **Identity and display.** The workspace is keyed to the signed-in subject. Requests, replies
  and release actions check the session. A change of account closes the old workspace.
  Use the checked Print button. Native print is blank outside that action. Test a real
  two-tab switch and a denied clipboard write at W11. A failed copy can leave older text
  on the clipboard. Hidden direction controls appear as markers such as `⟦U+202E⟧` in review.
  Check digits against the record before correcting a field. A saved change to medicines
  requires GP approval again and a fresh check of nonempty advice.
- **What is attested is what is sent.** A decision is built from what is on screen. Typed text
  lives in an open editor; closing the editor sets it aside, read-only (a medicines edit is
  discarded). A document that shows the clinician's edited text is confirmed again as that text.
- **Every answer belongs to its request.** A status answer, a view and a decision's answer are
  used only if they carry the job id that was asked for (and a decision's answer only if its
  revision is beyond the one sent), and an answer that arrives after its request was superseded
  changes nothing. No request follows a redirect.
- **After a lost or failed answer the screen says "cannot tell".** It never says "recorded" and
  never "not recorded": a view does not carry which request wrote what it shows. It shows what
  is recorded, with what was typed beside it, until the unit is decided again from this screen.
- **A decision in flight is kept with the generation.** If the screen is left before the answer
  comes, what was typed is set aside on return. Leaving before dispatch cancels the send.
  Reopening a generation with a final request in flight waits for that request and reads
  the latest review. If the outcome is uncertain and the revision has not advanced, the
  review stays read-only, and the tabs are disabled (CSO decision 36). **Try again** checks
  the view once. It never resends a decision. Other generations remain available. A 410 to
  the final request ends the review: nothing more is read for it.
- **A step control shows its own step.** A view is read only if each of PART A's two block
  ranges holds the block the server renders for that unit: its heading, and for the advice the
  pinned line under its label. A view that repeats a medicine's id is not read either.
- **What cannot be edited is named from the draft itself.** The view gives each block a document must
  keep with the lines it stands on, and the screen names it by the opening words of the first of them.
  It searches for nothing. A view is read only if those ranges can be right: inside the text, no two
  blocks sharing a line (PART C's pinned line is the last line of its section), and PART A's two step
  units at the same lines in both lists.
- **A refused document edit says which block, and why where the server does.** The refusal gives a block
  by its place in the view's list, and the screen checks that the block at that place is the one it says.
  If it is not, the screen shows the general sentence and reads the view again; the sentence stays
  through that read.
- **A refusal goes with what it was about.** One that describes the medicines list is cleared when the
  list on the screen changes. One about the list edit that was sent (every 413, and the four that say it could
  not be built) is cleared then and on "Discard changes" too. One that describes a document's text (every 413
  for a document does) is cleared when that text changes, on "Start this edit again" and when its editor closes;
  every message about the advice goes when the advice changes. All stay through anything else done in another
  unit; any decision that is sent clears the message on the screen. `text.ts` says which refusals those are
  (`describesTheList`, `describesTheListEdit`, `describesTheText`).
- **The screen and the review function check that they are the same version** (TI-W10-69; ADR-013, "The version
  check"). They agree on one whole number, `contract` under `rules` in `messages.json`. The screen sends it in the
  query of every review request and in the body of every decision, and compares the view's with it before any other
  field. The function refuses a request at any other number before it reads or records anything. The query says
  that the versions differ. The body is for a function from before the check: it looks at no query, but it takes no
  body with a key it does not know, so it records none of this screen's decisions.
- **What closes a review at once** is the function's refusal of the query, or a view read at another number: one
  sentence, and no "Try again". An answer to a decision whose view the screen cannot use does not, because the
  decision may have been recorded. The screen sends nothing again and reads the view once. At its own number the
  review stays open and shows what is recorded. Otherwise it closes, with "Try again" only where that read got no
  answer or the server failed it.
- **The version number:** when to raise it is in CLAUDE.md (d). Starting a generation and asking for its status
  carry no number, so an old tab can start a generation that it cannot open.
- **When a review closes, what was typed and not saved is no longer shown,** for this refusal or any other, and a
  reload loses it. To keep it readable is a task of its own, before any clinical use (decision 75).
- **Every view clears every tick.** A confirm tick on a medicine also goes when that entry
  changes: it was given against the values on screen. A tick the view itself records comes back
  whenever the entry has the view's values again, unless the clinician took it off.
- **Text is set aside one way, and its caption makes no claim.** Only what the clinician typed is
  set aside: an editor that is still as it opened sets nothing aside and replaces nothing. Every
  aside is captioned "This is what you typed. Check the screen above to see whether it was saved.":
  whether it was saved is a fact about the server the screen cannot always know.
- **One normalisation.** Whatever is sent or compared with the server is cleaned as the server
  cleans it (Python's `strip()`), never with JavaScript's `trim()`.
- **Documents come from the review view**, never from the status endpoint's `outputs`.
- **Decisions are never retried automatically.** After a refusal that a refresh could explain, the app reads the
  view once and shows what is recorded; what was typed is kept beside it, read-only. If a read
  of the view gets no answer, "Try again" sends one more read and nothing else.
- **The patient label stays in the tab.** It is in no request, storage, URL or title.
- **The notes-hash check.** The app hashes the notes as the dispatcher does (after Python's
  `str.strip()`, which is not `trim()`), keeps only the hash, and does not show a generation
  whose `input_sha256` differs or is missing. If the browser cannot compute the hash, no
  generation is started.
- **Flags.** At 60 minutes the screen says how old the drafts are and for which label. A newer
  generation in this browser is flagged; other tabs are told a job id and a time, nothing else.
- **A reload clears the list of generations.** The label and the notes hash live in memory, so
  an earlier generation cannot be opened after a reload. That is the accepted cost of keeping
  no identifier at rest (ADR-013, "Considered and rejected").

## Where things are

| File | What |
|---|---|
| `src/review/messages.json` | Every sentence the gate shows, worded by the CSO. The SPA imports it and `tests/test_review_messages.py` holds it to the server's codes, blocks, warning kinds and limits. Change a sentence only on the CSO's ruling. |
| `src/review/text.ts` | Picks a message by HTTP status **and** code, and fills it in. Names a block from its own first line. |
| `src/review/notesHash.ts` | Python's `str.strip()` and the SHA-256 the dispatcher records. |
| `src/review/ReviewScreen.tsx` | One generation's review: the view, one request per decision, the refresh after a refusal. |
| `src/review/validate.ts` | Reads an answer strictly: this screen's version number first, then the job id asked for, known values, expected types. |
| `src/review/drafts.ts` | What is typed and not sent: held to every view; the lost-answer comparison; the line diff. |
| `src/review/DocumentPanel.tsx` | One document: the draft, the editor, the decision, and the released text. |
| `src/review/MedicinesUnit.tsx`, `AdviceUnit.tsx` | The two step units, inline in the discharge summary. |
| `src/review/release.ts` | Copy, download and print. |
| `src/session.tsx`, `src/deadline.ts` | Identity and elapsed-time checks. |
| `src/review/newer.ts` | The newer-generation message between tabs. |
| `src/components/GenerateForm.tsx`, `JobStatus.tsx` | The label and notes form; the status poll and the hash check. |
| `src/api.ts` | The four calls. It keeps nothing of the status endpoint's `outputs`. |
| `src/test/` | The harness, the in-memory `BroadcastChannel`, and the fixtures. |

## Idempotency and identity

- Submit is disabled while a request is in flight.
- A fresh 202 uses the latest press time. A 200 replay uses the original press time.
  A retained key protects retries during the receipt window (24 hours here).
  After that a retry can create a new generation.
- The `Idempotency-Key` is bound to the notes and the label (ADR-013 decision 13). The app
  sends the same key again only where it cannot know whether the request reached the server:
  no answer came back, or a 2xx came back that cannot be used. After any answered refusal, and
  whenever the notes or the label change, the next attempt has a new key.
- The user's identity is taken from the verified JWT by each Lambda. The app sends no user id.

## Known

- `npm audit` reports six dev-only packages that need vite 8 and vitest 5 to clear. None is in
  the built bundle. The upgrade is its own task, because it changes how the live SPA is built.
- A custom Cognito sign-in screen is not built: the app uses the `@aws-amplify/ui-react`
  `Authenticator`.
