import { M } from './text';
import type { Unsent } from './types';

/**
 * Text the clinician typed that is no longer in an editor: shown read-only so it is not
 * lost, never sent. The caption "It was not saved." is shown only where that is known.
 * After a lost answer that left it open, the text is shown with no claim about it, beside
 * the sentence that says so (Codex round 1, finding 8).
 */
export function UnsentText({ unsent, title }: { unsent: Unsent | undefined; title?: string }) {
  if (!unsent) return null;
  return (
    <div className="unsent">
      {title && <p><strong>{title}</strong></p>}
      {unsent.saved === 'no' && <p>{M.screen.unsent}</p>}
      <pre className="doc-text">{unsent.text}</pre>
    </div>
  );
}
