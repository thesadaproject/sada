import { useEffect, useState } from "react";
import {
  fetchRecitationPosition,
  type RecitationPosition,
} from "./api";

export const RECITATION_POLL_MS = 1_000;
/** While the server answers "disabled" or "not live": it may disagree with /screen/state for a moment. */
export const RECITATION_IDLE_POLL_MS = 5_000;
/** A position this old is dropped (the server's own expiry), so a silent server never freezes a verse. */
export const RECITATION_STALE_MS = 15_000;
export const RECITATION_MAX_BACKOFF_MS = 30_000;

export type RecitationPositionState = {
  position: RecitationPosition | null;
  ageMs: number | null;
  error: boolean;
};

type StoredState = { key: string; value: RecitationPositionState } | null;
const EMPTY: RecitationPositionState = { position: null, ageMs: null, error: false };

/** Polls the numeric verse position while the screen is live and the mosque enabled it. `position` is
 *  `null` as soon as the server says so, and in any case `RECITATION_STALE_MS` after it was produced. */
export function useRecitationPosition(
  credential: string | null,
  live: boolean,
  enabled: boolean,
): RecitationPositionState {
  const [stored, setStored] = useState<StoredState>(null);
  const activeKey = credential && live && enabled ? credential : "";

  useEffect(() => {
    if (!credential || !live || !enabled) return;

    let cancelled = false;
    let timer: number | undefined;
    let expiry: number | undefined;
    let controller: AbortController | undefined;
    let failures = 0;

    const store = (change: (current: RecitationPositionState) => RecitationPositionState) =>
      setStored((current) => ({
        key: activeKey,
        value: change(current?.key === activeKey ? current.value : EMPTY),
      }));
    const forget = () => store((current) => ({ ...EMPTY, error: current.error }));

    const poll = async () => {
      controller = new AbortController();
      const result = await fetchRecitationPosition(credential, controller.signal);
      if (cancelled) return;

      if (result.kind === "ok") {
        failures = 0;
        const { data } = result;
        const following = data.enabled && data.live;
        const left = RECITATION_STALE_MS - (data.age_ms ?? 0);
        const position = following && left > 0 ? data.position : null;
        window.clearTimeout(expiry);
        if (position) expiry = window.setTimeout(forget, left);
        store(() => ({ position, ageMs: position ? data.age_ms : null, error: false }));
        timer = window.setTimeout(poll, following ? RECITATION_POLL_MS : RECITATION_IDLE_POLL_MS);
        return;
      }

      if (result.kind === "unauthorized") {
        // The screen's own state poll sends it back to pairing.
        window.clearTimeout(expiry);
        store(() => ({ ...EMPTY, error: true }));
        return;
      }
      failures += 1;
      store((current) => ({ ...current, error: true }));
      timer = window.setTimeout(
        poll,
        Math.min(RECITATION_MAX_BACKOFF_MS, RECITATION_POLL_MS * 2 ** Math.min(failures, 5)),
      );
    };

    void poll();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      window.clearTimeout(expiry);
      controller?.abort();
      // A position from before a drop must not come back with the next live.
      setStored(null);
    };
  }, [activeKey, credential, enabled, live]);

  return activeKey && stored?.key === activeKey ? stored.value : EMPTY;
}
