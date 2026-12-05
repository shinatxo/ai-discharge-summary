/**
 * An in-memory BroadcastChannel for the tests. Node has one, but under jsdom its events
 * are not jsdom's, and a test needs to read what was sent anyway: `sent` is every message
 * any tab of the test posted (ruling c2: job ids and times only).
 */
export class FakeBroadcastChannel {
  static open: FakeBroadcastChannel[] = [];
  static sent: { channel: string; data: unknown }[] = [];

  onmessage: ((event: { data: unknown }) => void) | null = null;

  constructor(public readonly name: string) {
    FakeBroadcastChannel.open.push(this);
  }

  postMessage(data: unknown): void {
    // As the real one does: a structured clone, delivered to every OTHER open channel.
    const copy = structuredClone(data);
    FakeBroadcastChannel.sent.push({ channel: this.name, data: copy });
    for (const other of FakeBroadcastChannel.open) {
      if (other !== this && other.name === this.name) other.onmessage?.({ data: structuredClone(copy) });
    }
  }

  close(): void {
    FakeBroadcastChannel.open = FakeBroadcastChannel.open.filter((c) => c !== this);
  }

  static reset(): void {
    FakeBroadcastChannel.open = [];
    FakeBroadcastChannel.sent = [];
  }
}
