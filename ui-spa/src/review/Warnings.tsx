import { M, fmt, warningHeading } from './text';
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
 */
export function Warnings({ doc, docText, warnings }: Props) {
  const mine = warnings.filter((w) => w.part === PART[doc]);
  const kinds = M.warnings.kinds as Record<string, string>;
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
            const text = kinds[w.kind] ?? w.kind;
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
