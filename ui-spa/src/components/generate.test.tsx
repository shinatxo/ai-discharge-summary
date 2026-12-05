import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { FakeBroadcastChannel } from '../test/channel';
import { NOTES, NOTES_SHA, STATUS_OUTPUT_SENTINEL, TITLES, fixtures, generate, startApp, viewOf } from '../test/harness';
import type { Reply } from '../test/harness';
import { M } from '../review/text';
import { DOCS } from '../review/types';

const JOB = '01HZZZAAAAAAAAAAAAAAAAAA01';
const keyOf = (call: { headers: Record<string, string> }) => call.headers['idempotency-key'];
const generateButton = () => screen.getByRole('button', { name: /Generate drafts|Submitting/ }) as HTMLButtonElement;
const alertText = () => screen.getByRole('alert').textContent;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Answer POST /generate with each reply in turn, then accept. */
function answers(api: ReturnType<typeof startApp>, ...replies: Reply[]) {
  const queue = [...replies];
  const accept = api.onGenerate;
  api.onGenerate = (call) => (queue.length ? (queue.shift() as Reply) : accept(call));
}

describe('the patient label stays in the browser (HAZ-15)', () => {
  it('after a whole review, the label is in no request, no storage, no title, no URL and no broadcast', async () => {
    const LABEL = 'LABEL-SENTINEL-77';
    const view = viewOf('steps_decided');
    const api = startApp();
    api.queue(view);
    const next = viewOf('finalised_all');
    next.job_id = view.job_id;
    api.onPostReview = () => ({ status: 201, body: next });
    await generate(LABEL);
    await screen.findByRole('tablist');
    expect(document.body.textContent).toContain(`Patient label: ${LABEL}`);
    expect(screen.getByRole('navigation', { name: 'Generations in this tab' }).textContent).toContain(LABEL);
    expect(document.body.textContent).toContain('Reloading the page clears this list.');
    fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_document }));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.confirm_document }));
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.complete));

    expect(api.calls.length).toBeGreaterThanOrEqual(4);
    for (const call of api.calls) {
      expect(call.path).not.toContain(LABEL);
      expect(JSON.stringify(call.headers)).not.toContain(LABEL);
      expect(call.rawBody ?? '').not.toContain(LABEL);
    }
    expect(api.calls[0].body).toEqual({ notes: NOTES });           // the notes, and nothing else
    expect(Object.keys(api.calls[0].headers).sort()).toEqual(['authorization', 'content-type', 'idempotency-key']);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    expect(document.cookie).toBe('');
    expect(document.title).not.toContain(LABEL);
    expect(window.location.href).not.toContain(LABEL);
    expect(JSON.stringify(FakeBroadcastChannel.sent)).not.toContain(LABEL);
    for (const sent of FakeBroadcastChannel.sent) {
      expect(Object.keys(sent.data as object).sort()).toEqual(['job_id', 'started_at']);
    }
  });

  it('the label field carries the approved words, is required, and is limited to 40 characters', async () => {
    startApp();
    const field = screen.getByLabelText('Patient label (stays in this browser; it is not sent or stored)') as HTMLInputElement;
    expect(field.maxLength).toBe(40);
    fireEvent.change(screen.getByLabelText(/Ward-round notes/), { target: { value: NOTES } });
    expect(generateButton().disabled).toBe(true);
    fireEvent.change(field, { target: { value: '   ' } });
    expect(generateButton().disabled).toBe(true);
    fireEvent.change(field, { target: { value: 'BED 4' } });
    expect(generateButton().disabled).toBe(false);
  });

  it('developer text is gone from the form, the status panel and the page footer (ruling 6)', async () => {
    const api = startApp();
    expect(document.querySelector('footer')).toBeNull();
    expect(document.body.textContent).not.toMatch(/Slice 4b|async 202|ADR-003/);
    api.jobs.push(JOB);
    api.onStatus = () => ({ status: 200, body: { ok: true, status: 'pending' } });
    expect(document.body.textContent).not.toMatch(/Idempotency-Key|new key/);
    await generate('BED 4');
    await waitFor(() => expect(document.body.textContent).toContain('The drafts are being generated. Keep this page open; it updates by itself.'));
    const card = screen.getByText('Generation status').closest('.card') as HTMLElement;
    expect(card.textContent).not.toMatch(/Bedrock|ghost|dispatcher|Worker|202/);
    expect(document.body.textContent).toContain(`Reference: ${JOB}`);
    expect(screen.getByRole('button', { name: 'Start another generation' })).toBeTruthy();
    expect(screen.getByRole('navigation').textContent).toContain('Generating');
  });
});

