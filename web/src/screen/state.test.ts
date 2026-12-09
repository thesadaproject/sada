import { describe, expect, it, vi } from "vitest";
import {
  CREDENTIAL_KEY,
  clearCredential,
  formatCountdown,
  formatPairingCode,
  initialScreenState,
  loadCredential,
  saveCredential,
  screenReducer,
  shouldNightlyReload,
  type ScreenServerState,
} from "./state";

const baseServer: ScreenServerState = {
  name: "Salle femmes",
  mosque: { name: "Mosquée Al-Nour", slug: "al-nour" },
  live: false,
  since: null,
  audio: false,
  idle: "prayer_times",
  poll_s: 5,
  rev: 1,
};

describe("formatPairingCode", () => {
  it("formats 8 raw characters as ABCD-2345", () => {
    expect(formatPairingCode("abcd2345")).toBe("ABCD-2345");
    expect(formatPairingCode("ABCD2345")).toBe("ABCD-2345");
  });

  it("normalizes existing hyphens and whitespace", () => {
    expect(formatPairingCode("ABCD-2345")).toBe("ABCD-2345");
    expect(formatPairingCode("  ab cd - 23 45  ")).toBe("ABCD-2345");
  });

  it("handles short, empty, and longer inputs gracefully", () => {
    expect(formatPairingCode("")).toBe("");
    expect(formatPairingCode("ab")).toBe("AB");
    expect(formatPairingCode("abcd")).toBe("ABCD");
    expect(formatPairingCode("abcd2345xy")).toBe("ABCD-2345-XY");
  });
});

describe("formatCountdown", () => {
  it("formats minutes and seconds with zero padding", () => {
    expect(formatCountdown(600)).toBe("10:00");
    expect(formatCountdown(65)).toBe("01:05");
    expect(formatCountdown(4.2)).toBe("00:05");
    expect(formatCountdown(0)).toBe("00:00");
    expect(formatCountdown(-12)).toBe("00:00");
  });
});

describe("shouldNightlyReload", () => {
  const fourAm = new Date(2026, 5, 10, 4, 2, 0);
  const longUptime = fourAm.getTime() - 20 * 60_000;
  const freshBoot = fourAm.getTime() - 2 * 60_000;

  it("triggers only at 04:00-04:04 local when idle, non-overlay, and up for >= 10 min", () => {
    expect(shouldNightlyReload(fourAm, longUptime, "idle", false)).toBe(true);
    expect(shouldNightlyReload(fourAm, freshBoot, "idle", false)).toBe(false);
    expect(shouldNightlyReload(fourAm, longUptime, "live", false)).toBe(false);
    expect(shouldNightlyReload(fourAm, longUptime, "pairing", false)).toBe(false);
    expect(shouldNightlyReload(fourAm, longUptime, "boot", false)).toBe(false);
    expect(shouldNightlyReload(fourAm, longUptime, "idle", true)).toBe(false);
    expect(shouldNightlyReload(new Date(2026, 5, 10, 4, 5, 0), longUptime, "idle", false)).toBe(false);
    expect(shouldNightlyReload(new Date(2026, 5, 10, 3, 59, 0), longUptime, "idle", false)).toBe(false);
  });
});

describe("credential storage helpers", () => {
  it("reads, writes, and clears under sada.screen.credential", () => {
    const map = new Map<string, string>();
    const storage = {
      getItem: (k: string) => map.get(k) ?? null,
      setItem: (k: string, v: string) => void map.set(k, v),
      removeItem: (k: string) => void map.delete(k),
    };
    expect(loadCredential(storage)).toBeNull();
    saveCredential("sscr_1.secret", storage);
    expect(map.get(CREDENTIAL_KEY)).toBe("sscr_1.secret");
    expect(loadCredential(storage)).toBe("sscr_1.secret");
    clearCredential(storage);
    expect(loadCredential(storage)).toBeNull();
  });

  it("swallows storage exceptions cleanly", () => {
    const broken = {
      getItem: vi.fn(() => { throw new Error("blocked"); }),
      setItem: vi.fn(() => { throw new Error("quota"); }),
      removeItem: vi.fn(() => { throw new Error("blocked"); }),
    };
    expect(loadCredential(broken)).toBeNull();
    expect(() => saveCredential("sscr_1.secret", broken)).not.toThrow();
    expect(() => clearCredential(broken)).not.toThrow();
  });
});

