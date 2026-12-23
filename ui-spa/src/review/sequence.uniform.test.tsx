import { describe, expect, it } from 'vitest';

import { RANDOM_LENGTH, SEED, UNIFORM_RUNS, drawnUniformly, fixed, mulberry32, reached, report, resetReached, run } from '../test/sequence';
import type { Outcome } from '../test/sequence';

/** Random part one of the sequence test, in a file of its own so that it runs beside the others (decision 61, ruling 6). test/sequence.ts says what the test is. */

describe('finding 1\u2019s class, through sequences of steps (decisions 48 and 49)', () => {
  it(`random part one: ${UNIFORM_RUNS} sequences of ${RANDOM_LENGTH} steps drawn uniformly from every step, seed ${SEED}`, async () => {
    const started = performance.now();
    const rand = mulberry32(SEED);
    resetReached();
    const outcomes: Outcome[] = [];
    for (let i = 0; i < UNIFORM_RUNS; i += 1) {
      const steps = Array.from({ length: RANDOM_LENGTH }, () => drawnUniformly(rand));
      outcomes.push(await run(fixed(steps), `uniform run ${i + 1}`));
    }
    expect(report('random part one (uniform)', outcomes, started)).toBe('');
    for (const [what, n] of Object.entries(reached)) expect(n, what).toBeGreaterThan(0);
  }, 1_800_000);
});
