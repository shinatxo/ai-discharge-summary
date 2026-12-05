import { useCallback, useEffect, useRef, useState } from 'react';

import { getReview, postReview } from '../api';
import { AdviceUnit } from './AdviceUnit';
import { DocumentPanel } from './DocumentPanel';
import { clearUnit, lostEdits, outcomeOf, reconcile } from './drafts';
import { MedicinesUnit } from './MedicinesUnit';
import type { Outgoing } from './MedicinesUnit';
import { M, ageText, docTitle, fmt, listOfDocs, localDateTime, localTime, reviewMessage } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, JobDrafts, ReviewView, StepKey, UnitKey } from './types';
import { UnsentText } from './UnsentText';

interface Props {
  jobId: string;
  label: string;
  /** What the clinician has typed and not sent, for THIS generation only. */
  drafts: JobDrafts;
  /** When a newer generation was started in this browser, or null. */
  newerAt: number | null;
  onFinalised: () => void;
}

interface Notice { unit: UnitKey; text: string }
// "Removed: " and "Added: ", said in words as well as shown by the strike-through and the
// underline (CSO ruling 4 of 5 Dec 2026). The line itself goes in the <del> or <ins>.
const [REMOVED] = M.screen.lost_removed.split('{line}');
const [ADDED] = M.screen.lost_added.split('{line}');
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
 *  - A SUPERSEDED ANSWER CHANGES NOTHING (finding 7). Every request notes the mount it
 *    was made in and its own number. An answer is used only if both are still current:
 *    after a switch to another generation, a StrictMode re-run or a newer request, it
 *    touches no state and no draft. A view never replaces one with a higher `review_rev`.
 *  - AFTER A LOST ANSWER THE SCREEN SAYS WHAT THE REFRESHED VIEW SHOWS (finding 8):
 *    recorded, not recorded, or that it cannot tell. It never says "not saved" beside
 *    saved text.
 *  - NOTHING CHANGES BETWEEN A DECISION BEING BUILT AND BEING SENT (finding 4). While the
 *    lost-edits dialog is open every other control is disabled; any change that still
 *    gets through, and any new view, cancels the waiting decision; and it is sent only if
 *    the view is still the one it was built on.
 */
