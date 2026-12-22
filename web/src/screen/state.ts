import type { MonitorState } from "../streamPlayer";

export const CREDENTIAL_KEY = "sada.screen.credential";

export type IdleMode = "prayer_times" | "black";

export type MosqueInfo = {
  name: string;
  slug: string;
};

export type ScreenServerState = {
  name: string;
  mosque: MosqueInfo;
  live: boolean;
  since: string | null;
  audio: boolean;
  idle: IdleMode;
  poll_s: number;
  rev: number;
  /** Whether the mosque allows paired screens to show the live numeric recitation position. */
  recitation_screens?: boolean;
  /** Whether the mosque shows French captions of the khutba on its screens. */
  captions_screens?: boolean;
  /** Captions are being produced right now (a khutba on air); absent on an older server. */
  captions_live?: boolean;
};

export type PairingChallenge = {
  deviceCode: string;
  userCode: string;
  expiresAt: number;
  intervalMs: number;
};

/** Failed polls in a row before the "Reconnexion…" badge shows. */
export const OFFLINE_AFTER_FAILURES = 2;

export type ScreenPhase = "boot" | "pairing" | "idle" | "live";

export type ScreenState = {
  phase: ScreenPhase;
  credential: string | null;
  pairing: PairingChallenge | null;
  pairingError: boolean;
  server: ScreenServerState | null;
  offline: boolean;
  /** Consecutive failed polls: the badge waits for OFFLINE_AFTER_FAILURES, a single slow poll is not an outage. */
  pollFailures: number;
  lastPollAt: number | null;
  transport: MonitorState;
  audioBlocked: boolean;
};

export type ScreenEvent =
  | { type: "PAIR_STARTED"; deviceCode: string; userCode: string; expiresIn: number; interval: number; now: number }
  | { type: "PAIR_PENDING"; expiresIn: number; interval: number; now: number }
  | { type: "PAIR_FAILED" }
  | { type: "PAIR_EXPIRED" }
  | { type: "PAIR_APPROVED"; credential: string; name: string; mosque: MosqueInfo }
  | { type: "STATE_RECEIVED"; data: ScreenServerState; now: number }
  | { type: "POLL_FAILED" }
  | { type: "UNAUTHORIZED" }
  | { type: "TRANSPORT_CHANGED"; transport: MonitorState }
  | { type: "AUDIO_BLOCKED"; blocked: boolean };

/** Formats an 8-character pairing code as `ABCD-2345` (strips spaces/hyphens, uppercases, groups by 4). */
export function formatPairingCode(raw: string): string {
  const clean = raw.replace(/[\s-]+/g, "").toUpperCase();
  if (clean.length <= 4) return clean;
  const groups: string[] = [];
  for (let i = 0; i < clean.length; i += 4) {
    groups.push(clean.slice(i, i + 4));
  }
  return groups.join("-");
}

