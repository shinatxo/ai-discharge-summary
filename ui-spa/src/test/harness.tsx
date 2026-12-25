import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { vi } from 'vitest';

import { App } from '../App';
import { M } from '../review/text';
import type { ReviewView } from '../review/types';
import raw from './fixtures/review-views.json';
import { clinician } from './session';

/**
 * The SPA's test harness. Views, refusals, notes and hashes come from
 * `fixtures/review-views.json`, which tests/build_review_views.py builds from the REAL
 * review function on an invented generation (and pytest holds to a fresh build).
 */

export type ViewName = keyof typeof raw.views;
export const fixtures = raw;

export function viewOf(name: ViewName): ReviewView {
  return structuredClone(raw.views[name]) as unknown as ReviewView;
}

export const NOTES = raw.inputs.fresh.notes;
export const NOTES_SHA = raw.inputs.fresh.input_sha256;
/** The one query the review function takes: its own number, as the real function put it in the fixture views. */
const CONTRACT_QUERY = `?contract=${raw.views.fresh.contract}`;
/** Text that must never reach the screen: the status endpoint's `outputs`. */
export const STATUS_OUTPUT_SENTINEL = 'STATUS-ENDPOINT-DRAFT-QQ7';

/** `redirect`: the server answers 30x with this Location. What the browser then does is the
 *  Fetch standard's: with `redirect: 'error'` the call fails; otherwise a 307 or 308 sends
 *  the SAME method and body again to the new place, and the others send a GET. */
export type Reply =
  | { status: number; body?: unknown; raw?: string }
  | { redirect: 301 | 302 | 303 | 307 | 308; location: string }
  | 'network';
type Handled = Reply | Promise<Reply>;

/** A reply the test gives later: `const d = deferred(); api.onPostReview = () => d.promise; ... d.resolve(reply)`. */
export function deferred(): { promise: Promise<Reply>; resolve: (reply: Reply) => void } {
  let resolve!: (reply: Reply) => void;
  const promise = new Promise<Reply>((r) => { resolve = r; });
  return { promise, resolve };
}

export interface Call {
  method: string;
  /** Without its query. */
  path: string;
  /** The query as it was sent, with its `?`; '' where there was none. */
  query: string;
  headers: Record<string, string>;
  body: unknown;
  rawBody: string | null;
  /** The request's `redirect` mode, as passed to fetch. */
  redirect: string | undefined;
}

export class FakeApi {
  calls: Call[] = [];
  views: Record<string, ReviewView> = {};
  jobs: string[] = [];
  onGenerate: (call: Call) => Handled = () => {
    const jobId = this.jobs.shift();
    if (!jobId) throw new Error('FakeApi: POST /generate with no job queued');
    return { status: 202, body: { ok: true, job_id: jobId, status: 'pending', input_sha256: NOTES_SHA } };
  };
  onStatus: (jobId: string) => Handled = (jobId) => ({
    status: 200,
    body: {
      ok: true, job_id: jobId, status: 'complete', draft: true, input_sha256: NOTES_SHA, model_version: 'invented-model',
      outputs: { summary: STATUS_OUTPUT_SENTINEL, gp_letter: STATUS_OUTPUT_SENTINEL, patient: STATUS_OUTPUT_SENTINEL },
      outputs_label: 'unreviewed_generated_draft',
    },
  });
  onGetReview: (jobId: string) => Handled = (jobId) => {
    const view = this.views[jobId];
    return view ? { status: 200, body: view } : { status: 404, body: { ok: false, error: 'not_found' } };
  };
  onPostReview: (jobId: string, body: Record<string, unknown>) => Handled = () => {
    throw new Error('FakeApi: an unexpected POST to the review endpoint');
  };

