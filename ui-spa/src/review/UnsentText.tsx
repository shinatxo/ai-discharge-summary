import { M } from './text';
import type { Unsent } from './types';

/**
 * Text the clinician typed that is no longer in an editor: shown read-only so it is not
 * lost, never sent. The caption "It was not saved." is shown only where that is known.
 * After a lost or failed answer that left it open, the caption says only that this is what
 * was typed, and points at the screen for whether it was saved (Codex round 1, finding 8;
 * CSO ruling 3 of 5 Dec 2026).
 */
export function UnsentText({ unsent, title }: { unsent: Unsent | undefined; title?: string }) {
  if (!unsent) return null;
  return (
    <div className="unsent">
      {title && <p><strong>{title}</strong></p>}
      <p>{unsent.saved === 'no' ? M.screen.unsent : M.screen.unsent_unknown}</p>
      <pre className="doc-text">{unsent.text}</pre>
    </div>
  );
}
