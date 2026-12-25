import { apiBase } from './amplify-config';
import { before } from './deadline';
import type { Session } from './session';
import type { ReviewView, UnitKey } from './review/types';
import { CONTRACT, isOtherJob, isUlid, readView, token } from './review/validate';

/**
 * The SPA's client for the HTTP API. Four calls:
 *
 *   - postGenerate(session, notes, idempotencyKey)  POST /generate
 *   - getStatus(session, jobId)                     GET  /generations/{id}
 *   - getReview(session, jobId)                     GET  /generations/{id}/review?contract=<number>
 *   - postReview(session, jobId, decision)          POST /generations/{id}/review?contract=<number>,
 *                                                   and the number in the body
 *
 * Every call returns an Answer and never throws. A refusal carries the HTTP status AND
 * the server's fixed code: the messages are keyed on both (ADR-013; CSO ruling a4). The
 * server's own `message` string is never passed on, so it cannot reach the screen.
 *
 * Nothing here retries, and the browser is not allowed to either: every request sets
 * `redirect: 'error'`. A 307 or 308 would otherwise make the browser send the same
 * authenticated POST again, to wherever the redirect points; a redirect is treated as no
 * answer (Codex round 1, finding 6). A decision that is sent twice answers `stale` the
 * second time (ADR-013 decision 2), so the caller reads the view again instead.
 *
 * AN ANSWER BELONGS TO ITS REQUEST (finding 1). A status answer, a review view and a
 * decision's answer are used only if their `job_id` is the id that was asked for. A job
 * id is a ULID or it is not a job id (finding 5). Anything else is an answer that cannot
 * be read: `refused` with `code: null`.
 *
 * Identity is the user's Cognito IdToken (NOT the access token — Cognito puts
 * the App Client id in `aud` only on the IdToken, and the API Gateway JWT
 * authoriser checks `aud` against the App Client id).
 */

export type Answer<T> =
  | { kind: 'ok'; status: number; body: T }
  /** The server answered and refused. `code` is null when the answer could not be read. */
  | { kind: 'refused'; status: number; code: string | null; detail: Record<string, unknown>;
      /** Set by this client, never by the server: the answer was read, and it is a view that
       *  this app cannot use: one at another number (`readView`), or one of this generation with
       *  an unknown value or a wrong type. The screen and the server are at different versions;
       *  reading again cannot mend it. */
      local?: 'version' }
  /** No answer came back at all. */
  | { kind: 'network' };

export type JobState = 'pending' | 'complete' | 'failed' | 'expired';

/** Only status metadata. Ignore even a legacy response containing generated
 *  drafts (ADR-013 decision 16). Documents come from the review view only. */
export interface StatusBody {
  status: JobState;
  input_sha256: string | null;
  error_code: string | null;
  model_version: string | null;
}

export interface DispatchBody {
  job_id: string;
  started_at: string | null;
}

export interface Decision {
  unit: UnitKey;
  action: 'accept' | 'edit' | 'reject';
  review_rev: number;
  base_sha256: string;
  edit?: unknown;
}

/** Generate a fresh UUID for the Idempotency-Key header. */
export function newIdempotencyKey(): string {
  // crypto.randomUUID is available in every browser Vite supports.
  // Falls back to a manual UUIDv4 if a downlevel target is ever introduced.
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  // RFC 4122 v4 fallback
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown): string | null {
  return typeof value === 'string' ? value : null;
}

async function request(
  session: Session,
  method: 'GET' | 'POST',
  path: string,
  body?: unknown,
  extraHeaders: Record<string, string> = {},
  canStart?: () => boolean,
): Promise<Answer<Record<string, unknown>>> {
  const denied = { kind: 'refused' as const, status: 401, code: 'unauthenticated', detail: {} };
  const grant = await session.authorize();
  if (!grant?.current()) return denied;
  if (canStart && !canStart()) return { kind: 'network' };
  // Share one HTTP budget between response headers and body. A timeout
  // leaves a decision's outcome unknown, even if the server sent a 2xx.
  const deadline = Date.now() + 35_000;
  const controller = new AbortController();
  let res: Response;
  let raw: string;
  try {
    res = await before(deadline, () => fetch(`${apiBase}${path}`, {
      method,
      redirect: 'error',
      signal: controller.signal,
      headers: {
        authorization: grant.authorization,
        ...(body === undefined ? {} : { 'content-type': 'application/json' }),
        ...extraHeaders,
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    }));
    if (res.status === 401) {
      controller.abort();
      session.signedOut();
      return denied;
    }
    // Expiry is terminal by status alone, even with a missing or stalled body.
    if (res.status === 410) {
      controller.abort();
      raw = '';
    } else {
      raw = await before(deadline, () => res.text());
    }
  } catch {
    controller.abort();
    return (await session.authorize())?.current() ? { kind: 'network' } : denied;
  }
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(raw);
  } catch {
    parsed = null;            // an HTML error page, an empty body: an answer nobody can read
  }
  // Reading the body is asynchronous too. A late answer can never enter a
  // workspace whose sign-in has changed, even if its job id still matches.
  if (!(await session.authorize())?.current()) return denied;
  if (res.ok && isObject(parsed) && parsed.ok !== false) {
    return { kind: 'ok', status: res.status, body: parsed };
  }
  const obj = isObject(parsed) ? parsed : {};
  return {
    kind: 'refused',
    status: res.status,
    code: text(obj.error),
    detail: isObject(obj.detail) ? obj.detail : {},
  };
}

