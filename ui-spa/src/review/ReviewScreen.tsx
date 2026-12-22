import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { getReview, postReview } from '../api';
import type { Answer } from '../api';
import { useSession } from '../session';
import { AdviceUnit } from './AdviceUnit';
import { DocumentPanel } from './DocumentPanel';
import { answersNotHeard, clearUnit, documentDecision, locallyEdited, lostEdits, reconcile, setAside, setAsideAll, settleSaved, typedChanged } from './drafts';
import * as H from './holds';
import { MedicinesUnit } from './MedicinesUnit';
import type { Outgoing } from './MedicinesUnit';
import {
  M, ageText, describesTheList, describesTheListEdit, describesTheText, describesTheView, docTitle, fmt, isRefusal, listOfDocs, localDateTime, localTime,
  reviewMessage,
} from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, JobDrafts, Recovery, ReviewView, Sent, StepKey, UnitKey } from './types';
import { UnsentText } from './UnsentText';
import { visibleDirection } from './hidden';

interface Props {
  jobId: string;
  label: string;
  /** What the clinician has typed and not sent, for THIS generation only. */
  drafts: JobDrafts;
  /** When a newer generation was started in this browser, or null. */
  newerAt: number | null;
  expiresAt?: number;
  onReviewState: (state: 'ready' | 'complete' | 'not_shown' | 'expired', expiresAt?: number) => void;
}

/** A refusal that stays on its unit. `ofList`: its sentence describes the medicines list as it
 *  was sent (text.ts, `describesTheList` and `describesTheListEdit`), and is cleared when that list changes on
 *  the screen. `ofListEdit`: the second of those, cleared on Discard changes too.
 *  `ofText`: it describes a document's text as it was sent (`describesTheText`), and is cleared when that
 *  document's text changes, is started again, or its editor closes. Every message about the advice is one. */
interface Notice {
  unit: UnitKey; text: string; ofList: boolean; ofListEdit: boolean; ofText: boolean;
  /** Its sentence describes the view it was given on (text.ts, `describesTheView`): it is shown only while that view
   *  (`view`, the screen's count of views) is the one on screen (Codex re-check 2 on PR #34, finding 1). */
  ofView: boolean; view: number;
}
// "Removed: " and "Added: ", said in words as well as shown by the strike-through and the
// underline (CSO ruling 4 of 5 Dec 2026). The line itself goes in the <del> or <ins>.
const [REMOVED] = M.screen.lost_removed.split('{line}');
const [ADDED] = M.screen.lost_added.split('{line}');

// A clock tick on the parent screen does not change either version of this document.
const LostLines = memo(function LostLines({ unit }: { unit: ReviewView['units'][DocKey] }) {
  const lines = lostEdits(unit);
  if (lines === null) return <p className="warn">{M.screen.lost_too_large}</p>;
  return (
    <ul className="lost-lines">
      {lines.map((l, i) => (l.kind === 'removed'
        ? <li key={i}>{REMOVED}<del>{visibleDirection(l.line)}</del></li>
        : <li key={i}>{ADDED}<ins>{visibleDirection(l.line)}</ins></li>))}
    </ul>
  );
});
/** No review screen. `retry`: the read failed in a way reading again could mend (no answer
 *  came back, or the server failed), so the screen offers ONE control that reads again. */
interface Closed { text: string; retry: boolean }
/** A decision waiting behind the lost-edits dialog, and what it was built on. */
interface Pending { out: Outgoing; rev: number; sha: string }
type ResetKind = 'confirmed' | 'rejected';

