import { M } from './text';
import { visibleDirection } from './hidden';
import type { Unsent } from './types';

/**
 * Text the clinician typed that is no longer in an editor: shown read-only so it is not
 * lost, never sent. Its caption says what it is and points at the screen for whether it was
 * saved; it never says it was saved or that it was not (the CSO's decision C of 7 Dec 2026:
 * that is a fact about the server the screen cannot always know). Until then a second
 * caption, "Your unsent text is below. It was not saved.", was shown where the screen
 * judged it known; three rounds of review each found a path on which it was wrong.
 */
export function UnsentText({ unsent, title }: { unsent: Unsent | undefined; title?: string }) {
  if (!unsent) return null;
  return (
    <div className="unsent">
      {title && <p><strong>{title}</strong></p>}
      <p>{M.screen.unsent_unknown}</p>
      <pre className="doc-text">{visibleDirection(unsent.text)}</pre>
    </div>
  );
}
