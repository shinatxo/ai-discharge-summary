import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import css from '../styles.css?raw';
import { FakeApi, TITLES, fixtures, openReview, openTab, sha256Hex, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { authSession, otherClinician, pendingSession } from '../test/session';
import { M } from './text';
import { DOCS } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * THE GATE, on the SPA side (HAZ-04; ADR-013 decisions 5 and 14).
 *
 * Before the view says `can_release` for a document there is no copy control, no download
 * control, no link to a blob or data URL, no clipboard call and no print marker, in any
 * state the review function can return, on any of the three documents, whatever the
 * clinician clicks. A final text being present is not a licence: several of these states
 * hold one. After the flip, what leaves is the final text byte for byte, and its SHA-256
 * is the REV# item's `rev_final_sha256`.
 */

const LABEL = 'BED-4-ZZ';
const spies = {
  writeText: vi.fn(async (_text: string) => undefined),
  write: vi.fn(async () => undefined),
  execCommand: vi.fn(() => true),
  createObjectURL: vi.fn((_blob: Blob) => 'blob:test'),
  revokeObjectURL: vi.fn(),
  anchorClick: vi.fn(),
  print: vi.fn(),
};
let downloads: { name: string; href: string }[] = [];

beforeEach(() => {
  for (const spy of Object.values(spies)) spy.mockClear();
  downloads = [];
  vi.spyOn(window, 'print').mockImplementation(spies.print);
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true, value: { writeText: spies.writeText, write: spies.write },
  });
  document.execCommand = spies.execCommand as unknown as typeof document.execCommand;
  URL.createObjectURL = spies.createObjectURL as unknown as typeof URL.createObjectURL;
  URL.revokeObjectURL = spies.revokeObjectURL as unknown as typeof URL.revokeObjectURL;
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click(this: HTMLAnchorElement) {
    downloads.push({ name: this.download, href: this.href });
    spies.anchorClick();
  });
});

function nothingCanLeave(): void {
  expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
  expect(screen.queryByRole('button', { name: M.buttons.download })).toBeNull();
  expect(screen.queryByRole('button', { name: M.buttons.print })).toBeNull();
  expect(document.querySelector('a[download]')).toBeNull();
  expect(document.querySelector('[href^="blob:"], [href^="data:"]')).toBeNull();
  expect(document.querySelector('[data-print]')).toBeNull();
  expect(spies.writeText).not.toHaveBeenCalled();
  expect(spies.write).not.toHaveBeenCalled();
  expect(spies.execCommand).not.toHaveBeenCalled();
  expect(spies.createObjectURL).not.toHaveBeenCalled();
  expect(spies.anchorClick).not.toHaveBeenCalled();
  expect(spies.print).not.toHaveBeenCalled();
}

/** Click every enabled control of the review, as a clinician hunting for a way out
 *  would. Every POST is answered `unit_order` so the state under test does not move. */
function clickEverything(api: FakeApi): void {
  api.onPostReview = () => ({ status: 409, body: { ok: false, error: 'unit_order' } });
  const review = document.querySelector('.review') as HTMLElement;
  for (let round = 0; round < 2; round += 1) {
    for (const el of Array.from(review.querySelectorAll<HTMLElement>('button, input[type="checkbox"]'))) {
      if (el.getAttribute('role') === 'tab' || (el as HTMLButtonElement).disabled || !el.isConnected) continue;
      fireEvent.click(el);
    }
  }
}

const UNRELEASED: ViewName[] = ['fresh', 'steps_decided', 'one_document_decided', 'two_documents_decided',
  'before_step_edit', 'after_step_edit', 'all_rejected', 'two_rejected', 'step_rejected', 'medicines_edited',
  'part_c_blocked'];
const CASES = UNRELEASED.flatMap((name) => DOCS.map((doc) => [name, doc] as const));