  private async route(url: string, init: RequestInit): Promise<Reply> {
    const method = (init.method ?? 'GET').toUpperCase();
    const rawBody = typeof init.body === 'string' ? init.body : null;
    const [path] = url.split('?', 1);
    const query = url.slice(path.length);
    const call: Call = {
      method, path, query, headers: { ...(init.headers as Record<string, string>) },
      body: rawBody === null ? null : JSON.parse(rawBody), rawBody, redirect: init.redirect,
    };
    this.calls.push(call);
    const review = /^\/generations\/([^/]+)\/review$/.exec(path);
    const status = /^\/generations\/([^/]+)$/.exec(path);
    // Only a review call has a query.
    if (query !== '' && !review) throw new Error(`FakeApi: unknown route ${method} ${url}`);
    if (path === '/generate' && method === 'POST') return this.onGenerate(call);
    // ... and must have the function's, exactly, as the function asks (tests/test_review_contract.py).
    if (review && query !== CONTRACT_QUERY) return { status: 400, body: { ok: false, error: 'contract_mismatch' } };
    if (review && method === 'GET') return this.onGetReview(review[1]);
    if (review && method === 'POST') {
      const body = call.body as Record<string, unknown>;
      // A decision's body must hold the function's number too, or the function takes no decision from it.
      if (body.contract !== raw.views.fresh.contract) return { status: 400, body: { ok: false, error: 'bad_request' } };
      return this.onPostReview(review[1], body);
    }
    if (status && method === 'GET') return this.onStatus(status[1]);
    throw new Error(`FakeApi: unknown route ${method} ${url}`);
  }

  install(): this {
    vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
      let reply = await this.route(url, init);
      for (let hops = 0; reply !== 'network' && 'redirect' in reply; hops += 1) {
        if (init.redirect === 'error' || hops > 3) throw new TypeError('Failed to fetch');
        const keep = reply.redirect === 307 || reply.redirect === 308;
        const next: RequestInit = keep ? init : { ...init, method: 'GET', body: undefined };
        reply = await this.route(reply.location, next);
      }
      if (reply === 'network') throw new TypeError('Failed to fetch');
      const text = reply.raw ?? JSON.stringify(reply.body ?? {});
      return new Response(text, { status: reply.status, headers: { 'content-type': 'application/json' } });
    });
    return this;
  }

  posts(pathEnd = '/review'): Call[] {
    return this.calls.filter((c) => c.method === 'POST' && c.path.endsWith(pathEnd));
  }

  gets(pathEnd = '/review'): Call[] {
    return this.calls.filter((c) => c.method === 'GET' && c.path.endsWith(pathEnd));
  }

  /** Queue a job whose review view is `view` (its own job id is used). */
  queue(view: ReviewView): string {
    this.views[view.job_id] = view;
    this.jobs.push(view.job_id);
    return view.job_id;
  }
}

/** Web Crypto is the test runtime's own (Node implements the browser's SubtleCrypto), so
 *  the hash the SPA computes here is computed by the same API a browser gives it. */
export function startApp(options: { strict?: boolean } = {}): FakeApi {
  const api = new FakeApi().install();
  // StrictMode runs every effect twice, as React does in development: two reads in flight.
  const app = <App user={clinician} />;
  render(options.strict ? <StrictMode>{app}</StrictMode> : app);
  return api;
}

export async function generate(label: string, notes: string = NOTES): Promise<void> {
  fireEvent.change(screen.getByLabelText(M.screen.label_field), { target: { value: label } });
  fireEvent.change(screen.getByLabelText(/Ward-round notes/), { target: { value: notes } });
  fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
}

/** Start the app on one generation whose review view is `view`, and wait for the review. */
export async function openReview(view: ReviewView, label = 'BED-4-ZZ'): Promise<FakeApi> {
  const api = startApp();
  api.queue(view);
  await generate(label);
  await screen.findByRole('tablist');
  return api;
}

export async function openTab(title: string): Promise<void> {
  fireEvent.click(screen.getByRole('tab', { name: title }));
  await waitFor(() => screen.getByRole('region', { name: title }));
}

export function sha256Hex(bytes: Uint8Array): Promise<string> {
  return crypto.subtle.digest('SHA-256', bytes as BufferSource).then(
    (d) => Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, '0')).join(''));
}

export const TITLES = {
  part_a: M.documents.part_a.title,
  part_b: M.documents.part_b.title,
  part_c: M.documents.part_c.title,
} as const;
