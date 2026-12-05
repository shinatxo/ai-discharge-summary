/**
 * The newer-generation flag across tabs (HAZ-15; ADR-013 decision 13).
 *
 * A tab tells the other tabs of this browser that a generation was started. The message
 * holds a job id and a time and NOTHING else: never the patient label, never the notes
 * (the label stays in the tab it was typed in). BroadcastChannel writes nothing to
 * storage. Where it is missing, the flag works within one tab only.
 */

const CHANNEL = 'discharge-generations';
const ULID = /^[0-9A-HJKMNP-TV-Z]{26}$/;

export interface Started {
  job_id: string;
  started_at: number;
}

function open(): BroadcastChannel | null {
  try {
    return typeof BroadcastChannel === 'function' ? new BroadcastChannel(CHANNEL) : null;
  } catch {
    return null;
  }
}

export function announceStarted(jobId: string, startedAt: number): void {
  const channel = open();
  if (!channel) return;
  const message: Started = { job_id: jobId, started_at: startedAt };
  channel.postMessage(message);
  channel.close();
}

export function listenForStarted(onStarted: (message: Started) => void): () => void {
  const channel = open();
  if (!channel) return () => undefined;
  channel.onmessage = (event: MessageEvent) => {
    const data = event.data as Partial<Started> | null;
    if (data && typeof data.job_id === 'string' && ULID.test(data.job_id)
        && typeof data.started_at === 'number' && Number.isFinite(data.started_at)) {
      onStarted({ job_id: data.job_id, started_at: data.started_at });
    }
  };
  return () => channel.close();
}
