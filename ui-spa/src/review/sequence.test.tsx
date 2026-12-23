import { describe, expect, it } from 'vitest';

import { viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { CORE, FINISHING_PATHS, Run, STARTS, apply, decisions, fixed, reached, realView, report, resetReached, run, stateOf, viewAt } from '../test/sequence';
import type { Action, Job, Outcome, State } from '../test/sequence';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { UnitKey } from './types';

/** The core of the sequence test, and its model held to the real review function. test/sequence.ts says what the test is;
 *  the random parts are sequence.uniform.test.tsx and sequence.weighted.test.tsx. */

describe('the sequence test\u2019s model of the server is review_app\u2019s (Codex re-check 2 on PR #34, finding 4)', () => {
  const base = viewOf('two_documents_decided');
  const modelled = (s: State) => {
    const v = viewAt({ base } as Job, s);
    return { rev: v.review_rev, units: decisions(s.units), finals: DOCS.map((d) => v.units[d].final_text), open: v.documents_open, finalised: v.finalised };
  };

  it('each step decision keeps and drops what the real review function keeps and drops, and the finishing path finishes', () => {
    const start = stateOf(base);
    let s = apply(start, UNIT_5B, 'reject', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_advice_rejected'));
    s = apply(s, UNIT_5B, 'accept', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_advice_reconfirmed'));
    s = apply(s, 'part_c', 'reject', undefined, base);
    expect(modelled(s)).toEqual(realView('reset_finished'));
    expect(modelled(apply(start, UNIT_5A, 'reject', undefined, base))).toEqual(realView('reset_medicines_rejected'));
    expect(modelled(apply(start, UNIT_5A, 'edit', undefined, base))).toEqual(realView('reset_medicines_changed'));
    expect(modelled(apply(start, UNIT_5B, 'edit', { advice: 'Come back if you feel worse.' }, base))).toEqual(realView('after_step_edit'));
  });

  // Codex re-check 3 on PR #34, finding 6. Each is a list of decisions from two_documents_decided, and after each the
  // view the real review function answered with.
  const DOSE = { discharge_status: 'listed', entries: [{ dose: '250mg' }] };
  const AGAIN: { name: string; steps: [UnitKey, Action, unknown, ViewName][] }[] = [
    { name: 'a dose changed, the advice confirmed, the list confirmed: each counter goes on, and the list stays "edited"', steps: [
      [UNIT_5A, 'edit', DOSE, 'reset_medicines_changed'], [UNIT_5B, 'accept', undefined, 'counted_advice_confirmed'],
      [UNIT_5A, 'accept', undefined, 'counted_medicines_confirmed']] },
    { name: 'the letter rejected, then accepted: the draft is accepted, not the correction it had', steps: [
      ['part_b', 'reject', undefined, 'counted_letter_rejected'], ['part_b', 'accept', undefined, 'counted_letter_accepted']] },
    { name: 'the letter typed back to the draft is accepted unchanged', steps: [
      ['part_b', 'edit', { text: base.units.part_b.text }, 'counted_letter_typed_back']] },
    { name: 'the advice changed, confirmed, and typed back to the draft', steps: [
      [UNIT_5B, 'edit', { advice: 'Come back if you feel worse.' }, 'after_step_edit'],
      [UNIT_5B, 'accept', undefined, 'counted_advice_edited_confirmed'],
      [UNIT_5B, 'edit', { advice: base.units[UNIT_5B].advice_text }, 'counted_advice_typed_back']] },
  ];
  it.each(AGAIN)('decided again: $name', ({ steps }) => {
    let s = stateOf(base);
    for (const [unit, action, edit, real] of steps) {
      s = apply(s, unit, action, edit, base);
      expect(modelled(s), real).toEqual(realView(real));
    }
  });

  it('a letter typed over the draft is kept as typed, and recorded as edited', () => {
    const before = viewOf('one_document_decided');
    const typed = (base.units.part_b.final_text as string).trimEnd();
    expect(typed).not.toBe(before.units.part_b.text.trimEnd());
    expect(modelled(apply(stateOf(before), 'part_b', 'edit', { text: typed }, before))).toEqual(realView('two_documents_decided'));
  });

  it('another writer moves the revision on only by a decision review_app would take', async () => {
    const r = new Run();
    await r.start();
    const job = r.jobs[0];
    const start = job.server;
    await r.step({ kind: 'reread' });
    expect(decisions(job.server.units).part_a).toBe('accepted_unchanged:2');               // PART A accepted once more
    // Refused by the server (unit_order), or the end of the review: there is no such write.
    const rejected = apply(start, UNIT_5B, 'reject', undefined, base);
    const last = { ...apply(start, 'part_c', 'reject', undefined, base), finalised: false };
    last.units.part_a = null;
    for (const state of [rejected, last]) {
      job.server = state;
      await r.step({ kind: 'reread' });
      expect(job.server).toBe(state);
    }
  });

  // Codex re-check 3 on PR #34, finding 7: decided in one generation, the other opened, then the first one's 410. The
  // ending is the first one's, so it is asserted there: opened again, it says so, shows no draft, and asks for nothing.
  it('a generation that expires while the other is on screen is opened again, and held to its ending', async () => {
    resetReached();
    const out = await run(fixed([{ kind: 'decide', unit: 'part_c', action: 'reject' }, { kind: 'generation' },
      { kind: 'answer', reply: '410', pick: 'oldest' }]), 'expired away');
    expect(out.problems).toEqual([]);
    expect(reached.expiredAway).toBe(1);
  });

  it('the finishing path through a step rejection, held by a record with no answer and by another unit\u2019s mark, then finished', async () => {
    resetReached();
    for (const path of FINISHING_PATHS) {
      // Held on the way, as the path says, at that very step (`here`): by a record with no answer (H1), or by another
      // unit's mark (H5), with nothing sent; then sent, and finished.
      const out = await run(fixed(path.steps), `finishing path (${path.name})`);
      expect(out.problems, path.name).toEqual([]);
      expect(out.finalised, path.name).toBe(true);
    }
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
    // The runs reached every state the checks are about; a core sequence has one answer waiting at a time in one
    // generation, and no 410.
    for (const [what, n] of Object.entries(reached)) if (what !== 'outOfOrder' && what !== 'expiredAway') expect(n, what).toBeGreaterThan(0);
  }, 600_000);
});
