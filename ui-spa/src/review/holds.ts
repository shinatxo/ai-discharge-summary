import type { Answer } from '../api';
import { isRefusal } from './text';
import type { Holds, JobDrafts, ReviewView, Sent, UnitKey } from './types';

/**
 * FINDING 1'S CLASS, AS THE RULE THE CODE KEEPS (Codex round 1 and re-check 1 on PR #34; decisions 47 and 48 of
 * 19 Dec 2026). Every decision this tab sends, and every mark a refused or unclear one leaves, is kept here,
 * with the generation, for the life of the tab. Nothing else writes them.
 *
 *  (a) EVERY REQUEST HAS ITS OWN RECORD (`sent`), made at dispatch and numbered in the order sent. No other
 *      request replaces it, and nothing removes it but its own answer, heard by whichever screen hears it: a
 *      201, a 410, or a refusal this app knows (which marks its unit). An answer that does not say whether the
 *      decision was recorded (none came, the server failed, it could not be read, a 401 after dispatch) leaves
 *      the outcome unknown. An unknown outcome is settled by a view at a revision beyond the one the request was
 *      sent at: one taken later (`viewSeen`), or one already seen when the answer settles (re-check 9). It then
 *      marks its unit, whatever that view shows (decision 48, R-B).
 *  (b) WHILE ANY RECORD HAS NO ANSWER, nothing that could finish the review is sent (`finishingHeld`).
 *  (c) A UNIT WHOSE LAST DECISION WAS REFUSED, OR WHOSE OUTCOME A NEWER VIEW LEFT UNCLEAR, CARRIES A MARK:
 *      every such decision, an accept and a typed change included (R-B). A later decision on that unit answered
 *      201, heard by any screen (re-check 7), or an explicit Dismiss clears it; nothing else does. While any
 *      unit carries a mark, nothing that could finish the review is sent: except, on a document, the decision
 *      on that document itself, which is how its mark is cleared ("Decide it again", H4).
 *  (d) EVERY CHANGE IS ANNOUNCED. Each change to a record, a mark or the clipboard warning calls every listener
 *      of the generation, and each mounted review screen draws itself again whole (re-checks 6 and 8).
 *
 * A reload loses all of it (decision 19, Part 3c, open).
 */

/** (d) Tell every mounted screen of this generation to draw itself again. */
export function announce(drafts: JobDrafts): void {
  for (const listener of [...drafts.holds.listeners]) listener();
}

export function subscribe(drafts: JobDrafts, listener: () => void): () => void {
  const holds = drafts.holds;
  holds.listeners.add(listener);
  return () => { holds.listeners.delete(listener); };
}

/** (a) The record of a decision being dispatched. */
export function record(drafts: JobDrafts, what: { unit: UnitKey; action: string; revision: number; final: boolean }): Sent {
  const holds = drafts.holds;
  let settle!: (ended: boolean) => void;
  const settled = new Promise<boolean>((resolve) => { settle = resolve; });
  const sent: Sent = { ...what, n: holds.next, outcome: 'waiting', settled, settle };
  holds.next += 1;
  holds.sent.push(sent);
  announce(drafts);
  return sent;
}

function mark(holds: Holds, sent: Sent): void {
  if ((holds.recorded[sent.unit] ?? 0) > sent.n) return;   // a later decision on this unit was recorded
  holds.marks[sent.unit] = Math.max(holds.marks[sent.unit] ?? 0, sent.n);
}

function drop(holds: Holds, sent: Sent): void {
  holds.sent.splice(holds.sent.indexOf(sent), 1);
}

/** Every unknown outcome a view at `revision` settles: it can no longer take effect, so it marks its unit. */
function settleUnknown(holds: Holds, revision: number): boolean {
  const passed = holds.sent.filter((s) => s.outcome === 'unknown' && revision > s.revision);
  for (const s of passed) {
    drop(holds, s);
    mark(holds, s);
  }
  return passed.length > 0;
}

/** (a), (c) A request's answer, heard by whichever screen hears it. */
export function answered(drafts: JobDrafts, sent: Sent, answer: Answer<ReviewView>): void {
  const holds = drafts.holds;
  const ended = answer.kind === 'refused' && answer.status === 410;
  if (!holds.sent.includes(sent)) {
    // Already settled by a newer view, or the generation's state was cleared when the review expired.
    sent.settle(ended);
    return;
  }
  if (answer.kind === 'ok') {
    drop(holds, sent);
    holds.recorded[sent.unit] = Math.max(holds.recorded[sent.unit] ?? 0, sent.n);
    if ((holds.saved[sent.unit]?.n ?? 0) < sent.n) holds.saved[sent.unit] = { n: sent.n, revision: answer.body.review_rev };
    const marked = holds.marks[sent.unit];
    if (marked !== undefined && marked < sent.n) delete holds.marks[sent.unit];
    holds.seen = Math.max(holds.seen, answer.body.review_rev);
    settleUnknown(holds, answer.body.review_rev);
  } else if (ended) {
    drop(holds, sent);
  } else if (answer.kind === 'refused' && answer.status !== 401 && isRefusal(answer.status, answer.code)) {
    drop(holds, sent);
    mark(holds, sent);
  } else {
    sent.outcome = 'unknown';
    settleUnknown(holds, holds.seen);                         // a newer view may already be on screen
  }
  sent.settle(ended);
  announce(drafts);
}

/** (a) A view taken by a screen of this generation. It is counted, so that a sentence stored with an answer
 *  waits for a view read after it (re-check 2, finding 2). */
export function viewSeen(drafts: JobDrafts, revision: number): void {
  const holds = drafts.holds;
  holds.views += 1;
  holds.seen = Math.max(holds.seen, revision);
  if (settleUnknown(holds, revision)) announce(drafts);
}

/** (c) The clinician dismissed the unit's correction. */
export function dismiss(drafts: JobDrafts, unit: UnitKey): void {
  delete drafts.holds.marks[unit];
  announce(drafts);
}

export function marked(drafts: JobDrafts, unit: UnitKey): boolean {
  return drafts.holds.marks[unit] !== undefined;
}

export function markedUnits(drafts: JobDrafts): UnitKey[] {
  return (Object.keys(drafts.holds.marks) as UnitKey[]).filter((u) => drafts.holds.marks[u] !== undefined);
}

/** (b) and (c): may nothing that could finish the review be sent? `own`: the document being decided, whose
 *  own mark that decision clears. */
export function finishingHeld(drafts: JobDrafts, own?: UnitKey): boolean {
  return drafts.holds.sent.length > 0 || markedUnits(drafts).some((u) => u !== own);
}

/** A decision that could finish the review, sent and not settled: the screen is read-only meanwhile. */
export function finalSent(drafts: JobDrafts): Sent | undefined {
  return drafts.holds.sent.find((s) => s.final);
}

/** H1: a request with no answer yet. */
export function anyWaiting(drafts: JobDrafts): boolean {
  return drafts.holds.sent.some((s) => s.outcome === 'waiting');
}

/** H2: a request whose answer said nothing, and no view beyond its revision seen yet. */
export function anyUnknown(drafts: JobDrafts): boolean {
  return drafts.holds.sent.some((s) => s.outcome === 'unknown' && !s.final);
}

/** (d) A copy failed, or worked after one failed. Kept with the generation: the clipboard is one for every
 *  document, and the answer can come after the panel that asked has gone (finding 8; re-check 6). */
export function setCopyFailed(drafts: JobDrafts, failed: boolean): void {
  if (!!drafts.copyFailed === failed) return;
  if (failed) drafts.copyFailed = true;
  else delete drafts.copyFailed;
  announce(drafts);
}
