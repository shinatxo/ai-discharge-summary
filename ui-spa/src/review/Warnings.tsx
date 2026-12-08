import { M, fmt, warningHeading, warningText } from './text';
import type { DocKey, Warning } from './types';

interface Props {
  doc: DocKey;
  docText: string;
  warnings: Warning[];
}

const PART: Record<DocKey, string> = { part_a: 'A', part_b: 'B', part_c: 'C' };

/**
 * The review warnings of one document (CSO ruling a3). PART C's draft banner tells the
 * clinician "{n} review warnings", so the screen shows where they are: the heading as the
 * document prints it, the sentence number where there is one, and the kind in plain
 * words. They are screening checks, and the screen says so whether or not there are any.
 *
 * A kind or a heading this app does not know is never shown as the server sent it: the
 * kind gets one fixed sentence and the heading reads "this document" (Codex round 1,
 * finding 9).
 */
export function Warnings({ doc, docText, warnings }: Props) {
  const mine = warnings.filter((w) => w.part === PART[doc]);
  return (
    <aside className="warnings" aria-label="review warnings">
      <p>
        <strong>{mine.length ? fmt(M.warnings.heading, { n: mine.length }) : M.warnings.none}</strong>
        {' '}{M.warnings.caveat}
      </p>
      {mine.length > 0 && (
        <ul>
          {mine.map((w, i) => {
            const heading = warningHeading(w.part, w.heading, docText);
            const text = warningText(w.kind);
            return (
              <li key={i}>
                {typeof w.sentence === 'number'
                  ? fmt(M.warnings.row, { heading, n: w.sentence, text })
                  : fmt(M.warnings.row_no_sentence, { heading, text })}
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
