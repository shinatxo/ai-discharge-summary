import { describe, expect, it } from 'vitest';

import { viewOf } from '../test/harness';
import { CORE, FINISHING_PATHS, STARTS, apply, decisions, fixed, reached, realView, report, resetReached, run, stateOf, viewAt } from '../test/sequence';
import type { Job, Outcome, State } from '../test/sequence';
import { UNIT_5A, UNIT_5B } from './types';

/** The core of the sequence test, and its model held to the real review function. test/sequence.ts says what the test is;
 *  the random parts are sequence.uniform.test.tsx and sequence.weighted.test.tsx. */

describe('the sequence test\u2019s model of the server is review_app\u2019s (Codex re-check 2 on PR #34, finding 4)', () => {
  it('each step decision keeps and drops what the real review function keeps and drops, and the finishing path finishes', () => {
    const base = viewOf('two_documents_decided');
    const job = { base } as Job;
    const modelled = (s: State) => ({ units: decisions(s.units), open: viewAt(job, s).documents_open, finalised: s.finalised });
    const start = stateOf(base);
    let s = apply(start, UNIT_5B, 'reject', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_advice_rejected'));
    s = apply(s, UNIT_5B, 'accept', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_advice_reconfirmed'));
    s = apply(s, 'part_c', 'reject', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_finished'));
    expect(modelled(apply(start, UNIT_5A, 'reject', undefined, base))).toEqual(realView('reset_medicines_rejected'));
    expect(modelled(apply(start, UNIT_5A, 'edit', undefined, base))).toEqual(realView('reset_medicines_changed'));
    expect(modelled(apply(start, UNIT_5B, 'edit', undefined, base))).toEqual(realView('after_step_edit'));
  });

  it('the finishing path through a step rejection, held by a record with no answer and by another unit\u2019s mark, then finished', async () => {
    resetReached();
    for (const path of FINISHING_PATHS) {
      const out = await run(fixed(path.steps), `finishing path (${path.name})`);
      expect(out.problems, path.name).toEqual([]);
      expect(out.finalised, path.name).toBe(true);
    }
    // Held on the way, as the paths say: by a record with no answer (H1) and by another unit's mark (H5).
    expect([reached.finishing, reached.h1, reached.h5].every((n) => n > 0)).toBe(true);
  }, 120_000);
});

describe('finding 1\u2019s class, through sequences of steps (decisions 48 and 49)', () => {
  it('core: every sequence of one or two of the twelve core steps, from a clean start, from C refused and from the advice rejected and reconfirmed, keeps (b) and (c), and H1, H2 and H5 exactly when true', async () => {
    const started = performance.now();
    resetReached();
    const outcomes: Outcome[] = [];
    for (const start of STARTS) {
      for (const a of CORE) {
        outcomes.push(await run(fixed([...start.steps, a]), `core ${outcomes.length + 1} (${start.name})`));
        for (const b of CORE) outcomes.push(await run(fixed([...start.steps, a, b]), `core ${outcomes.length + 1} (${start.name})`));
      }
    }
    expect(outcomes.length).toBe(STARTS.length * 156);
    expect(report('core', outcomes, started)).toBe('');
    // The runs reached every state the checks are about.
    for (const [what, n] of Object.entries(reached)) if (what !== 'outOfOrder') expect(n, what).toBeGreaterThan(0);
  }, 600_000);
});
