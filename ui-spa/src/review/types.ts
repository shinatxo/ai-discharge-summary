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

export interface MedicinesDraft { status: string; rows: Row[] }

/** What the clinician has typed and not sent, for ONE generation (ruling a5: keyed by
 *  job id, never shown or sent under another). */
export interface JobDrafts {
  medicines?: MedicinesDraft;
  advice?: string;
  documents: Partial<Record<DocKey, string>>;
  /** Text a refused or overtaken request left behind: shown read-only, never sent. */
  unsent: Partial<Record<UnitKey, string>>;
}

export function emptyDrafts(): JobDrafts {
  return { documents: {}, unsent: {} };
}