export function ReviewScreen({ jobId, label, drafts, newerAt, onFinalised }: Props) {
  const [view, setView] = useState<ReviewView | null>(null);
  const [closed, setClosed] = useState<Closed | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<DocKey>('part_a');
  const [wasReset, setWasReset] = useState<Partial<Record<DocKey, ResetKind>>>({});
  const [pending, setPendingState] = useState<Pending | null>(null);
  const [now, setNow] = useState(() => Date.now());
  // Counts the refreshes that follow a refused or unanswered decision. It is part of every
  // editor's key, so each editor starts again from the view even when the view that comes
  // back is the one already on screen (a decision that never reached the server).
  const [epoch, setEpoch] = useState(0);
  const viewRef = useRef<ReviewView | null>(null);
  const pendingRef = useRef<Pending | null>(null);
  const sending = useRef(false);
  /** The mount this code is running in; moved on every unmount (and StrictMode re-run). */
  const life = useRef(0);
  /** The newest request made by this component. */
  const req = useRef(0);
  // Held in a ref so that a parent re-render can never make this component read the view again.
  const finalisedRef = useRef(onFinalised);
  finalisedRef.current = onFinalised;

  const setPending = useCallback((next: Pending | null) => {
    pendingRef.current = next;
    setPendingState(next);
  }, []);

  /** Take a view as current, unless it is older than the one on screen. Every draft is
   *  held to it; documents that lost their decision are marked for the reset notice,
   *  with the kind of decision they lost; a waiting decision is cancelled. */
  const take = useCallback((next: ReviewView) => {
    const before = viewRef.current;
    if (before && next.review_rev < before.review_rev) return;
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
    if (next.finalised) finalisedRef.current();
  }, [drafts, setPending]);

  const close = useCallback((text: string, retry = false) => {
    viewRef.current = null;
    setPending(null);
    setView(null);
    setClosed({ text, retry });
  }, [setPending]);

  /** Read the view once. A refusal here means there is no review screen. */
  const read = useCallback(async (): Promise<'ok' | 'failed' | 'superseded'> => {
    const mine = life.current;
    req.current += 1;
    const number = req.current;
    const answer = await getReview(jobId);
    if (life.current !== mine || req.current !== number) return 'superseded';
    if (answer.kind === 'ok') {
      take(answer.body);
      return 'ok';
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
  }, [jobId, take, close]);

  useEffect(() => {
    life.current += 1;
    void read();
    return () => {
      life.current += 1;             // every answer still in flight is now superseded
      sending.current = false;
    };
  }, [read]);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  /** "Try again": ONE read of the view and nothing else. A GET is safe to repeat; nothing
   *  is ever read again by itself, and nothing is sent (CSO ruling 8, 5 Dec 2026). The
   *  control leaves the page as soon as it is pressed, so a second press has nothing to
   *  press until this read has been answered. */
  const tryAgain = async () => {
    setClosed(null);
    await read();
  };

  const send = async (out: Outgoing) => {
    const before = viewRef.current;
    if (!before || sending.current) return;
    const mine = life.current;
    req.current += 1;
    const number = req.current;
    const current = () => life.current === mine && req.current === number;
    sending.current = true;
    setBusy(true);
    setNotice(null);
    const answer = await postReview(jobId, {
      unit: out.unit,
      action: out.action,
      review_rev: before.review_rev,
      base_sha256: before.units[out.unit].sha256,
      edit: out.edit,
    });
    if (!current()) return;          // superseded: no state, no draft, no read
    const done = () => {
      sending.current = false;
      setBusy(false);
    };
    if (answer.kind === 'ok') {
      // Recorded: what was typed for this unit is now the view's.
      clearUnit(drafts, out.unit);
      delete drafts.unsent[out.unit];
      take(answer.body);
      done();
      return;
    }
    const lost = answer.kind === 'network';
    const message = lost ? null : reviewMessage(answer.status, answer.code, answer.detail, out.ctx);
    if (message && message.after === 'closed') {
      close(message.text);
    } else if (message && message.after === 'stay') {
      setNotice({ unit: out.unit, text: message.text });
    } else {
      // Never sent again. The view is read ONCE, every editor starts again from it, and
      // the screen says what the view shows about the decision that was sent.
      const typed = out.sent.text;
      clearUnit(drafts, out.unit);
      delete drafts.unsent[out.unit];
      setEpoch((n) => n + 1);
      const result = await read();
      if (result === 'superseded') return;
      if (result === 'failed') {
        // No view to compare with: the typed text is kept, with no claim about it.
        if (typed !== undefined) drafts.unsent[out.unit] = { text: typed, saved: 'unknown' };
        done();
        return;
      }
      const outcome = outcomeOf(before, viewRef.current as ReviewView, out.sent);
      // A refusal this app has its own sentence for (`stale`, `finalised`, a record that
      // exists) wrote nothing: that is known. A server failure or an answer nobody can
      // read leaves it open.
      const refusedOutright = message !== null && message.text !== M.review.fallback.text;
      if (outcome !== 'recorded' && typed !== undefined) {
        drafts.unsent[out.unit] = { text: typed, saved: outcome === 'not_recorded' || refusedOutright ? 'no' : 'unknown' };
      }
      let text = (message as { text: string } | null)?.text ?? '';
      if (!refusedOutright) {
        // No answer at all, or one the server failed or nobody can read: the server can fail
        // after the write, so both are as uncertain, and the screen says what the view shows.
        const said = lost ? M.review.lost : M.review.failed;
        if (outcome === 'recorded') text = said.recorded;
        // "Your text is below" is only said where there is text below.
        else if (outcome === 'not_recorded') text = typed !== undefined ? said.not_recorded : said.not_recorded_no_text;
        else text = said.unknown;
      }
      setNotice({ unit: out.unit, text });
    }
    done();
  };

  /** A 5a or 5b edit drops every hand-edited document's decision, whatever its text
   *  (ADR-013 decision 6). Say which edits will be lost before it is sent (carried 5). */
  const decide = (out: Outgoing) => {
    const current = viewRef.current;
    if (!current || pendingRef.current) return;
    const isStepEdit = (out.unit === UNIT_5A || out.unit === UNIT_5B) && out.action === 'edit';
    if (isStepEdit && DOCS.some((d) => current.units[d].state?.action === 'edited')) {
      setPending({ out, rev: current.review_rev, sha: current.units[out.unit].sha256 });
      return;
    }
    void send(out);
  };

  /** Something on screen changed while a decision was waiting: it is no longer what the
   *  clinician is looking at, so it is cancelled. */
  const touch = () => {
    if (pendingRef.current) setPending(null);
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
  if (!view) return <p className="muted" aria-busy="true" />;

  const meds = view.units[UNIT_5A];
  const advice = view.units[UNIT_5B];
  const frozen = busy || pending !== null;
  const noticeFor = (unit: UnitKey) => (!view.finalised && notice && notice.unit === unit ? notice.text : null);
  const completed = view.completed_at ? Date.parse(view.completed_at) : NaN;
  const ageMinutes = Number.isFinite(completed) ? Math.floor((now - completed) / 60_000) : 0;
  const allRejected = !view.finalised && DOCS.every((d) => view.units[d].state?.action === 'rejected');
  const handEdited = DOCS.filter((d) => view.units[d].state?.action === 'edited');
  const otherDecided = DOCS.some((d) => view.units[d].state?.action === 'accepted_unchanged');
  const setAside = (Object.keys(drafts.unsent) as UnitKey[]).filter((u) => drafts.unsent[u]);
  const titleOf = (unit: UnitKey) =>
    (unit === UNIT_5A ? M.medicines.heading : unit === UNIT_5B ? M.advice.heading : docTitle(unit));

  const renderUnit = (unit: StepKey, blockLines: string[]) => (unit === UNIT_5A ? (
    <MedicinesUnit key={`${epoch}:${view.review_rev}:${meds.sha256}`} view={view} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={frozen} notice={noticeFor(UNIT_5A)} onTouch={touch} onDecide={decide} />
  ) : (
    <AdviceUnit key={`${epoch}:${view.review_rev}:${advice.sha256}`} view={view} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={frozen} notice={noticeFor(UNIT_5B)} onTouch={touch} onDecide={decide} />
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
      <p className="muted">{fmt(M.screen.expiry, { time: localDateTime(view.expires_at) })}</p>

      {view.finalised && <p className="ok-box">{M.screen.complete}</p>}
      {/* What a refused or unanswered decision left behind stays on screen when the refresh
          shows the review finalised: the sentence about it, and anything that was typed. */}
      {view.finalised && (notice !== null || setAside.length > 0) && (
        <div className="recovery">
          {notice && <p className="error" role="alert">{notice.text}</p>}
          {setAside.map((u) => <UnsentText key={u} unsent={drafts.unsent[u]} title={titleOf(u)} />)}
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
              <ul className="lost-lines">
                {lostEdits(view.units[d]).map((l, i) => (l.kind === 'removed'
                  ? <li key={i}>{REMOVED}<del>{l.line}</del></li>
                  : <li key={i}>{ADDED}<ins>{l.line}</ins></li>))}
              </ul>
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
          <button key={d} type="button" role="tab" aria-selected={tab === d} disabled={pending !== null}
            className={`tab ${tab === d ? 'tab-active' : ''}`} onClick={() => setTab(d)}>
            {docTitle(d)}
          </button>
        ))}
      </div>
      <DocumentPanel
        key={`${tab}:${epoch}:${view.review_rev}:${view.units[tab].sha256}`}
        doc={tab} view={view} drafts={drafts} busy={frozen} notice={noticeFor(tab)}
        wasReset={wasReset[tab] ?? null}
        renderUnit={tab === 'part_a' ? renderUnit : undefined}
        onTouch={touch}
        onDecide={decide}
      />
    </div>
  );
}