describe('the notes-hash check (HAZ-15, correction E)', () => {
  async function completeWith(body: Record<string, unknown>, notes = NOTES) {
    const api = startApp();
    api.jobs.push(JOB);
    api.views[JOB] = Object.assign(viewOf('fresh'), { job_id: JOB });
    api.onStatus = () => ({ status: 200, body: { ok: true, status: 'complete', ...body } });
    await generate('BED 4', notes);
    return api;
  }
  const reviewWasRead = (api: ReturnType<typeof startApp>) => api.gets('/review').length > 0;

  it('a matching hash opens the review', async () => {
    const api = await completeWith({ input_sha256: NOTES_SHA });
    await screen.findByRole('tablist');
    expect(reviewWasRead(api)).toBe(true);
    expect(screen.getByRole('navigation').textContent).toContain('Ready for review');
  });

  it('a different hash: the drafts are not shown and the view is never read', async () => {
    const api = await completeWith({ input_sha256: 'e'.repeat(64) });
    await waitFor(() => expect(alertText()).toBe('These drafts were not generated from the notes you entered. They are not shown. Start again.'));
    expect(reviewWasRead(api)).toBe(false);
    expect(screen.queryByRole('tablist')).toBeNull();
    // Held back, not failed (ruling 5).
    expect(screen.getByRole('navigation').textContent).toContain('Not shown');
    expect(screen.getByRole('navigation').textContent).not.toContain('Failed');
  });

  it.each([
    ['missing', {}],
    ['null', { input_sha256: null }],
    ['empty', { input_sha256: '' }],
    ['not a hash', { input_sha256: 'yes' }],
    ['uppercase', { input_sha256: NOTES_SHA.toUpperCase() }],
    ['a number', { input_sha256: 7 }],
  ])('input_sha256 %s: the drafts are not shown and the view is never read', async (_name, body) => {
    const api = await completeWith(body);
    await waitFor(() => expect(alertText()).toBe('These drafts cannot be checked against the notes you entered, so they are not shown. Start a new generation.'));
    expect(reviewWasRead(api)).toBe(false);
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByRole('navigation').textContent).toContain('Not shown');
  });

  it.each([
    ['no Web Crypto at all', { randomUUID: (): string => '11111111-2222-4333-8444-555555555555' }],
    ['a digest that throws', { randomUUID: (): string => '11111111-2222-4333-8444-555555555555',
      subtle: { digest: async () => { throw new Error('not supported'); } } }],
  ])('a browser that cannot hash (%s): no generation is started (ruling 12)', async (_name, crypto) => {
    const api = startApp();
    vi.stubGlobal('crypto', crypto);
    api.jobs.push(JOB);
    await generate('BED 4');
    await waitFor(() => expect(alertText()).toBe('This browser cannot check drafts against your notes, so no generation was started. Use an up-to-date browser.'));
    await new Promise((r) => setTimeout(r, 30));
    expect(api.calls).toHaveLength(0);                          // no request of any kind
    expect(screen.queryByRole('navigation')).toBeNull();        // and no generation in the list
    expect(generateButton().disabled).toBe(false);
  });

  it('notes wrapped in characters Python strips and trim() keeps still match the dispatcher\'s hash', async () => {
    const wrapped = `\u001c\u0085 ${NOTES}\n\u001f\u0085`;
    expect(wrapped.trim()).not.toBe(NOTES);                       // trim() would hash something else
    const api = await completeWith({ input_sha256: NOTES_SHA }, wrapped);
    await screen.findByRole('tablist');
    expect(api.calls[0].body).toEqual({ notes: wrapped });        // sent as typed; the dispatcher strips
  });

  it('notes wrapped in U+FEFF, which trim() removes and Python keeps, do NOT match the plain notes\' hash', async () => {
    const api = await completeWith({ input_sha256: NOTES_SHA }, `﻿${NOTES}`);
    await waitFor(() => expect(alertText()).toBe(M.screen.hash_mismatch));
    expect(reviewWasRead(api)).toBe(false);
  });

  it('the status endpoint\'s outputs are never shown, hash or no hash', async () => {
    const api = startApp();
    api.queue(viewOf('fresh'));
    await generate('BED 4');
    await screen.findByRole('tablist');
    for (const doc of DOCS) {
      fireEvent.click(screen.getByRole('tab', { name: TITLES[doc] }));
      expect(document.body.innerHTML).not.toContain(STATUS_OUTPUT_SENTINEL);
    }
  });
});

