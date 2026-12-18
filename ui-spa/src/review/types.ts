/** The review view (GET and POST /generations/{id}/review), as src/generate/review_app.py
 *  returns it. The SPA's fixtures are built from the real function, so these types are
 *  checked against real views by the tests. */

export const UNIT_5A = 'reconcile_medications';
export const UNIT_5B = 'select_safety_net';
export const DOCS = ['part_a', 'part_b', 'part_c'] as const;
export type DocKey = (typeof DOCS)[number];
export type StepKey = typeof UNIT_5A | typeof UNIT_5B;
export type UnitKey = StepKey | DocKey;

export type Recorded = 'accepted_unchanged' | 'edited' | 'rejected';
export interface UnitState { action: Recorded; seq: number }

export const TEXT_FIELDS = ['drug', 'dose', 'route', 'frequency', 'previous_dose', 'previous_frequency'] as const;
export type TextField = (typeof TEXT_FIELDS)[number];

/** The review's own mark (W10 PR B, R2): an entry the draft wrote with something no clinician
 *  could have typed into the same box. It is never confirmed: the entry is changed or removed. */
export const MARK_NOT_TYPABLE = 'not_typable';

/** One citation the server lets the screen show (Codex round 1 on PR #34, finding 6). `quote` is a
 *  string exactly when `quote_state` is "shown": the citation verified. "did_not_match": its lines
 *  exist but its quote is not in them. "not_kept": any other citation shown by its lines alone. */
export type QuoteState = 'shown' | 'did_not_match' | 'not_kept';
export interface Cite { role: string; lines: string[] | null; quote: string | null; quote_state: QuoteState }

export interface Entry {
  entry_id: string | null;
  drug: string | null;
  tag: string;
  dose: string | null;
  route: string | null;
  frequency: string | null;
  previous_dose: string | null;
  previous_frequency: string | null;
  marks: string[];
  /** The fields that hold the review's mark, by name; empty unless `marks` has it. Each of
   *  those values is given as the draft wrote it, not stripped. */
  not_typable_fields: string[];
  clinician: null | 'confirmed' | 'edited' | 'added';
  cites: Cite[];
  /** How many of the draft's citations for this entry the server left out: none of their lines
   *  is a line of the notes (finding 6). */
  cites_omitted: number;
  failsafe_reasons: string[];
  checks: string[];
}

export interface MedicinesUnit {
  sha256: string;
  state: UnitState | null;
  edited: boolean;
  discharge_status: string;
  entries: Entry[];
  unresolved: number[];
}

export interface AdviceUnit {
  sha256: string;
  state: UnitState | null;
  edited: boolean;
  pinned_line: string | null;
  advice_text: string;
  /** False when the draft's advice could not have been typed here: it is edited or rejected. */
  can_confirm: boolean;
}

/** Lines of a document's `text` exactly as the view sends it: 0-based, the end exclusive. */
export interface BlockRange { start_line: number; end_line: number }

/** A block a document's final text must keep, by the server's fixed word for it, and the lines it
 *  stands on in the draft (W10 PR B2). PART C's are counted with its banner, which is in `text`. */
export interface RequiredBlock extends BlockRange { block: string }

export interface DocumentUnit {
  sha256: string;
  state: UnitState | null;
  /** The generated draft. Never the reviewed text. */
  text: string;
  text_label: string;
  required_blocks: RequiredBlock[];
  /** The clinician's final text, once this document is decided and not rejected. It is
   *  NOT a licence to release: only `can_release` is (ADR-013 decisions 5 and 14). */
  final_text: string | null;
  can_release: boolean;
  blocks?: Record<StepKey, BlockRange>;
  banner?: string;
}

export interface Warning { part: string; heading: string; kind: string; sentence: number | null }

export interface ReviewView {
  ok: true;
  job_id: string;
  review_rev: number;
  finalised: boolean;
  finalised_at: string | null;
  expires_at: number;
  generated_on: string;
  completed_at: string | null;
  documents_open: boolean;
  units: {
    reconcile_medications: MedicinesUnit;
    select_safety_net: AdviceUnit;
    part_a: DocumentUnit;
    part_b: DocumentUnit;
    part_c: DocumentUnit;
  };
  warnings: Warning[];
}

/** One row of the medicines editor. `key` is stable for React; `entry_id` is null for an
 *  entry the clinician added. */
export interface Row {
  key: string;
  /** A refusal identified this exact edited value as a restored, confirmable mark. */
  restoredFor?: string;
  entry_id: string | null;
  drug: string;
  tag: string;
  dose: string;
  route: string;
  frequency: string;
  previous_dose: string;
  previous_frequency: string;
  confirmed: boolean;
  /** What the entry's values were when its confirm tick was given (a normalised snapshot),
   *  or null with no tick. A tick is kept only while the entry still has those values
   *  (Codex re-check 1, finding 1). */
  tickedFor: string | null;
  removed: boolean;
  /** The clinician took this entry's tick off. It stays off until the clinician ticks it
   *  again, or the editor starts again from a new view: a field edit, typing a value back,
   *  putting the entry back and closing the editor do not bring the view's own tick back
   *  over it (Codex re-check 3, finding 2). */
  unticked?: boolean;
}

/** A pending medicines edit. `editing`: the editor is open. A CLOSED editor holds no field
 *  edit: closing discards them, and only the confirm ticks, which stay on screen, are kept
 *  (Codex round 1, finding 2). `base`: the hash of the list it was made against. */
export interface MedicinesDraft { status: string; rows: Row[]; editing: boolean; base: UnitBase }

/** What a step unit's draft was made against: the unit's hash, and its recorded decision
 *  ("seq:action", or "" for none). A newer recorded decision can leave the hash as it was
 *  (Codex re-check 1, finding 8). */
