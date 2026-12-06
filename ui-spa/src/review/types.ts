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

export interface Cite { role: string; lines: string[] | null; quote: string | null }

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
  clinician: null | 'confirmed' | 'edited' | 'added';
  cites: Cite[];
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
}

export interface BlockRange { start_line: number; end_line: number }

export interface DocumentUnit {
  sha256: string;
  state: UnitState | null;
  /** The generated draft. Never the reviewed text. */
  text: string;
  text_label: string;
  required_blocks: string[];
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
export interface UnitBase { sha: string; decision: string }

/** What is in an editor, and what the editor opened with. Only a difference between the two
 *  is something the clinician typed (Codex re-check 3, findings 3 and 5). */
export interface Typed { text: string; opened: string }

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
  /** The text that was sent, as the server would store it for that unit. */
  sentAs?: string;
  left?: true;
}

/** Text the clinician typed that is no longer in an editor: set aside, read-only, never
 *  sent. `saved`: 'no' when it is known not to be recorded (it was never sent, or the
 *  server refused it with a code that wrote nothing); 'unknown' after a lost or failed
 *  answer, and after an answer no screen heard, where the screen makes no claim about it
 *  (round 1 finding 8; re-check 2 finding 3). */
export interface Unsent { text: string; saved: 'no' | 'unknown' }

/** What the clinician has typed and not sent, for ONE generation (ruling a5: keyed by
 *  job id, never shown or sent under another). There is no draft that is not on screen:
 *  a draft is in an open editor, or it has been set aside into `unsent`, or it is gone. */
export interface JobDrafts {
  medicines?: MedicinesDraft;
  advice?: AdviceDraft;
  documents: Partial<Record<DocKey, DocDraft>>;
  unsent: Partial<Record<UnitKey, Unsent>>;
  recovery: Partial<Record<UnitKey, Recovery>>;
  inFlight: Partial<Record<UnitKey, InFlight>>;
  /**
   * For each unit, the texts this screen SENT whose answer it did not hear: lost, failed,
   * unreadable, or never heard because the screen was left. Each is kept as the server
   * would store it for that unit. The write can land after any read, so such a text is
   * never captioned "It was not saved.", whatever the view on screen shows (Codex re-check
   * 4, finding 1). A unit's texts are cleared by its next 201: that request was made at
   * the newest revision, so an earlier one either was recorded before it, and the 201's
   * view shows it, or can never be recorded, because its revision is behind.
   */
  unheard: Partial<Record<UnitKey, string[]>>;
}

export function emptyDrafts(): JobDrafts {
  return { documents: {}, unsent: {}, recovery: {}, inFlight: {}, unheard: {} };
}
