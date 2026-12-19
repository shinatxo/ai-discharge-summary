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
export function UnsentText({ unsent, title, busy, onDismiss }: {
  unsent: Unsent | undefined; title?: string; busy?: boolean; onDismiss?: () => void;
}) {
  if (!unsent) return null;
  const pending = unsent.needsReview === 'displaced' && onDismiss;
  return (
    <div className="unsent">
      {title && <p><strong>{title}</strong></p>}
      <p>{M.screen.unsent_unknown}</p>
      {pending && <p className="warn" role="alert">{M.screen.displaced_text}</p>}
      <pre className="doc-text">{visibleDirection(unsent.text)}</pre>
      {pending && (
        <button type="button" className="secondary" disabled={busy}
          onClick={() => {
            delete unsent.needsReview;
            onDismiss();
          }}>{M.buttons.discard_aside}</button>
      )}
    </div>
  );
}