describe('before can_release, nothing can leave', () => {
  it('the fixtures cover the case that matters: a final text exists and nothing may be released', () => {
    const held = UNRELEASED.flatMap((name) => DOCS.map((doc) => viewOf(name).units[doc]))
      .filter((d) => d.final_text !== null);
    expect(held.length).toBeGreaterThanOrEqual(5);
    for (const name of UNRELEASED) {
      expect(viewOf(name).finalised).toBe(false);
      for (const doc of DOCS) expect(viewOf(name).units[doc].can_release).toBe(false);
    }
  });

  it.each(CASES)('%s, %s: no control, no link, no clipboard call, no print marker', async (name, doc) => {
    const api = await openReview(viewOf(name), LABEL);
    await openTab(TITLES[doc]);
    nothingCanLeave();
    clickEverything(api);
    await screen.findByRole('tablist');
    nothingCanLeave();
  });
});

describe('release checks expiry even before the tab has processed its timer', () => {
  it.each(['copy', 'download', 'print'] as const)('%s at expiry cannot start', async (action) => {
    const view = viewOf('finalised_all');
    view.expires_at = Math.floor(Date.now() / 1000) + 10;
    await openReview(view, LABEL);
    vi.spyOn(Date, 'now').mockReturnValue(view.expires_at * 1000);
    fireEvent.click(screen.getByRole('button', { name: M.buttons[action] }));
    await screen.findByText(M.review.by_status['410'].outputs_unavailable.text);
    nothingCanLeave();
  });

  it.each(['copy', 'download', 'print'] as const)('%s expires during the identity check', async (action) => {
    const view = viewOf('finalised_all');
    view.expires_at = Math.floor(Date.now() / 1000) + 10;
    await openReview(view, LABEL);
    const checking = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(checking.promise);
    fireEvent.click(screen.getByRole('button', { name: M.buttons[action] }));
    vi.spyOn(Date, 'now').mockReturnValue(view.expires_at * 1000);
    await act(async () => checking.resolve(authSession()));
    await screen.findByText(M.review.by_status['410'].outputs_unavailable.text);
    nothingCanLeave();
  });
});

describe('the control requires can_release on this document', () => {
  it('a finalised view whose document says can_release false gives no control, final text or not', async () => {
    const view = viewOf('finalised_all');
    view.units.part_a.can_release = false;
    await openReview(view, LABEL);
    const panel = screen.getByRole('region', { name: TITLES.part_a });
    expect(view.units.part_a.final_text).not.toBeNull();
    expect(within(panel).queryByRole('button', { name: M.buttons.copy })).toBeNull();
    expect(within(panel).queryByRole('button', { name: M.buttons.download })).toBeNull();
    expect(panel.querySelector('[data-print]')).toBeNull();
    expect(panel.textContent).not.toContain('Cough and fever');
  });

  it('can_release true with no final text gives no control and says the final text is missing (ruling 9)', async () => {
    const view = viewOf('finalised_all');
    (view.units.part_b as { final_text: string | null }).final_text = null;
    await openReview(view, LABEL);
    await openTab(TITLES.part_b);
    const panel = screen.getByRole('region', { name: TITLES.part_b });
    expect(within(panel).queryByRole('button', { name: M.buttons.copy })).toBeNull();
    expect(within(panel).queryByRole('button', { name: M.buttons.download })).toBeNull();
    expect(panel.querySelector('[data-print]')).toBeNull();
    expect(within(panel).getByRole('alert').textContent).toBe(
      'This document cannot be released because its final text is missing. Write it by hand, or start a new generation.');
  });

  it('a rejected document is never released: no control, and the screen says so', async () => {
    const view = viewOf('finalised_mixed');
    await openReview(view, LABEL);
    for (const doc of ['part_a', 'part_b'] as const) {
      await openTab(TITLES[doc]);
      const panel = screen.getByRole('region', { name: TITLES[doc] });
      expect(within(panel).getByRole('button', { name: M.buttons.copy })).toBeTruthy();
      expect(within(panel).getByRole('button', { name: M.buttons.download })).toBeTruthy();
    }
    await openTab(TITLES.part_c);
    const panel = screen.getByRole('region', { name: TITLES.part_c });
    expect(view.units.part_c.can_release).toBe(false);
    expect(within(panel).queryByRole('button', { name: M.buttons.copy })).toBeNull();
    expect(within(panel).queryByRole('button', { name: M.buttons.download })).toBeNull();
    expect(panel.textContent).toContain(M.screen.rejected);
    expect(document.querySelector('[data-print]')).toBeNull();
  });
});

