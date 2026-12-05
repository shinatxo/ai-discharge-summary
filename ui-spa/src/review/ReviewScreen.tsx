import { useCallback, useEffect, useRef, useState } from 'react';

import { getReview, postReview } from '../api';
import { AdviceUnit } from './AdviceUnit';
import { DocumentPanel, editedLines } from './DocumentPanel';
import { MedicinesUnit } from './MedicinesUnit';
import type { Outgoing } from './MedicinesUnit';
import { M, ageText, docTitle, fmt, listOfDocs, localDateTime, localTime, reviewMessage } from './text';
import type { Message } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, JobDrafts, ReviewView, StepKey, UnitKey } from './types';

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

/**
 * The review of one generation (ADR-013). Three documents; the two step units are decided
 * where they sit in PART A.
 *
 *  - Documents are read from the review view, never from the status endpoint.
 *  - One decision is one POST. Nothing is ever sent twice by this component: a refusal
 *    that a refresh could explain (`stale`, `finalised`, a server failure, no answer at
 *    all) is followed by ONE read of the view, and the screen then shows what is
 *    recorded. What the clinician had typed is kept beside it, read-only.
 *  - A draft the clinician is typing is bound to the content it was typed against: when
 *    that content's hash changes, the draft is set aside, read-only, never sent.
 */
