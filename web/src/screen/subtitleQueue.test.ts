import { describe, expect, it } from "vitest";
import { SubtitleQueue } from "./subtitleQueue";
import { CAPTIONS_STALE_MS, type ShownCaption } from "./useCaptions";

const say = (seq: number, text: string, kind: "speech" | "verse" = "speech") =>
  ({ seq, text, kind, ref: kind === "verse" ? "2:255" : null, until: 0 }) as unknown as ShownCaption;
const long = (n: number) => "x".repeat(n);

/** What is on the picture at each second. */
function play(arrivals: Record<number, ShownCaption[]>, seconds: number): number[][] {
  const q = new SubtitleQueue();
  let all: ShownCaption[] = [];
  return Array.from({ length: seconds }, (_, s) => {
    all = [...all, ...(arrivals[s] ?? []).map((c) => ({ ...c, until: 1000 + s * 1000 + CAPTIONS_STALE_MS }))];
    return q.update(all, 1000 + s * 1000).lines.map((c) => c.seq);
  });
}

describe("SubtitleQueue", () => {
  it("leaves a verse the time to be read before the speech that came with it", () => {
    const seen = play({ 0: [say(1, long(150), "verse"), say(2, "Et après")] }, 13);
    expect(seen.slice(0, 10)).toEqual(Array(10).fill([1]));
    expect(seen[11]).toEqual([2]);
  });

  it("adds a short sentence under the one being read", () => {
    const seen = play({ 0: [say(1, "Une")], 1: [say(2, "Deux")] }, 3);
    expect(seen).toEqual([[1], [1, 2], [1, 2]]);
  });

  it("goes faster when sentences pile up, and drops speech that waited too long, never a verse", () => {
    const pile = Array.from({ length: 6 }, (_, i) => say(i + 1, long(300), i === 5 ? "verse" : "speech"));
    const shown = play({ 0: pile }, 60).flat();
    expect(shown).toContain(6);
    expect(new Set(shown).size).toBeLessThan(6);
  });

  it("leaves the picture free once nothing is said, and starts again when the numbers do", () => {
    const seen = play({ 0: [say(8, "Avant")], 12: [say(1, "Après")] }, 14);
    expect(seen[1]).toEqual([8]);
    expect(seen[10]).toEqual([]);
    expect(seen[12]).toEqual([1]);
  });
});