describe("screenReducer", () => {
  it("starts in pairing when no credential is stored, or boot when one exists", () => {
    expect(initialScreenState(null).phase).toBe("pairing");
    expect(initialScreenState("   ").phase).toBe("pairing");
    const paired = initialScreenState("sscr_12.xyz");
    expect(paired.phase).toBe("boot");
    expect(paired.credential).toBe("sscr_12.xyz");
  });

  it("handles pairing lifecycle: start -> pending -> expired -> start -> approved", () => {
    let s = initialScreenState(null);
    s = screenReducer(s, {
      type: "PAIR_STARTED",
      deviceCode: "dev-1",
      userCode: "abcd2345",
      expiresIn: 600,
      interval: 5,
      now: 1000,
    });
    expect(s.pairing).toEqual({
      deviceCode: "dev-1",
      userCode: "ABCD-2345",
      expiresAt: 601_000,
      intervalMs: 5000,
    });

    s = screenReducer(s, { type: "PAIR_PENDING", expiresIn: 590, interval: 7, now: 6000 });
    expect(s.pairing?.intervalMs).toBe(7000);
    expect(s.pairing?.expiresAt).toBe(596_000);

    s = screenReducer(s, { type: "PAIR_FAILED" });
    expect(s.offline).toBe(true);
    expect(s.pairing?.userCode).toBe("ABCD-2345"); // code kept visible on transient network error

    s = screenReducer(s, { type: "PAIR_EXPIRED" });
    expect(s.pairing).toBeNull();

    s = screenReducer(s, {
      type: "PAIR_APPROVED",
      credential: "sscr_12.secret",
      name: "Salle femmes",
      mosque: { name: "Mosquée Al-Nour", slug: "al-nour" },
    });
    expect(s.phase).toBe("boot");
    expect(s.credential).toBe("sscr_12.secret");
    expect(s.pairing).toBeNull();
    expect(s.offline).toBe(false);
  });

  it("transitions boot -> idle -> live -> idle and tracks transport/audio", () => {
    let s = initialScreenState("sscr_12.secret");
    s = screenReducer(s, { type: "STATE_RECEIVED", data: baseServer, now: 10_000 });
    expect(s.phase).toBe("idle");
    expect(s.lastPollAt).toBe(10_000);

    // Same rev with live:true must still transition to live
    s = screenReducer(s, {
      type: "STATE_RECEIVED",
      data: { ...baseServer, live: true, audio: true, since: "2026-12-09T12:00:00Z" },
      now: 15_000,
    });
    expect(s.phase).toBe("live");

    s = screenReducer(s, { type: "TRANSPORT_CHANGED", transport: "webrtc" });
    s = screenReducer(s, { type: "AUDIO_BLOCKED", blocked: true });
    expect(s.transport).toBe("webrtc");
    expect(s.audioBlocked).toBe(true);

    // Disabling audio clears audioBlocked without leaving live
    s = screenReducer(s, {
      type: "STATE_RECEIVED",
      data: { ...baseServer, live: true, audio: false, rev: 2 },
      now: 20_000,
    });
    expect(s.phase).toBe("live");
    expect(s.transport).toBe("webrtc");
    expect(s.audioBlocked).toBe(false);

    // Returning to idle resets transport
    s = screenReducer(s, {
      type: "STATE_RECEIVED",
      data: { ...baseServer, live: false, rev: 2 },
      now: 25_000,
    });
    expect(s.phase).toBe("idle");
    expect(s.transport).toBe("offline");
  });

  it("ignores older rev arriving out of order while still clearing offline", () => {
    let s = initialScreenState("sscr_12.secret");
    s = screenReducer(s, { type: "STATE_RECEIVED", data: { ...baseServer, rev: 5, live: true }, now: 1000 });
    s = screenReducer(s, { type: "POLL_FAILED" });
    s = screenReducer(s, { type: "POLL_FAILED" });
    expect(s.offline).toBe(true);

    s = screenReducer(s, { type: "STATE_RECEIVED", data: { ...baseServer, rev: 3, live: false }, now: 2000 });
    expect(s.phase).toBe("live");
    expect(s.server?.rev).toBe(5);
    expect(s.offline).toBe(false);
  });

  it("keeps current phase and media on POLL_FAILED (offline badge only)", () => {
    let s = initialScreenState("sscr_12.secret");
    s = screenReducer(s, { type: "STATE_RECEIVED", data: { ...baseServer, live: true }, now: 1000 });
    s = screenReducer(s, { type: "TRANSPORT_CHANGED", transport: "hls" });
    s = screenReducer(s, { type: "POLL_FAILED" });
    expect(s.offline).toBe(false); // one slow poll is not an outage
    s = screenReducer(s, { type: "POLL_FAILED" });

    expect(s.phase).toBe("live");
    expect(s.transport).toBe("hls");
    expect(s.server?.mosque.slug).toBe("al-nour");
    expect(s.offline).toBe(true);
  });

  it("resets completely to pairing on UNAUTHORIZED and ignores stale polls afterwards", () => {
    let s = initialScreenState("sscr_12.secret");
    s = screenReducer(s, { type: "STATE_RECEIVED", data: { ...baseServer, live: true }, now: 1000 });
    s = screenReducer(s, { type: "UNAUTHORIZED" });

    expect(s.phase).toBe("pairing");
    expect(s.credential).toBeNull();
    expect(s.server).toBeNull();
    expect(s.offline).toBe(false);

    // Late in-flight poll response must not pull the screen out of pairing
    const afterStale = screenReducer(s, { type: "STATE_RECEIVED", data: baseServer, now: 2000 });
    expect(afterStale.phase).toBe("pairing");
    expect(afterStale.server).toBeNull();
  });
});