describe('notes that cannot be sent', () => {
  it('a lone surrogate is refused before anything is sent', async () => {
    const api = startApp();
    await generate('BED 4', `Cough \ud83d and fever`);
    await waitFor(() => expect(alertText()).toBe('The notes contain a character that cannot be sent, usually from copying and pasting. Paste them as plain text or retype them, then try again.'));
    expect(api.calls).toHaveLength(0);
    expect(generateButton().disabled).toBe(false);
  });

  it.each([['spaces', '  \n\t '], ['characters only Python strips', '\u001c\u0085\u001f'], ['nothing', '']])(
    'notes of %s cannot be submitted', async (_name, notes) => {
      const api = startApp();
      await generate('BED 4', notes);
      expect(generateButton().disabled).toBe(true);
      expect(api.calls).toHaveLength(0);
    });
});

describe('the Idempotency-Key is bound to the notes (ADR-013 decision 13)', () => {
  async function twoAttempts(first: Reply, changeNotes = false) {
    const api = startApp();
    api.jobs.push(JOB);
    api.views[JOB] = Object.assign(viewOf('fresh'), { job_id: JOB });
    answers(api, first);
    await generate('BED 4');
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    const message = alertText();
    await waitFor(() => expect(generateButton().disabled).toBe(false));
    if (changeNotes) fireEvent.change(screen.getByLabelText(/Ward-round notes/), { target: { value: `${NOTES}\nNo known allergies.` } });
    fireEvent.click(generateButton());
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const [a, b] = api.posts('/generate').map(keyOf);
    expect(a).toMatch(UUID);
    expect(b).toMatch(UUID);
    return { a, b, message };
  }

  it('no answer at all: the SAME key is sent again, and the sentence says why that is safe (ruling 7)', async () => {
    const { a, b, message } = await twoAttempts('network');
    expect(b).toBe(a);
    expect(message).toBe('No answer came back. Press Generate drafts again. If the first attempt reached the server, '
      + 'the same generation opens and no second one is started.');
    expect(message).not.toContain('could not be started');      // with no answer, that is not known
  });

  it('no answer, then the notes are changed: a new key', async () => {
    const { a, b } = await twoAttempts('network', true);
    expect(b).not.toBe(a);
  });

  it.each([
    ['409 idempotency_key_reused', { status: 409, body: { ok: false, error: 'idempotency_key_reused', message: 'server words' } },
      'The notes changed after the first attempt. Press Generate drafts again.'],
    ['503 worker_invoke_failed', { status: 503, body: { ok: false, error: 'worker_invoke_failed', job_id: JOB } },
      'The generation could not be started. Press Generate drafts again.'],
    ['an unstructured 500', { status: 500, raw: '<html>Internal Server Error</html>' },
      'The generation could not be started. Press Generate drafts again.'],
    ['a 500 with no body', { status: 500, raw: '' }, 'The generation could not be started. Press Generate drafts again.'],
    ['500 dispatch_failed', { status: 500, body: { ok: false, error: 'dispatch_failed' } },
      'The generation could not be started. Press Generate drafts again.'],
    ['a 504 from the gateway', { status: 504, body: { message: 'Endpoint request timed out' } },
      'The generation could not be started. Press Generate drafts again.'],
    ['a 202 with no job id', { status: 202, body: { ok: true } },
      'The generation could not be started. Press Generate drafts again.'],
  ] as [string, Reply, string][])('%s: the message, and the next attempt has a NEW key', async (_name, reply, text) => {
    const { a, b, message } = await twoAttempts(reply);
    expect(message).toBe(text);
    expect(b).not.toBe(a);
    expect(document.body.textContent).not.toContain('server words');
    expect(document.body.textContent).not.toContain('Nothing was generated');
  });

  it.each([
    [413, 'payload_too_large', 'The notes are longer than 50,000 characters and cannot be sent. Shorten them.'],
    [400, 'bad_request', 'The app sent something the server did not accept. Nothing was generated. Reload the page.'],
    [401, 'unauthenticated', 'You are signed out. Sign in again.'],
  ])('%i %s has its own message', async (status, code, text) => {
    const api = startApp();
    answers(api, { status, body: { ok: false, error: code, message: 'server words' } });
    await generate('BED 4');
    await waitFor(() => expect(alertText()).toBe(text));
  });

  it('each new generation gets its own key', async () => {
    const api = startApp();
    api.queue(viewOf('steps_decided'));
    api.queue(viewOf('one_document_decided'));
    await generate('ONE');
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('TWO');
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const [a, b] = api.posts('/generate').map(keyOf);
    expect(b).not.toBe(a);
  });
});

