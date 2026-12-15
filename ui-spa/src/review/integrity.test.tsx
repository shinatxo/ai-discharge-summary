import { fireEvent, screen } from '@testing-library/react';
import { expect, it } from 'vitest';

import { startApp, viewOf } from '../test/harness';
import { reconcile, unitBaseOf } from './drafts';
import { hasDirectionControl, shown, typed } from './hidden';
import { M } from './text';
import { emptyDrafts, UNIT_5A, UNIT_5B } from './types';
import { readView } from './validate';

it('reveals every direction control without reversing digits or losing ordinary script', () => {
  for (const c of '\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069') {
    const raw = 'دواء ' + c + '12 mg';
    expect(hasDirectionControl(raw)).toBe(true);
    expect(shown(raw)).toMatch(/^دواء ⟦U\+[A-F0-9]{4}⟧12 mg$/);
    expect(typed(shown(raw))).toBe(raw);
    expect(typed(shown(raw).replace(/⟦.*⟧/, ''))).toBe('دواء 12 mg');
  }
});

it('stops a misleading label or source before dispatch', () => {
  startApp();
  const label = screen.getByLabelText(M.screen.label_field);
  const notes = screen.getByLabelText(/Ward-round notes/);
  const submit = screen.getByRole('button', { name: M.buttons.generate }) as HTMLButtonElement;
  for (const [field, other] of [[label, notes], [notes, label]]) {
    fireEvent.change(other, { target: { value: 'Example' } });
    fireEvent.change(field, { target: { value: 'Example \u202e12' } });
    expect(submit.disabled).toBe(true);
    expect(screen.getByText(M.screen.input_direction)).toBeTruthy();
    fireEvent.change(field, { target: { value: 'Example 12' } });
    expect(submit.disabled).toBe(false);
  }
});

it('refuses even a release view carrying hidden direction marks in a final', () => {
  const v = viewOf('finalised_mixed');
  expect(readView(v, v.job_id)).not.toBeNull();
  v.units.part_a.final_text = '\u202e12 mg';
  expect(readView(v, v.job_id)).toBeNull();
});

it('sets an open advice edit aside when only the medicine list changed', () => {
  const v = viewOf('fresh');
  const drafts = emptyDrafts();
  drafts.advice = { base: unitBaseOf(v, UNIT_5B), opened: '', text: 'Check the old dose' };
  v.units[UNIT_5A].sha256 = 'a'.repeat(64);
  reconcile(drafts, v);
  expect(drafts.advice).toBeUndefined();
  expect(drafts.unsent[UNIT_5B]?.text).toBe('Check the old dose');
});