/**
 * The review of one generation (ADR-013). Three documents; the two step units are decided
 * where they sit in PART A.
 *
 *  - Documents are read from the review view, never from the status endpoint.
 *  - One decision is one POST. Nothing is ever sent twice by this component: a refusal
 *    that a refresh could explain (`stale`, `finalised`, a server failure, no answer at
 *    all) is followed by ONE read of the view, and the screen then shows what is
 *    recorded. What the clinician had typed is kept beside it, read-only.
 *
 * Codex round 1 (CSO rulings of 5 Dec 2026):
 *
 *  - A SUPERSEDED ANSWER CANNOT DISPLAY OR RESTORE CONTENT (finding 7). Every request notes the mount it
 *    was made in and its own number. An answer is used only if both are still current:
 *    after a switch to another generation, a StrictMode re-run or a newer request, it
 *    cannot update an editor. The only exception is clearing an expired job on a verified
 *    410 after a switch. A view never replaces one with a higher `review_rev`.
 *  - AFTER A LOST OR FAILED ANSWER THE SCREEN MAKES NO CLAIM (finding 8; re-check 1
 *    findings 3 and 4; re-check 2 findings 2 and 4; the CSO's ruling 2 of 6 Dec 2026). It
 *    shows what is recorded, says that it cannot tell whether the decision is part of it,
 *    and keeps what was typed beside it. It never says "recorded": a view does not carry
 *    which request wrote what it shows.
 *  - TEXT SET ASIDE MAKES NO CLAIM EITHER (the CSO's decision C of 7 Dec 2026). Its caption
 *    says what it is and points at the screen; it never says the text was saved or that it
 *    was not. A refusal's own sentence still says what the server answered that request.
 *  - A DECISION IN FLIGHT IS KEPT WITH THE GENERATION (re-check 2, finding 3). It is
 *    stored at dispatch. If the screen is left before the answer comes, what was typed
 *    is set aside on return. An outstanding final decision also holds reopening until
 *    the request settles and a fresh view can be checked.
 *  - FINDING 1'S CLASS IS ONE RULE, KEPT IN holds.ts (decisions 47 and 48): a record for every request,
 *    removed only by its own answer; nothing that could finish the review while one has no answer or a unit
 *    carries a mark; and every change announced, so that this whole screen is drawn again at once.
 *  - NOTHING CHANGES BETWEEN A DECISION BEING BUILT AND BEING SENT (finding 4). While the
 *    lost-edits dialog is open every other control is disabled; any change that still
 *    gets through, and any new view, cancels the waiting decision; and it is sent only if
 *    the view is still the one it was built on.
 */
