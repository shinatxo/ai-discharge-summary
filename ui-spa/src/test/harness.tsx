import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { vi } from 'vitest';

import { App } from '../App';
import { M } from '../review/text';
import type { ReviewView } from '../review/types';
import raw from './fixtures/review-views.json';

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
/** Text that must never reach the screen: the status endpoint's `outputs`. */
export const STATUS_OUTPUT_SENTINEL = 'STATUS-ENDPOINT-DRAFT-QQ7';

export type Reply = { status: number; body?: unknown; raw?: string } | 'network';

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
  rawBody: string | null;
}

export class FakeApi {
  calls: Call[] = [];
  views: Record<string, ReviewView> = {};
  jobs: string[] = [];
  onGenerate: (call: Call) => Reply = () => {
    const jobId = this.jobs.shift();
    if (!jobId) throw new Error('FakeApi: POST /generate with no job queued');
    return { status: 202, body: { ok: true, job_id: jobId, status: 'pending', input_sha256: NOTES_SHA } };
  };
  onStatus: (jobId: string) => Reply = () => ({
    status: 200,
    body: {
      ok: true, status: 'complete', draft: true, input_sha256: NOTES_SHA, model_version: 'invented-model',
      outputs: { summary: STATUS_OUTPUT_SENTINEL, gp_letter: STATUS_OUTPUT_SENTINEL, patient: STATUS_OUTPUT_SENTINEL },
      outputs_label: 'unreviewed_generated_draft',
    },
  });
  onGetReview: (jobId: string) => Reply = (jobId) => {
    const view = this.views[jobId];
    return view ? { status: 200, body: view } : { status: 404, body: { ok: false, error: 'not_found' } };
  };
  onPostReview: (jobId: string, body: Record<string, unknown>) => Reply = () => {
    throw new Error('FakeApi: an unexpected POST to the review endpoint');
  };

  install(): this {
    vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
      const method = (init.method ?? 'GET').toUpperCase();
      const rawBody = typeof init.body === 'string' ? init.body : null;
      const call: Call = {
        method, path: url, headers: { ...(init.headers as Record<string, string>) },
        body: rawBody === null ? null : JSON.parse(rawBody), rawBody,
      };
      this.calls.push(call);
      const review = /^\/generations\/([^/]+)\/review$/.exec(url);
      const status = /^\/generations\/([^/]+)$/.exec(url);
      let reply: Reply;
      if (url === '/generate' && method === 'POST') reply = this.onGenerate(call);
      else if (review && method === 'GET') reply = this.onGetReview(review[1]);
      else if (review && method === 'POST') reply = this.onPostReview(review[1], call.body as Record<string, unknown>);
      else if (status && method === 'GET') reply = this.onStatus(status[1]);
      else throw new Error(`FakeApi: unknown route ${method} ${url}`);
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
export function startApp(): FakeApi {
  const api = new FakeApi().install();
  render(<App />);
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
