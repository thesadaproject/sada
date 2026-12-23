import { useEffect, useState } from "react";
import { fetchCaptions, type CaptionSegment } from "./api";

export const CAPTIONS_POLL_MS = 1_000;
export const CAPTIONS_IDLE_POLL_MS = 5_000;
/** A sentence leaves the screen this long after the server received it, even if nothing replaces it. */
export const CAPTIONS_STALE_MS = 45_000;
export const CAPTIONS_MAX_BACKOFF_MS = 30_000;
export const CAPTIONS_KEPT = 8;

export type ShownCaption = CaptionSegment & { until: number };
/** `off`: another scene than the khutba is on air (prayer, end screen), nothing may stay over it. */
export type Captions = { captions: ShownCaption[]; off: boolean };
type Stored = { key: string; segments: ShownCaption[]; off: boolean } | null;
const NONE: ShownCaption[] = [];

/** The last French sentences of the khutba, oldest first, while the screen is live and the mosque enabled them. */
export function useCaptions(
  credential: string | null,
  live: boolean,
  enabled: boolean,
): Captions {
  const [stored, setStored] = useState<Stored>(null);
  const key = credential && live && enabled ? credential : "";

  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    let failures = 0;
    let after = 0;
    let kept: ShownCaption[] = [];
    let off = false;

    /** Drops what is too old; true when something left. */
    const prune = () => {
      const now = Date.now();
      const fresh = kept.filter((s) => s.until > now).slice(-CAPTIONS_KEPT);
      const changed = fresh.length !== kept.length;
      kept = fresh;
      return changed;
    };
    const store = () => setStored({ key, segments: kept, off });

    const poll = async () => {
      controller = new AbortController();
      const result = await fetchCaptions(key, after, controller.signal);
      if (cancelled) return;
      if (result.kind === "unauthorized") return; // the screen's own state poll sends it back to pairing
      let wait = CAPTIONS_IDLE_POLL_MS;
      const before = kept;
      const wasOff = off;
      if (result.kind === "ok") {
        failures = 0;
        const { data } = result;
        const following = data.enabled && data.live;
        if (following && data.seq < after) {
          // The server restarted: its numbers start again, and so do we.
          after = 0;
          wait = 0;
        } else {
          after = data.seq;
          off = data.khutba === false;
          if (following) wait = CAPTIONS_POLL_MS;
          if (following && !off) {
            const now = Date.now();
            const known = new Set(kept.map((s) => s.seq));
            kept = [
              ...kept,
              ...data.segments
                .filter((s) => !known.has(s.seq))
                .map((s) => ({ ...s, until: now + CAPTIONS_STALE_MS - s.age_ms })),
            ];
          } else {
            kept = [];
          }
        }
      } else {
        failures += 1;
        wait = Math.min(CAPTIONS_MAX_BACKOFF_MS, CAPTIONS_POLL_MS * 2 ** Math.min(failures, 5));
      }
      prune();
      if (off !== wasOff || kept.length !== before.length || kept.some((s, i) => s.seq !== before[i].seq)) store();
      timer = window.setTimeout(poll, wait);
    };
    const expire = () => {
      if (prune()) store();
      ticker = window.setTimeout(expire, 1_000);
    };
    let ticker = window.setTimeout(expire, 1_000);

    void poll();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      window.clearTimeout(ticker);
      controller?.abort();
      setStored(null);
    };
  }, [key]);

  const current = key && stored?.key === key ? stored : null;
  return { captions: current?.segments ?? NONE, off: current?.off ?? false };
}