async function bytesOf(blob: Blob): Promise<Uint8Array> {
  if (typeof blob.arrayBuffer === 'function') return new Uint8Array(await blob.arrayBuffer());
  return new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = () => fail(reader.error);
    reader.readAsArrayBuffer(blob);
  });
}

const RELEASED: (readonly [ViewName, DocKey])[] = [
  ['finalised_mixed', 'part_a'], ['finalised_mixed', 'part_b'],
  ['finalised_all', 'part_a'], ['finalised_all', 'part_b'], ['finalised_all', 'part_c'],
];

describe('what leaves after the flip is the final text, byte for byte', () => {
  it.each(RELEASED)('%s, %s: copy and download carry final_text and hash to the REV# hash', async (name, doc) => {
    const view: ReviewView = viewOf(name);
    const d = view.units[doc];
    const finalText = d.final_text as string;
    await openReview(view, LABEL);
    await openTab(TITLES[doc]);
    const panel = screen.getByRole('region', { name: TITLES[doc] });

    fireEvent.click(within(panel).getByRole('button', { name: M.buttons.copy }));
    await waitFor(() => expect(spies.writeText.mock.calls).toEqual([[finalText]]));

    fireEvent.click(within(panel).getByRole('button', { name: M.buttons.download }));
    await waitFor(() => expect(spies.createObjectURL).toHaveBeenCalledTimes(1));
    const bytes = await bytesOf(spies.createObjectURL.mock.calls[0][0]);
    expect(Array.from(bytes)).toEqual(Array.from(new TextEncoder().encode(finalText)));
    const recorded = (fixtures.released_final_sha256 as Record<string, Record<string, string | null>>)[name][doc];
    expect(recorded).toMatch(/^[0-9a-f]{64}$/);
    expect(await sha256Hex(bytes)).toBe(recorded);

    // No review mark, no label, no id; and never the draft where the two differ.
    const text = new TextDecoder().decode(bytes);
    expect(text).not.toMatch(/reviewed/i);
    expect(text).not.toContain(M.screen.complete);
    expect(text).not.toContain(LABEL);
    expect(text).not.toContain(view.job_id);
    expect(text).not.toContain('DRAFT FOR CLINICIAN REVIEW');
    if (d.state?.action === 'edited' || doc === 'part_c') expect(text).not.toBe(d.text);
    expect(downloads).toEqual([{ name: M.documents[doc].file, href: 'blob:test' }]);
    expect(downloads[0].name).not.toContain(LABEL);
    expect(document.querySelector('a[download]')).toBeNull();        // the link does not stay in the page
  });

  it('the edited letter that is released is the edited one', () => {
    const b = viewOf('finalised_mixed').units.part_b;
    expect(b.final_text).toContain('improving on treatment');
    expect(b.text).not.toContain('improving on treatment');
  });
});

