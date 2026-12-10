import { useEffect, useState } from "react";
import {
  fetchRecitationPosition,
  type RecitationPosition,
} from "./api";

export const RECITATION_POLL_MS = 1_000;
export const RECITATION_MAX_BACKOFF_MS = 30_000;

export type RecitationPositionState = {
  position: RecitationPosition | null;
  ageMs: number | null;
  error: boolean;
};

type StoredState = { key: string; value: RecitationPositionState } | null;
const EMPTY: RecitationPositionState = { position: null, ageMs: null, error: false };

/** Polls numeric verse position only while the screen is live and the mosque enabled it. */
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
    let controller: AbortController | undefined;
    let failures = 0;

    const poll = async () => {
      controller = new AbortController();
      const result = await fetchRecitationPosition(credential, controller.signal);
      if (cancelled) return;

      if (result.kind === "ok") {
        failures = 0;
        const { data } = result;
        setStored({
          key: activeKey,
          value: {
            position: data.enabled && data.live ? data.position : null,
            ageMs: data.enabled && data.live ? data.age_ms : null,
            error: false,
          },
        });
        if (data.enabled && data.live) timer = window.setTimeout(poll, RECITATION_POLL_MS);
        return;
      }

      failures += 1;
      setStored((current) => ({
        key: activeKey,
        value: { ...(current?.key === activeKey ? current.value : EMPTY), error: true },
      }));
      if (result.kind !== "unauthorized") {
        const delay = Math.min(RECITATION_MAX_BACKOFF_MS, RECITATION_POLL_MS * 2 ** Math.min(failures, 5));
        timer = window.setTimeout(poll, delay);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
      controller?.abort();
    };
  }, [activeKey, credential, enabled, live]);

  return activeKey && stored?.key === activeKey ? stored.value : EMPTY;
}