/** Formats remaining seconds for the pairing countdown as `MM:SS` (clamped at `00:00`). */
export function formatCountdown(remainingSeconds: number): string {
  const clamped = Math.max(0, Math.ceil(remainingSeconds));
  const m = Math.floor(clamped / 60);
  const s = clamped % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/** Nightly preventive reload around 04:00 local time, only while idle and never right after boot. */
export function shouldNightlyReload(
  now: Date,
  startedAtMs: number,
  phase: ScreenPhase,
  isOverlay: boolean,
): boolean {
  if (isOverlay || phase !== "idle") return false;
  const uptimeMs = now.getTime() - startedAtMs;
  if (uptimeMs < 10 * 60_000) return false;
  return now.getHours() === 4 && now.getMinutes() < 5;
}

export function initialScreenState(credential: string | null): ScreenState {
  const trimmed = credential?.trim() || null;
  return {
    phase: trimmed ? "boot" : "pairing",
    credential: trimmed,
    pairing: null,
    pairingError: false,
    server: null,
    offline: false,
    pollFailures: 0,
    lastPollAt: null,
    transport: "offline",
    audioBlocked: false,
  };
}

export function screenReducer(state: ScreenState, event: ScreenEvent): ScreenState {
  switch (event.type) {
    case "PAIR_STARTED": {
      if (state.phase !== "pairing") return state;
      return {
        ...state,
        pairing: {
          deviceCode: event.deviceCode,
          userCode: formatPairingCode(event.userCode),
          expiresAt: event.now + Math.max(0, event.expiresIn) * 1000,
          intervalMs: Math.max(1000, event.interval * 1000),
        },
        pairingError: false,
        offline: false,
    pollFailures: 0,
      };
    }

    case "PAIR_PENDING": {
      if (state.phase !== "pairing" || !state.pairing) return state;
      return {
        ...state,
        pairing: {
          ...state.pairing,
          expiresAt: event.now + Math.max(0, event.expiresIn) * 1000,
          intervalMs: Math.max(1000, event.interval * 1000),
        },
        pairingError: false,
        offline: false,
    pollFailures: 0,
      };
    }

    case "PAIR_FAILED": {
      if (state.phase !== "pairing") return state;
      return {
        ...state,
        pairingError: true,
        offline: true,
      };
    }

    case "PAIR_EXPIRED": {
      if (state.phase !== "pairing") return state;
      return {
        ...state,
        pairing: null,
        pairingError: false,
      };
    }

    case "PAIR_APPROVED": {
      return {
        ...state,
        phase: "boot",
        credential: event.credential,
        pairing: null,
        pairingError: false,
        server: null,
        offline: false,
    pollFailures: 0,
        transport: "offline",
        audioBlocked: false,
      };
    }

    case "STATE_RECEIVED": {
      if (state.phase === "pairing") return state;
      if (state.server && event.data.rev < state.server.rev) {
        // Older revision arrived out of order: keep newer state, still clear offline flag.
        return { ...state, offline: false, pollFailures: 0, lastPollAt: event.now };
      }
      const nextPhase: ScreenPhase = event.data.live ? "live" : "idle";
      return {
        ...state,
        phase: nextPhase,
        server: event.data,
        offline: false,
    pollFailures: 0,
        lastPollAt: event.now,
        transport: nextPhase === "live" ? state.transport : "offline",
        audioBlocked: nextPhase === "live" && event.data.audio ? state.audioBlocked : false,
      };
    }

    case "POLL_FAILED": {
      if (state.phase === "pairing") return state;
      // Keep showing whatever was on screen; only raise the discreet offline badge, and only once the
      // server has been unreachable for two polls in a row (a TV must not blink at every slow answer).
      const pollFailures = state.pollFailures + 1;
      return {
        ...state,
        pollFailures,
        offline: pollFailures >= OFFLINE_AFTER_FAILURES,
      };
    }

    case "UNAUTHORIZED": {
      return {
        phase: "pairing",
        credential: null,
        pairing: null,
        pairingError: false,
        server: null,
        offline: false,
    pollFailures: 0,
        lastPollAt: null,
        transport: "offline",
        audioBlocked: false,
      };
    }

    case "TRANSPORT_CHANGED": {
      if (state.phase !== "live") return state;
      return {
        ...state,
        transport: event.transport,
      };
    }

    case "AUDIO_BLOCKED": {
      if (state.phase !== "live") return state;
      return {
        ...state,
        audioBlocked: event.blocked,
      };
    }
  }
}

export function loadCredential(
  storage: Pick<Storage, "getItem"> | null = typeof localStorage !== "undefined" ? localStorage : null,
): string | null {
  try {
    const val = storage?.getItem(CREDENTIAL_KEY);
    return val && val.trim() ? val.trim() : null;
  } catch {
    return null;
  }
}

export function saveCredential(
  credential: string,
  storage: Pick<Storage, "setItem"> | null = typeof localStorage !== "undefined" ? localStorage : null,
): void {
  try {
    storage?.setItem(CREDENTIAL_KEY, credential);
  } catch {
    // Ignore storage errors (private mode / quota).
  }
}

export function clearCredential(
  storage: Pick<Storage, "removeItem"> | null = typeof localStorage !== "undefined" ? localStorage : null,
): void {
  try {
    storage?.removeItem(CREDENTIAL_KEY);
  } catch {
    // Ignore storage errors.
  }
}