export interface UnitBase { sha: string; decision: string; medicines?: string }

/** What is in an editor, and what the editor opened with. Only a difference between the two
 *  is something the clinician typed (Codex re-check 3, findings 3 and 5). */
/** `banner`: PART C's draft banner, which the server takes off the front of a PART C text before it
 *  releases it (review_render.final_document); absent for any other unit. */
export interface Typed { text: string; opened: string; banner?: string }

/** Advice being typed in an OPEN editor, what the editor opened with, and what it was typed
 *  against. */
export interface AdviceDraft extends Typed { base: UnitBase }

/** A document being typed in an OPEN editor, and what it was typed against: its own hash
 *  and both step units' (a step change can leave a document's rendered hash as it was,
 *  round 1 finding 12), and the document's recorded decision (a newer saved edit leaves
 *  all three hashes as they were, re-check 1 finding 8). */
export interface DocDraft extends Typed { base: { doc: string; s5a: string; s5b: string; decision: string } }

/**
 * A decision whose answer did not settle it: no answer came back (`lost`), the server
 * failed or sent something nobody can read (`failed`), or the server refused it with a
 * code that wrote nothing (`refused`). It is kept with the generation, so that leaving
 * and coming back cannot lose it, and it stays until the unit is decided again from this
 * screen. After `lost` and `failed` the screen says only that it cannot tell: a view does
 * not carry which request wrote what it shows, or on what base, so no later view is
 * compared with what was sent (Codex re-check 2, findings 2 and 4; the CSO's ruling 2 of
 * 6 Dec 2026).
 */
export interface Recovery {
  kind: 'lost' | 'failed' | 'refused';
  /** For `refused`: the refusal's own sentence. */
  said: string;
}

/**
 * A decision that has been SENT and whose answer has not been heard (Codex re-check 2,
 * finding 3). It is stored with the generation before the POST is awaited, and goes when
 * the answer is heard in the mount that sent it, or when the unit is decided again. If
 * the screen is left first, no screen will hear that answer: on return what was typed is
 * set aside as typed, never as "not saved" (`left` marks that this has been done).
 */
export interface InFlight {
  /** For an edit of a document or of the advice: the text that was sent, and what its
   *  editor opened with. */
  typed?: Typed;
  left?: true;
}

/** Text the clinician typed that is no longer in an editor: set aside, read-only. Its
 *  caption makes no claim about whether it was saved (the CSO's decision C of 7 Dec 2026:
 *  that is a fact about the server the screen cannot always know). Until then it carried
 *  `saved: 'no' | 'unknown'`, to choose between two captions. */
export interface Unsent {
  text: string;
  /** An automatically closed editor requires dismissal or a replacement.
   *  A submitted correction with no clear outcome requires a fresh decision
   *  on its own unit before another unit can release the previous version. */
  needsReview?: 'displaced' | 'submitted';
}

/** What the clinician has typed and not sent, for ONE generation (ruling a5: keyed by
 *  job id, never shown or sent under another). There is no draft that is not on screen:
 *  a draft is in an open editor, or it has been set aside into `unsent`, or it is gone. */
/**
 * A DECISION THIS TAB SENT AND HAS NOT HEARD ANSWERED (Codex round 1 on PR #34, finding 1; the 8 Dec rule:
 * the design, not the path). One per unit, made at dispatch for every decision that cannot itself finish
 * the review (one that can is `finishing`). While one is open, no decision that could finish the review is
 * sent, whatever happens to typed text, an editor, the document shown or the screen. It lives in JobDrafts,
 * which the app keeps for the life of the tab: leaving the review and returning keeps it; a reload loses
 * it (decision 19, Part 3c, open).
 */
export interface Unanswered {
  /** The review_rev the decision was sent at: a view beyond it shows the write can no longer happen. */
  revision: number;
  action: string;
  /** "waiting": no answer yet. "unknown": an answer that did not say whether it was recorded (none came,
   *  the server failed, it could not be read, or a 401 after dispatch). */
  outcome: 'waiting' | 'unknown';
  /** The decision carried a typed change: that text is set aside for a fresh decision instead. */
  typedChange: boolean;
  /** Resolves when the answer comes, heard by whichever screen sent it. */
  settled: Promise<void>;
}

export interface JobDrafts {
  medicines?: MedicinesDraft;
  advice?: AdviceDraft;
  documents: Partial<Record<DocKey, DocDraft>>;
  unsent: Partial<Record<UnitKey, Unsent>>;
  recovery: Partial<Record<UnitKey, Recovery>>;
  inFlight: Partial<Record<UnitKey, InFlight>>;
  /** Finding 1: the decisions sent and not heard answered. */
  unanswered: Partial<Record<UnitKey, Unanswered>>;
  /** Finding 1: a unit whose last decision was refused, or whose outcome a newer view left unclear, and
   *  which carried no typed change: decided again or dismissed before the review can finish. */
  redecide: Partial<Record<UnitKey, true>>;
  /** A decision that could release documents. Wait for the request on return.
   *  If its outcome is uncertain, keep the original revision read-only.
   *  `waiting` resolves true when the answer was a 410: the review has ended,
   *  and a screen waiting for the answer does not read it again. */
  finishing?: { revision: number; waiting?: Promise<boolean> };
  /** A copy to the clipboard failed and none has worked since (Codex round 1 on PR #34, finding 8).
   *  Kept with the generation, not the panel: the clipboard is one for every document. */
  copyFailed?: true;
}

export function emptyDrafts(): JobDrafts {
  return { documents: {}, unsent: {}, recovery: {}, inFlight: {}, unanswered: {}, redecide: {} };
}
