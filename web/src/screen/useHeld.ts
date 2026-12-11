import { useEffect, useState } from "react";

export const RECITATION_HOLD_MS = 90_000;

/** True as soon as `on` is, and for `holdMs` after: the layout of a Sada Screen must not swing at every ruku and
 *  sujud. `active: false` (no live, setting off) forgets it at once. */
export function useHeld(on: boolean, active: boolean, holdMs = RECITATION_HOLD_MS): boolean {
  const [held, setHeld] = useState(false);
  const next = active && (on || held);
  if (held !== next) setHeld(next);

  useEffect(() => {
    if (on || !held) return;
    const timer = window.setTimeout(() => setHeld(false), holdMs);
    return () => window.clearTimeout(timer);
  }, [on, held, holdMs]);

  return next;
}