export function ReviewScreen({ jobId, label, drafts, newerAt, expiresAt, onReviewState }: Props) {
  const session = useSession();
  const [view, setView] = useState<ReviewView | null>(null);
  const [closed, setClosed] = useState<Closed | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<DocKey>('part_a');
  const [wasReset, setWasReset] = useState<Partial<Record<DocKey, ResetKind>>>({});
  const [pending, setPendingState] = useState<Pending | null>(null);
  const [now, setNow] = useState(() => Date.now());
  // Counts the views taken (and the refreshes that were answered with nothing newer). It is
  // every unit's key, so EVERY view rebuilds every unit: each attestation tick is cleared,
  // and each editor starts again from the view and the drafts still held to it, whether or
  // not the view differs from the one before (Codex re-check 1, finding 2).
  const [viewNo, setViewNo] = useState(0);
  /** The same count, readable when an answer is heard (`Notice.view`). */
  const viewCount = useRef(0);
  const nextView = useCallback(() => {
    viewCount.current += 1;
    setViewNo(viewCount.current);
  }, []);
  // (d) Drawn again, whole, whenever a record, a mark or the clipboard warning changes, whichever screen of
  // this generation (or which panel that has gone) made the change (holds.ts; re-checks 6 and 8).
  const [, setHoldNo] = useState(0);
  const viewRef = useRef<ReviewView | null>(null);
  const pendingRef = useRef<Pending | null>(null);
  /** What the last drawing found: does the screen show a change that is not recorded (`locallyEdited`)? */
  const localRef = useRef(false);
  const sending = useRef(false);
  const edits = useRef(0);
  /** The mount this code is running in; moved on every unmount (and StrictMode re-run). */
  const life = useRef(0);
  /** The newest request made by this component. */
  const req = useRef(0);
  // Held in a ref so that a parent re-render can never make this component read the view again.
  const report = useRef(onReviewState);
  report.current = onReviewState;
  const expiry = useRef(expiresAt ?? Infinity);

  // No timer need have fired for a review to be expired. Check on both
  // sides of asynchronous work and invalidate any answer still on its way.
  const checkOpen = useCallback(() => {
    if (Date.now() < expiry.current) return true;
    req.current += 1;
    viewRef.current = null;
    report.current('expired');
    return false;
  }, []);

  // A newer request (including the StrictMode re-run) supersedes this one
  // completely. Leaving the panel alone must not hide a definitive expiry
  // from its original workspace. api.ts already rechecked the session.
  const discard = useCallback((answer: Answer<ReviewView>, mine: number, number: number) => {
    if (req.current !== number) return true;
    if (answer.kind === 'refused' && answer.status === 410) {
      report.current('expired');
      return true;
    }
    return life.current !== mine || !checkOpen();
  }, [checkOpen]);

  const setPending = useCallback((next: Pending | null) => {
    pendingRef.current = next;
    setPendingState(next);
  }, []);

  /** Take a view as current, unless it is older than the one on screen (then it is ignored,
   *  and says so). Every draft and every tick is held to it;
   *  documents that lost their decision are marked for the reset notice, with the kind of
   *  decision they lost; a waiting decision is cancelled. */
  const take = useCallback((next: ReviewView): boolean => {
    const before = viewRef.current;
    if (before && next.review_rev < before.review_rev) return false;
    expiry.current = Math.min(expiry.current, next.expires_at * 1000);
    if (!checkOpen()) return false;
    // (a) A decision whose outcome is unknown can no longer take effect once the revision has moved past the
    // one it was sent at: it is settled, and its unit marked, to be decided again or dismissed.
    H.viewSeen(drafts, next.review_rev);
    reconcile(drafts, next);
    if (before) {
      setWasReset((was) => {
        const out: Partial<Record<DocKey, ResetKind>> = {};
        for (const d of DOCS) {
          if (next.units[d].state !== null) continue;
          const lost = before.units[d].state;
          if (lost) out[d] = lost.action === 'rejected' ? 'rejected' : 'confirmed';
          else if (was[d]) out[d] = was[d];
        }
        return out;
      });
    }
    viewRef.current = next;
    setPending(null);
    setView(next);
    nextView();
    report.current(next.finalised ? 'complete' : 'ready', expiry.current);
    return true;
  }, [drafts, setPending, checkOpen, nextView]);

  const close = useCallback((text: string, retry = false) => {
    viewRef.current = null;
    setPending(null);
    setView(null);
    setClosed({ text, retry });
    report.current('not_shown');
  }, [setPending]);

  /** Read the view once. A refusal here means there is no review screen. A view older than
   *  the one on screen is `ignored`: it settles nothing, and is never counted as a success. */
  const read = useCallback(async (): Promise<'ok' | 'ignored' | 'failed' | 'superseded'> => {
    if (!checkOpen()) return 'superseded';
    const mine = life.current;
    req.current += 1;
    const number = req.current;
    const final = H.finalSent(drafts);
    if (final?.outcome === 'waiting') {
      const ended = await final.settled;
      if (ended || life.current !== mine || req.current !== number) return 'superseded';
    }
    // Checked just before it is sent, after its authorisation: this mount and this request are still
    // the current ones, and the review is open (Codex round 1 on PR #34, finding 9).
    const answer = await getReview(session, jobId, () => life.current === mine && req.current === number && checkOpen());
    if (discard(answer, mine, number)) return 'superseded';
    if (answer.kind === 'ok') {
      if (take(answer.body)) return 'ok';
      nextView();                       // nothing newer came: the editors still start again
      return 'ignored';
    }
    if (answer.kind === 'network') {
      close(M.screen.load_no_answer, true);
    } else if (answer.local === 'version') {
      // A view this app cannot use: the screen and the server are at different versions.
      // Reading again cannot mend that, so there is no "Try again".
      close(M.screen.view_version);
    } else {
      const message = reviewMessage(answer.status, answer.code, answer.detail);
      // The server failed the read, or sent something nobody can read: say that, and offer
      // the same control. A GET is safe to repeat.
      if (message.after === 'refresh') close(M.screen.load_server_failed, true);
      else close(message.text);
    }
    return 'failed';
  }, [jobId, take, close, session, drafts, checkOpen, discard, nextView]);

  // End the old dispatch permission synchronously when navigating away.
  useLayoutEffect(() => {
    life.current += 1;
    // A decision still in flight was sent from a mount that has ended: this mount will not
    // hear its answer, and says nothing about it but what was typed.
    answersNotHeard(drafts);
    void read();
    return () => {
      life.current += 1;             // every answer still in flight is now superseded
      sending.current = false;
    };
  }, [read, drafts]);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  // (d) Every change to the generation's records and marks, wherever it is made, draws this screen again.
  // An answer first settles the text it saved, held to the view on screen: when that view is already at the
  // answer's revision, no later view need come to do it (Codex re-check 3 on PR #34, finding 1). Not to the
  // newest revision heard of, which the answer itself moves: the saved text must be what is SHOWN.
  useLayoutEffect(() => H.subscribe(drafts, () => {
    if (viewRef.current) settleSaved(drafts, viewRef.current);
    setHoldNo((n) => n + 1);
  }), [drafts]);

  /** "Try again": ONE read of the view and nothing else. A GET is safe to repeat; nothing
   *  is ever read again by itself, and nothing is sent (CSO ruling 8, 5 Dec 2026). The
   *  control leaves the page as soon as it is pressed, so a second press has nothing to
   *  press until this read has been answered. */
  const tryAgain = async () => {
    setClosed(null);
    setBusy(true);
    if (await read() !== 'superseded') setBusy(false);
  };

  const send = async (out: Outgoing) => {
    const before = viewRef.current;
    if (!before || sending.current || !checkOpen()) return;
    const decision = () => {
      if (H.finalSent(drafts)) return 'hold';
      if (drafts.unsent[out.unit]?.needsReview === 'displaced' && (!out.typed || !typedChanged(out.unit, out.typed))) return 'hold';
      if (out.unit === UNIT_5A || out.unit === UNIT_5B) return 'ordinary';
      const d = documentDecision(before, drafts, out.unit);
      if (out.action === 'reject' ? d.holdReject : d.holdConfirm) return 'hold';
      return (out.action === 'reject' ? d.finalOnReject : d.last) ? 'final' : 'ordinary';
    };
    if (decision() === 'hold') return;
    const mine = life.current;
    const atEdit = edits.current;
    req.current += 1;
    const number = req.current;
    const current = () => life.current === mine && req.current === number && checkOpen();
    sending.current = true;
    setBusy(true);
    setNotice(null);
    let dispatched = false;
    let sent: Sent | undefined;
    // Runs after authorisation, synchronously with fetch. A cancelled request
    // never became an in-flight decision and must not clear an editor on return.
    const canStart = () => {
      if (!current() || viewRef.current !== before || edits.current !== atEdit) return false;
      const kind = decision();
      if (kind === 'hold') return false;
      delete drafts.recovery[out.unit];
      // (a) Its own record, kept with the generation until its own answer.
      sent = H.record(drafts, { unit: out.unit, action: out.action, revision: before.review_rev, final: kind === 'final' });
      drafts.inFlight[out.unit] = { typed: out.typed, n: sent.n };
      dispatched = true;
      return true;
    };
    const answer = await postReview(session, jobId, {
      unit: out.unit,
      action: out.action,
      review_rev: before.review_rev,
      base_sha256: before.units[out.unit].sha256,
      edit: out.edit,
    }, canStart);
    // (a), (c) The answer settles this decision's record, whichever screen hears it, before anything below
    // can return: a screen waiting to read this generation is released by it, and a 410 tells it not to.
    if (sent) H.answered(drafts, sent, answer);
    // Superseded or expired: no state, no draft, no read; the record above has its answer.
    if (discard(answer, mine, number)) return;
    const done = () => {
      sending.current = false;
      setBusy(false);
    };
    if (!dispatched && answer.kind === 'network') {
      done();
      return;
    }
    delete drafts.inFlight[out.unit];     // the answer (or that there is none) was heard in this mount
    if (answer.kind === 'ok') {
      // Recorded (api.ts took it only as the answer to this decision: this generation, and a
      // revision beyond the one sent). What was typed for this unit is now the view's.
      clearUnit(drafts, out.unit);
      delete drafts.unsent[out.unit];
      delete drafts.recovery[out.unit];
      take(answer.body);
      done();
      return;
    }
    const lost = answer.kind === 'network';
    const message = lost ? null : reviewMessage(answer.status, answer.code, answer.detail, out.ctx);
    const ofListEdit = !lost && out.unit === UNIT_5A && describesTheListEdit(answer.status, answer.code);
    const ofList = ofListEdit || (!lost && describesTheList(answer.status, answer.code, answer.detail));
    const ofText = !lost && describesTheText(answer.status, answer.code, answer.detail);
    const ofView = !lost && (ofListEdit || describesTheView(answer.status, answer.code, answer.detail) || out.unit === UNIT_5B);
    if (message && message.after === 'closed') {
      close(message.text);
    } else if (message && message.after === 'stay') {
      if (answer.kind === 'refused' && answer.status === 409 && answer.code === 'marks_unresolved') {
        out.onMarks?.(answer.detail);
      }
      setNotice({ unit: out.unit, text: message.text, ofList, ofListEdit, ofText: ofText || out.unit === UNIT_5B, ofView, view: viewCount.current });
    } else {
      // Never sent again. A refusal this app knows (`stale`, `finalised`, a record that exists,
      // a block this view does not have at that place) wrote nothing: that is known, and its
      // own sentence stays through the read below. No answer, a server failure and
      // an answer nobody can read all leave it open, because the server can fail after the
      // write and a read can be answered before the write has committed. So nothing here
      // says "not recorded" unless the server said so, and the set-aside text's caption
      // makes no claim either way (decision C).
      const refused = !lost && isRefusal(answer.status, answer.code);
      const typed = out.typed;
      // Kept WITH THE GENERATION before the view is read, so that leaving now cannot lose it.
      // It stays until this unit is decided again from this screen. No later view is compared
      // with what was sent: the screen shows what is recorded and makes no claim about this.
      clearUnit(drafts, out.unit);
      setAsideAll(drafts);                // every other open editor starts again too
      drafts.recovery[out.unit] = {
        kind: lost ? 'lost' : refused ? 'refused' : 'failed', said: refused ? (message as { text: string }).text : '',
        after: drafts.holds.views,      // its sentence waits for the view the read below takes (finding 2)
      };
      // What was typed for this decision is set aside. A decision nothing was typed for sets
      // nothing aside, and leaves what was set aside before where it is (re-check 3, finding 5).
      setAside(drafts, out.unit, typed, undefined, sent?.n);
      // Every open editor closes NOW, not when the read is answered: its draft has gone, the text is shown set aside,
      // and "This editor closed" is said from here on (Codex re-check 3 on PR #34, finding 3).
      nextView();
      const result = await read();        // ONE read, to show what is recorded
      if (result === 'superseded') return;
    }
    done();
  };

  /** A 5a or 5b edit drops every hand-edited document's decision, whatever its text
   *  (ADR-013 decision 6). Say which edits will be lost before it is sent (carried 5). */
  const decide = (out: Outgoing) => {
    const current = viewRef.current;
    if (!current || pendingRef.current || !checkOpen()) return;
    const isStepEdit = (out.unit === UNIT_5A || out.unit === UNIT_5B) && out.action === 'edit';
    if (isStepEdit && DOCS.some((d) => current.units[d].state?.action === 'edited')) {
      setPending({ out, rev: current.review_rev, sha: current.units[out.unit].sha256 });
      return;
    }
    void send(out);
  };

  /** A REFUSAL THAT NAMES ENTRIES DOES NOT OUTLIVE THE LIST IT WAS SENT FOR (Codex re-check 1 on
   *  PR #25, P1; the author's ruling of 13 Dec 2026). "ramipril (entry 2) cannot be confirmed"
   *  is true of the list the server was asked about. Remove entry 1 and entry 2 is another
   *  medicine. So that sentence goes as soon as the list on the screen changes; pressing
   *  Confirm again gives a fresh one. So does one about the edit that was sent: too long, too large, or
   *  could not be built (decisions 63 and 65). Nothing else is cleared: not a message that describes
   *  no list, and not another unit's. */
  const listChanged = () => setNotice((n) => (n && n.unit === UNIT_5A && n.ofList ? null : n));

  /** Discard changes on the medicines list. Where only ticks were given the list is as it was, so `listChanged` is
   *  not called: a sentence about that list is still true and stays, and one about the edit goes with the edit. */
  const listEditDiscarded = () => setNotice((n) => (n && n.unit === UNIT_5A && n.ofListEdit ? null : n));

  /** THE SAME FOR A DOCUMENT'S TEXT (Codex round 1 on PR #26, finding 4; the author's rulings of 14 Dec
   *  2026). "The "MEDICATIONS:" box is not where it was" is true of the text the server was asked about. Type
   *  in that document, start the edit again or close its editor, and the sentence goes; saving again gives a
   *  fresh one. It stays through anything done in another unit, until another decision is sent: that clears
   *  every message (`send`), and must clear this one, because a step decision changes what may be said of the
   *  same text (ruling D: S9 and S10 are for a review in which neither step unit was ever changed). */
  const textChanged = (unit: DocKey | typeof UNIT_5B) => setNotice((n) => (n && n.unit === unit && n.ofText ? null : n));

  /** Something on screen changed while a decision was waiting: it is no longer what the
   *  clinician is looking at, so it is cancelled. */
  const touch = () => {
    edits.current += 1;
    if (pendingRef.current) setPending(null);
    // The first change that is not recorded, and the last one undone: the sentences below are worked out again.
    if (viewRef.current && locallyEdited(viewRef.current, drafts, tab) !== localRef.current) setHoldNo((n) => n + 1);
  };

  const proceed = () => {
    const waiting = pendingRef.current;
    const current = viewRef.current;
    setPending(null);
    if (!waiting || !current) return;
    if (current.review_rev !== waiting.rev || current.units[waiting.out.unit].sha256 !== waiting.sha) return;
    void send(waiting.out);
  };

  if (closed !== null) {
    return (
      <div className="error-box" role="alert">
        <p>{closed.text}</p>
        {closed.retry && (
          <button type="button" className="secondary" onClick={() => void tryAgain()}>{M.buttons.try_again}</button>
        )}
      </div>
    );
  }
  const final = H.finalSent(drafts);
  if (!view) return <p className="muted" aria-busy="true">{final?.outcome === 'waiting' && M.screen.finishing}</p>;

  const meds = view.units[UNIT_5A];
  const advice = view.units[UNIT_5B];
  // Finding 7's class (Codex re-check 2 on PR #34): while a read is answered or the lost-edits dialog waits, no
  // control outside the dialog sends, reads or changes anything. `held` disables the reads (each Try again), and
  // `frozen` every decision control, which a final decision with no answer holds as well.
  const held = busy || pending !== null;
  const frozen = held || !!final;
  /** What a stored, unsettled decision says: the refusal's own sentence, or that the screen
   *  cannot tell. It is the same on every later view, until the unit is decided again here. */
  const recoverySays = (r: Recovery): string => {
    if (r.kind === 'refused') return r.said;
    return r.kind === 'lost' ? M.review.lost.unknown : M.review.failed.unknown;
  };
  // FINDINGS 1 AND 2 OF CODEX RE-CHECK 2 ON PR #34, ONE RULE: a stored sentence is shown only where it is true of
  // the view on screen. A refusal that describes its view (a list, a text, unit_order) only on that view; a
  // sentence kept with an answer ("The screen shows what is recorded", and the rest) only once a view read after
  // that answer is on screen: not while its read is answered, and not after a read that brought nothing newer.
  // The unit's mark is untouched, so its own sentence (H3, H4, H6) shows meanwhile.
  // AND ONLY WHILE THE SCREEN SHOWS NOTHING ELSE (Codex re-check 3, finding 2): an open editor on screen that holds a
  // change shows what is recorded nowhere. The sentence comes back when the change is undone or its editor closed.
  const local = locallyEdited(view, drafts, tab);
  localRef.current = local;
  const noticeShown = (n: Notice | null): n is Notice => n !== null && (!n.ofView || n.view === viewNo);
  const recoveryShown = (r: Recovery | undefined): r is Recovery => !!r && drafts.holds.views > r.after && !local;
  const sayFor = (unit: UnitKey): string | null => {
    if (noticeShown(notice) && notice.unit === unit) return notice.text;
    const r = drafts.recovery[unit];
    return recoveryShown(r) ? recoverySays(r) : null;
  };
  const noticeFor = (unit: UnitKey) => (view.finalised ? null : sayFor(unit));
  /** The unit's sentence on screen is a refusal's (decision 45): it is the one alert there, and a unit to
   *  decide again shows only its Dismiss control beside it. */
  const refusalShown = (unit: UnitKey) => !view.finalised
    && ((noticeShown(notice) && notice.unit === unit)
      || (recoveryShown(drafts.recovery[unit]) && drafts.recovery[unit]?.kind === 'refused'));
  const said = (Object.keys(drafts.recovery) as UnitKey[]).filter((u) => recoveryShown(drafts.recovery[u]))
    .map((u) => sayFor(u) as string);
  if (noticeShown(notice) && !recoveryShown(drafts.recovery[notice.unit])) said.push(notice.text);
  const completed = view.completed_at ? Date.parse(view.completed_at) : NaN;
  const ageMinutes = Number.isFinite(completed) ? Math.floor((now - completed) / 60_000) : 0;
  const allRejected = !view.finalised && DOCS.every((d) => view.units[d].state?.action === 'rejected');
  const handEdited = DOCS.filter((d) => view.units[d].state?.action === 'edited');
  const otherDecided = DOCS.some((d) => view.units[d].state?.action === 'accepted_unchanged');
  const asides = (Object.keys(drafts.unsent) as UnitKey[]).filter((u) => drafts.unsent[u]);
  const titleOf = (unit: UnitKey) =>
    (unit === UNIT_5A ? M.medicines.heading : unit === UNIT_5B ? M.advice.heading : docTitle(unit));

  const renderUnit = (unit: StepKey, blockLines: string[], onStepTouch: (changed: boolean) => void) => (unit === UNIT_5A ? (
    <MedicinesUnit key={viewNo} view={view} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={frozen} notice={noticeFor(UNIT_5A)} refusal={refusalShown(UNIT_5A)} onTouch={onStepTouch} onListChanged={listChanged}
      onDiscarded={listEditDiscarded} onDecide={decide} />
  ) : (
    <AdviceUnit key={viewNo} view={view} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={frozen} notice={noticeFor(UNIT_5B)} refusal={refusalShown(UNIT_5B)} onTouch={onStepTouch}
      onTextChanged={() => textChanged(UNIT_5B)} onDecide={decide} />
  ));

  return (
    <div className="review">
      <p className="patient-label">{fmt(M.screen.label_shown, { label })}</p>
      {ageMinutes >= M.limits.stale_minutes && (
        <p className="flag" role="alert">{fmt(M.screen.stale_flag, { age: ageText(ageMinutes), label })}</p>
      )}
      {newerAt !== null && (
        <p className="flag" role="alert">{fmt(M.screen.newer_flag, { time: localTime(newerAt) })}</p>
      )}
      <p className="muted">{fmt(M.screen.expiry, { time: localDateTime(expiry.current / 1000) })}</p>

      {final && !busy && (
        <div className="warn" role="alert">
          <p>{M.screen.finish_unknown}</p>
          <button type="button" className="secondary" disabled={held} onClick={() => void tryAgain()}>{M.buttons.try_again}</button>
        </div>
      )}
      {/* H2, exactly while it is true: a decision whose answer said nothing, and no view beyond the revision it
          was sent at (holds.ts). Its Try again waits while this screen is busy or the lost-edits dialog is open. */}
      {!final && !view.finalised && H.anyUnknown(drafts) && (
        <div className="warn" role="alert">
          <p>{M.screen.unanswered_unknown}</p>
          <button type="button" className="secondary" disabled={held} onClick={() => void tryAgain()}>{M.buttons.try_again}</button>
        </div>
      )}

      {view.finalised && <p className="ok-box">{M.screen.complete}</p>}
      {/* What a refused or unanswered decision left behind stays on screen when the refresh
          shows the review finalised: the sentence about it, and anything that was typed. */}
      {view.finalised && (said.length > 0 || asides.length > 0) && (
        <div className="recovery">
          {said.map((text) => <p key={text} className="error" role="alert">{text}</p>)}
          {asides.map((u) => <UnsentText key={u} unsent={drafts.unsent[u]} title={titleOf(u)} />)}
        </div>
      )}
      {allRejected && <p className="warn">{M.screen.all_rejected}</p>}
      {!view.finalised && meds.state?.action === 'rejected' && <p className="warn">{M.screen.step_rejected_medicines}</p>}
      {!view.finalised && advice.state?.action === 'rejected' && <p className="warn">{M.screen.step_rejected_advice}</p>}
      {!view.finalised && !view.documents_open && meds.state?.action !== 'rejected'
        && advice.state?.action !== 'rejected' && <p className="steps-first">{M.screen.steps_first}</p>}

      {pending && (
        <div className="dialog" role="alertdialog" aria-label={M.buttons.lost_go}>
          <p>{fmt(M.screen.lost_edits_lead, { documents: listOfDocs(handEdited) })}</p>
          {handEdited.map((d) => (
            <div key={d}>
              <p><strong>{docTitle(d)}</strong></p>
              <LostLines unit={view.units[d]} />
            </div>
          ))}
          <p>{M.screen.lost_edits_tail}</p>
          {otherDecided && <p>{M.screen.lost_edits_other}</p>}
          <button type="button" className="danger" disabled={busy} onClick={proceed}>{M.buttons.lost_go}</button>{' '}
          <button type="button" className="secondary" disabled={busy}
            onClick={() => setPending(null)}>{M.buttons.lost_cancel}</button>
        </div>
      )}

      <div className="tabs" role="tablist">
        {DOCS.map((d) => (
          <button key={d} type="button" role="tab" aria-selected={tab === d} disabled={frozen}
            className={`tab ${tab === d ? 'tab-active' : ''}`} onClick={() => setTab(d)}>
            {docTitle(d)}
          </button>
        ))}
      </div>
      <DocumentPanel
        key={`${tab}:${viewNo}`}
        doc={tab} view={view} drafts={drafts} busy={frozen} notice={noticeFor(tab)} refusal={refusalShown(tab)}
        checkOpen={checkOpen}
        wasReset={wasReset[tab] ?? null}
        renderUnit={tab === 'part_a' ? renderUnit : undefined}
        onTouch={touch}
        onTextChanged={() => textChanged(tab)}
        onDecide={decide}
      />
    </div>
  );
}