export async function postGenerate(session: Session, notes: string, idempotencyKey: string): Promise<Answer<DispatchBody>> {
  const answer = await request(session, 'POST', '/generate', { notes }, { 'idempotency-key': idempotencyKey });
  if (answer.kind !== 'ok') return answer;
  const jobId = answer.body.job_id;
  if (!isUlid(jobId)) {
    // A 2xx with no usable job id is an answer nobody can act on. Whatever it holds in
    // place of an id is never shown, put in a URL or told to another tab.
    return { kind: 'refused', status: answer.status, code: null, detail: {} };
  }
  return { kind: 'ok', status: answer.status, body: { job_id: jobId, started_at: text(answer.body.started_at) } };
}

const JOB_STATES: readonly string[] = ['pending', 'complete', 'failed', 'expired'];

export async function getStatus(session: Session, jobId: string, canStart: () => boolean): Promise<Answer<StatusBody>> {
  const answer = await request(session, 'GET', `/generations/${encodeURIComponent(jobId)}`, undefined, {}, canStart);
  if (answer.kind !== 'ok') return answer;
  const state = text(answer.body.status);
  if (answer.body.job_id !== jobId || !state || !JOB_STATES.includes(state)) {
    return { kind: 'refused', status: answer.status, code: null, detail: {} };
  }
  return {
    kind: 'ok',
    status: answer.status,
    body: {
      status: state as JobState,
      input_sha256: text(answer.body.input_sha256),
      // Shown as a reference only, and only if it is a plain token (finding 9).
      error_code: token(answer.body.error_code),
      model_version: token(answer.body.model_version),
    },
  };
}

function asView(answer: Answer<Record<string, unknown>>, jobId: string): Answer<ReviewView> {
  if (answer.kind !== 'ok') return answer;
  const view = readView(answer.body, jobId);
  if (view) return { kind: 'ok', status: answer.status, body: view };
  const refused = { kind: 'refused' as const, status: answer.status, code: null, detail: {} };
  // A view of ANOTHER generation, at this screen's number, is an answer to another request: reading
  // again may mend it.
  return isOtherJob(answer.body, jobId) ? refused : { ...refused, local: 'version' as const };
}

/** The review of one generation, asked for at this screen's version. The review function takes exactly this
 *  query, before it reads anything, and refuses any other (ADR-013, "The version check"). */
function reviewPath(jobId: string): string {
  return `/generations/${encodeURIComponent(jobId)}/review?contract=${CONTRACT}`;
}

export async function getReview(session: Session, jobId: string, canStart: () => boolean): Promise<Answer<ReviewView>> {
  return asView(await request(session, 'GET', reviewPath(jobId), undefined, {}, canStart), jobId);
}

/** ONE decision on ONE unit. The body is exactly what the server accepts: an extra key
 *  is `bad_request`, so the attestation and the patient label can never be in it.
 *
 *  This screen's number is in the query AND in the body. A review function from before the
 *  version check looks at no query, but it takes no body with a key it does not know. So if one
 *  is put back while a review is open, it refuses the decision and records nothing (ADR-013,
 *  "The version check"; Codex round 1 on PR #41, finding 1). */
export async function postReview(session: Session, jobId: string, decision: Decision, canStart: () => boolean): Promise<Answer<ReviewView>> {
  const body: Record<string, unknown> = {
    unit: decision.unit,
    action: decision.action,
    review_rev: decision.review_rev,
    base_sha256: decision.base_sha256,
    contract: CONTRACT,
  };
  if (decision.action === 'edit') body.edit = decision.edit;
  const answer = asView(await request(session, 'POST', reviewPath(jobId), body, {}, canStart), jobId);
  // Every recorded decision moves the revision on. A 201 whose revision is not greater than
  // the one that was sent is not the answer to this decision, whatever else it holds: it is
  // an answer nobody can read (Codex re-check 1, finding 2).
  if (answer.kind === 'ok' && answer.body.review_rev <= decision.review_rev) {
    return { kind: 'refused', status: answer.status, code: null, detail: {} };
  }
  return answer;
}