describe('the status of a generation', () => {
  async function withStatus(reply: Reply) {
    const api = startApp();
    api.jobs.push(JOB);
    api.onStatus = () => reply;
    await generate('BED 4');
    return api;
  }

  it('failed: no drafts are available, with the reference', async () => {
    const api = await withStatus({ status: 200, body: { ok: true, status: 'failed', error_code: 'gate_failed', error_message: 'server words' } });
    await waitFor(() => expect(alertText()).toBe('The generation failed. No drafts are available. Start a new generation. Reference: gate_failed'));
    expect(document.body.textContent).not.toContain('server words');
    expect(api.gets('/review')).toHaveLength(0);
    expect(screen.getByRole('navigation').textContent).toContain('Failed');
  });

  it('expired: can no longer be opened', async () => {
    await withStatus({ status: 200, body: { ok: true, status: 'expired', error: 'outputs_unavailable' } });
    await waitFor(() => expect(alertText()).toBe('These drafts have expired and can no longer be opened. Start a new generation.'));
    expect(screen.getByRole('navigation').textContent).toContain('Expired');
  });

  it('not found', async () => {
    await withStatus({ status: 404, body: fixtures.refusals.not_found });
    await waitFor(() => expect(alertText()).toBe('This generation was not found.'));
  });

  it('a server failure is retried and says so; the drafts open when the status comes back', async () => {
    const api = startApp();
    api.queue(viewOf('fresh'));
    const ok = api.onStatus;
    let n = 0;
    api.onStatus = (jobId) => {
      n += 1;
      return n === 1 ? { status: 500, body: { ok: false, error: 'lookup_failed', message: 'ProvisionedThroughputExceededException' } } : ok(jobId);
    };
    await generate('BED 4');
    await waitFor(() => expect(document.body.textContent).toContain('The status could not be checked. Trying again.'));
    expect(document.body.textContent).not.toContain('ProvisionedThroughput');
    await screen.findByRole('tablist', {}, { timeout: 4000 });
    expect(n).toBe(2);
  });
});
