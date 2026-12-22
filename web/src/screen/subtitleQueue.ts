import { CAPTIONS_STALE_MS, type ShownCaption } from "./useCaptions";

/** Two sentences share the subtitle only when they stay short together: the picture comes first. */
const TOGETHER_MAX = 150;
const CHARS_PER_S = 15;
const SHORTEST_MS = 1_800;
const LONGEST_MS = 25_000;
/** Nothing follows: the text leaves this long after it could be read. */
const LINGER_MS = 5_000;
/** Speech that waited longer is skipped: the imam is already elsewhere. A verse is always shown. */
const LATE_MS = 20_000;

const keyOf = (c: ShownCaption) => `${c.seq}:${c.text}`;
/** By the server's clock: a page opened in the middle of a khutba does not replay the last sentences. */
const saidAt = (c: ShownCaption) => c.until - CAPTIONS_STALE_MS;
const lengthOf = (lines: ShownCaption[]) => lines.reduce((n, c) => n + c.text.length, 0);
const fits = (a: ShownCaption, b: ShownCaption) =>
  a.kind === "speech" && b.kind === "speech" && a.text.length + b.text.length <= TOGETHER_MAX;

/** Which captions are on the picture now (pure, injected clock). Several arrive at once: each one stays for the time
 *  it takes to read it, a little less when others are waiting. */
export class SubtitleQueue {
  private known = new Set<string>();
  private waiting: ShownCaption[] = [];
  private lines: ShownCaption[] = [];
  private since = 0;

  /** The captions to show, and in how many ms to ask again (null: only when new captions arrive). */
  update(captions: ShownCaption[], now: number): { lines: ShownCaption[]; nextMs: number | null } {
    for (const c of captions) {
      if (this.known.has(keyOf(c))) continue;
      this.known.add(keyOf(c));
      this.waiting.push(c);
    }
    const there = new Set([...captions, ...this.waiting, ...this.lines].map(keyOf));
    for (const k of this.known) if (!there.has(k)) this.known.delete(k);
    this.waiting = this.waiting.filter((c) => c.kind === "verse" || now - saidAt(c) < LATE_MS);

    const only = this.lines.length === 1 ? this.lines[0] : null;
    if (only && this.waiting[0] && now - this.since < this.readMs() + LINGER_MS && fits(only, this.waiting[0])) {
      this.lines = [only, this.waiting.shift()!];
      this.since = now;
    } else if (this.waiting.length > 0 && now - this.since >= this.readMs()) {
      const next = this.waiting.shift()!;
      this.lines = this.waiting[0] && fits(next, this.waiting[0]) ? [next, this.waiting.shift()!] : [next];
      this.since = now;
    } else if (this.waiting.length === 0 && now - this.since >= this.readMs() + LINGER_MS) {
      this.lines = [];
    }
    if (this.lines.length === 0) return { lines: this.lines, nextMs: null };
    const end = this.since + this.readMs() + (this.waiting.length > 0 ? 0 : LINGER_MS);
    return { lines: this.lines, nextMs: Math.max(50, end - now) };
  }

  private readMs(): number {
    if (this.lines.length === 0) return 0;
    const pace = this.waiting.length <= 1 ? 1 : this.waiting.length === 2 ? 0.75 : 0.5;
    return pace * Math.min(LONGEST_MS, Math.max(SHORTEST_MS, (1000 * lengthOf(this.lines)) / CHARS_PER_S));
  }
}
