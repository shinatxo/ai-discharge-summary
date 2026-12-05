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
  removed: boolean;
}

/** A pending medicines edit. `editing`: the editor is open. A CLOSED editor holds no field
 *  edit: closing discards them, and only the confirm ticks, which stay on screen, are kept
 *  (Codex round 1, finding 2). `base`: the hash of the list it was made against. */
export interface MedicinesDraft { status: string; rows: Row[]; editing: boolean; base: string }

/** Advice being typed in an OPEN editor, and the hash of the advice it was typed against. */
export interface AdviceDraft { text: string; base: string }

/** A document being typed in an OPEN editor, and the hashes it was typed against: its own
 *  and both step units'. A step change can leave a document's rendered hash as it was
 *  (finding 12), so all three are kept. */
export interface DocDraft { text: string; base: { doc: string; s5a: string; s5b: string } }

/** Text the clinician typed that is no longer in an editor: set aside, read-only, never
 *  sent. `saved`: 'no' when it is known not to be recorded; 'unknown' when a lost answer
 *  left that open, in which case the screen makes no claim about it (finding 8). */
export interface Unsent { text: string; saved: 'no' | 'unknown' }

/** What the clinician has typed and not sent, for ONE generation (ruling a5: keyed by
 *  job id, never shown or sent under another). There is no draft that is not on screen:
 *  a draft is in an open editor, or it has been set aside into `unsent`, or it is gone. */
export interface JobDrafts {
  medicines?: MedicinesDraft;
  advice?: AdviceDraft;
  documents: Partial<Record<DocKey, DocDraft>>;
  unsent: Partial<Record<UnitKey, Unsent>>;
}

export function emptyDrafts(): JobDrafts {
  return { documents: {}, unsent: {} };
}