export function ReviewScreen({ jobId, label, drafts, newerAt, onFinalised }: Props) {
  const [view, setView] = useState<ReviewView | null>(null);
  const [closed, setClosed] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<DocKey>('part_a');
  const [wasReset, setWasReset] = useState<DocKey[]>([]);
  const [pending, setPending] = useState<Outgoing | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const viewRef = useRef<ReviewView | null>(null);
  const sending = useRef(false);
  // Held in a ref so that a parent re-render can never make this component read the view again.
  const finalisedRef = useRef(onFinalised);
  finalisedRef.current = onFinalised;

  /** Take a view as current. Drafts typed against content that has since changed are set
   *  aside; documents that lost their decision are marked for the reset notice. */
  const take = useCallback((next: ReviewView) => {
    const before = viewRef.current;
    if (before) {
      for (const doc of DOCS) {
        if (before.units[doc].sha256 !== next.units[doc].sha256 && drafts.documents[doc] !== undefined) {
          drafts.unsent[doc] = drafts.documents[doc];
          delete drafts.documents[doc];
        }
      }
      if (before.units[UNIT_5B].sha256 !== next.units[UNIT_5B].sha256 && drafts.advice !== undefined) {
        drafts.unsent[UNIT_5B] = drafts.advice;
        delete drafts.advice;
      }
      if (before.units[UNIT_5A].sha256 !== next.units[UNIT_5A].sha256) delete drafts.medicines;
      const lost = DOCS.filter((d) => before.units[d].state !== null && next.units[d].state === null);
      setWasReset((was) => [...was.filter((d) => next.units[d].state === null), ...lost.filter((d) => !was.includes(d))]);
    }
    viewRef.current = next;
    setView(next);
    if (next.finalised) finalisedRef.current();
  }, [drafts]);

  const close = useCallback((message: Message | string) => {
    viewRef.current = null;
    setView(null);
    setClosed(typeof message === 'string' ? message : message.text);
  }, []);

  /** Read the view once. A refusal here means there is no review screen. */
  const read = useCallback(async (): Promise<boolean> => {
    const answer = await getReview(jobId);
    if (answer.kind === 'ok') {
      take(answer.body);
      return true;
    }
    close(answer.kind === 'network' ? M.review.fallback.text : reviewMessage(answer.status, answer.code, answer.detail));
    return false;
  }, [jobId, take, close]);

  useEffect(() => {
    void read();
  }, [read]);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const send = async (out: Outgoing) => {
    const current = viewRef.current;
    if (!current || sending.current) return;
    sending.current = true;
    setBusy(true);
    setNotice(null);
    const answer = await postReview(jobId, {
      unit: out.unit,
      action: out.action,
      review_rev: current.review_rev,
      base_sha256: current.units[out.unit].sha256,
      edit: out.edit,
    });
    if (answer.kind === 'ok') {
      // Recorded: what was typed for this unit is now the view's.
      if (out.unit === UNIT_5A) delete drafts.medicines;
      else if (out.unit === UNIT_5B) delete drafts.advice;
      else delete drafts.documents[out.unit];
      delete drafts.unsent[out.unit];
      take(answer.body);
    } else {
      const message: Message = answer.kind === 'network'
        ? { text: M.review.network.text, after: 'refresh' }
        : reviewMessage(answer.status, answer.code, answer.detail, out.ctx);
      if (message.after === 'closed') {
        close(message);
      } else if (message.after === 'stay') {
        setNotice({ unit: out.unit, text: message.text });
      } else {
        // Never sent again. What was typed is kept, read-only, and the view is read ONCE.
        if (out.unsent !== undefined) drafts.unsent[out.unit] = out.unsent;
        if (out.unit === UNIT_5A) delete drafts.medicines;
        else if (out.unit === UNIT_5B) delete drafts.advice;
        else delete drafts.documents[out.unit];
        if (await read()) setNotice({ unit: out.unit, text: message.text });
      }
    }
    sending.current = false;
    setBusy(false);
  };

  /** A 5a or 5b edit drops every hand-edited document's decision, whatever its text
   *  (ADR-013 decision 6). Say which edits will be lost before it is sent (carried 5). */
  const decide = (out: Outgoing) => {
    const current = viewRef.current;
    if (!current) return;
    const isStepEdit = (out.unit === UNIT_5A || out.unit === UNIT_5B) && out.action === 'edit';
    if (isStepEdit && DOCS.some((d) => current.units[d].state?.action === 'edited')) {
      setPending(out);
      return;
    }
    void send(out);
  };

  if (closed !== null) return <p className="error-box" role="alert">{closed}</p>;
  if (!view) return <p className="muted" aria-busy="true" />;

  const meds = view.units[UNIT_5A];
  const advice = view.units[UNIT_5B];
  const noticeFor = (unit: UnitKey) => (notice && notice.unit === unit ? notice.text : null);
  const completed = view.completed_at ? Date.parse(view.completed_at) : NaN;
  const ageMinutes = Number.isFinite(completed) ? Math.floor((now - completed) / 60_000) : 0;
  const allRejected = !view.finalised && DOCS.every((d) => view.units[d].state?.action === 'rejected');
  const handEdited = DOCS.filter((d) => view.units[d].state?.action === 'edited');
  const otherDecided = DOCS.some((d) => {
    const action = view.units[d].state?.action;
    return action === 'accepted_unchanged';
  });

  const renderUnit = (unit: StepKey, blockLines: string[]) => (unit === UNIT_5A ? (
    <MedicinesUnit key={`${view.review_rev}:${meds.sha256}`} unit={meds} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={busy} notice={noticeFor(UNIT_5A)} onDecide={decide} />
  ) : (
    <AdviceUnit key={`${view.review_rev}:${advice.sha256}`} unit={advice} blockLines={blockLines} drafts={drafts}
      locked={view.finalised} busy={busy} notice={noticeFor(UNIT_5B)} onDecide={decide} />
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
              <pre className="doc-text">{editedLines(view.units[d]).join('\n')}</pre>
            </div>
          ))}
          <p>{M.screen.lost_edits_tail}</p>
          {otherDecided && <p>{M.screen.lost_edits_other}</p>}
          <button type="button" className="danger" disabled={busy}
            onClick={() => { const out = pending; setPending(null); void send(out); }}>{M.buttons.lost_go}</button>{' '}
          <button type="button" className="secondary" disabled={busy}
            onClick={() => setPending(null)}>{M.buttons.lost_cancel}</button>
        </div>
      )}

      <div className="tabs" role="tablist">
        {DOCS.map((d) => (
          <button key={d} type="button" role="tab" aria-selected={tab === d}
            className={`tab ${tab === d ? 'tab-active' : ''}`} onClick={() => setTab(d)}>
            {docTitle(d)}
          </button>
        ))}
      </div>
      <DocumentPanel
        key={`${tab}:${view.review_rev}:${view.units[tab].sha256}`}
        doc={tab} view={view} drafts={drafts} busy={busy} notice={noticeFor(tab)}
        wasReset={wasReset.includes(tab)}
        renderUnit={tab === 'part_a' ? renderUnit : undefined}
        onDecide={decide}
      />
    </div>
  );
}