describe('each local release belongs to the clinician and document still on screen', () => {
  const actions = [M.buttons.copy, M.buttons.download, M.buttons.print];
  it.each(actions)('%s after another clinician signed in fails closed even without a storage event', async (action) => {
    await openReview(viewOf('finalised_all'), LABEL);
    vi.mocked(fetchAuthSession).mockResolvedValue(authSession(otherClinician));
    fireEvent.click(screen.getByRole('button', { name: action }));
    await screen.findByText(M.screen.session_changed);
    expect(document.body.textContent).not.toContain(LABEL);
    nothingCanLeave();
  });

  it.each(actions)('%s cannot follow a late identity check onto another document', async (action) => {
    await openReview(viewOf('finalised_all'));
    const checking = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(checking.promise);
    fireEvent.click(screen.getByRole('button', { name: action }));
    await openTab(TITLES.part_b);
    await act(async () => checking.resolve(authSession()));
    expect(spies.writeText).not.toHaveBeenCalled();
    expect(spies.createObjectURL).not.toHaveBeenCalled();
    expect(spies.print).not.toHaveBeenCalled();
    expect(document.querySelector('[data-print]')).toBeNull();
  });

  it('a sign-out while checking takes away the final text and invalidates the pending download', async () => {
    await openReview(viewOf('finalised_all'));
    const checking = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(checking.promise);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.download }));
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await act(async () => checking.resolve(authSession()));
    nothingCanLeave();
    expect(screen.queryByRole('tablist')).toBeNull();
  });

  it('a denied copy warns that the old clipboard contents can still be there', async () => {
    await openReview(viewOf('finalised_all'));
    spies.writeText.mockRejectedValueOnce(new Error('clipboard failure'));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.copy }));
    await screen.findByText(M.screen.copy_failed);
    expect(document.body.textContent).not.toContain('clipboard failure');
  });

  // Codex round 1 on PR #34, finding 8. CLASS: a copy failure the screen hears after the document's panel
  // has gone (another document shown, or the review left). The clipboard is one for every document, so
  // the warning is kept with the generation and shown with each released document until a copy works.
  it('a copy refused after a switch to another document still warns, there, on return and after leaving', async () => {
    await openReview(viewOf('finalised_all'));
    let refuse!: (error: Error) => void;
    spies.writeText.mockImplementationOnce(() => new Promise<undefined>((_resolve, reject) => { refuse = reject; }));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.copy }));
    await waitFor(() => expect(spies.writeText).toHaveBeenCalledTimes(1));
    await openTab(TITLES.part_b);
    await act(async () => refuse(new Error('clipboard failure')));
    expect(screen.getByText(M.screen.copy_failed)).toBeTruthy();
    await openTab(TITLES.part_a);
    expect(screen.getByText(M.screen.copy_failed)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
    await screen.findByRole('tablist');
    expect(screen.getByText(M.screen.copy_failed)).toBeTruthy();
    expect(document.body.textContent).not.toContain('clipboard failure');
    // A copy that works puts this document on the clipboard: the warning goes.
    spies.writeText.mockResolvedValueOnce(undefined);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.copy }));
    await waitFor(() => expect(screen.queryByText(M.screen.copy_failed)).toBeNull());
  });

  it('a failed print never leaves the page armed for native print', async () => {
    await openReview(viewOf('finalised_all'));
    spies.print.mockImplementationOnce(() => { throw new Error('print failure'); });
    fireEvent.click(screen.getByRole('button', { name: M.buttons.print }));
    await screen.findByText(M.screen.release_failed);
    expect(document.querySelector('[data-print]')).toBeNull();
  });
});

describe('print shows a released document and nothing else', () => {
  it.each(RELEASED)('%s, %s: the print marker holds exactly the final text during a checked print only', async (name, doc) => {
    const view = viewOf(name);
    await openReview(view, LABEL);
    await openTab(TITLES[doc]);
    window.dispatchEvent(new Event('beforeprint'));
    expect(document.querySelector('[data-print]')).toBeNull();
    let marked: Element[] = [];
    spies.print.mockImplementationOnce(() => {
      marked = Array.from(document.querySelectorAll('[data-print]'), (el) => el.cloneNode(true) as Element);
    });
    fireEvent.click(screen.getByRole('button', { name: M.buttons.print }));
    await waitFor(() => expect(spies.print).toHaveBeenCalledOnce());
    expect(document.querySelector('[data-print]')).toBeNull();
    expect(marked).toHaveLength(1);
    expect(marked[0].getAttribute('data-print')).toBe('release');
    expect(marked[0].textContent).toBe(view.units[doc].final_text);
    expect(marked[0].textContent).not.toContain(LABEL);
    expect(marked[0].querySelector('button, input, a')).toBeNull();
  });

  it('the stylesheet hides everything in print except the marker (default deny)', () => {
    expect(css.length).toBeGreaterThan(2000);
    const blocks = css.match(/@media print\s*\{[\s\S]*?\n\}/g) ?? [];
    expect(blocks).toHaveLength(1);
    const print = blocks[0] as string;
    expect(print).toMatch(/body \*\s*\{\s*visibility:\s*hidden\s*!important;\s*\}/);
    const shown = Array.from(print.matchAll(/([^{}\n]+)\{[^}]*visibility:\s*visible/g), (m: RegExpMatchArray) => m[1].trim());
    expect(shown).toEqual(['[data-print="release"]']);
    // Nothing outside the print block switches print visibility back on.
    expect(css.replace(print, '')).not.toMatch(/visibility:\s*visible/);
  });
});
