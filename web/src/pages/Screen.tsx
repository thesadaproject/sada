import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { playStream } from "../streamPlayer";

/** 1×1 transparent GIF: no default poster on Android WebView (see the <video> below). */
const BLANK_POSTER = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
import { fetchScreenState, pollPairing, prayerTimesPageUrl, probePrayerPage, startPairing } from "../screen/api";
import {
  bootstrapCredentialFromHash,
  notifyHostCredential,
  notifyHostIdle,
  notifyHostState,
  parseHostOptions,
} from "../screen/host-bridge";
import CaptionsSubtitles from "../screen/CaptionsSubtitles";
import CaptionsPanel from "../screen/CaptionsPanel";
import QuranFollow from "../screen/QuranFollow";
import {
  CREDENTIAL_KEY,
  clearCredential,
  formatCountdown,
  initialScreenState,
  loadCredential,
  saveCredential,
  screenReducer,
  shouldNightlyReload,
  type ScreenPhase,
} from "../screen/state";
import { useCaptions } from "../screen/useCaptions";
import { useHeld } from "../screen/useHeld";
import { useRecitationPosition } from "../screen/useRecitationPosition";

type WakeLockSentinelLike = {
  released?: boolean;
  release: () => Promise<void>;
};

const CURSOR_HIDE_MS = 3000;
const PRAYER_RETRY_MS = 5 * 60_000;
const PAIR_RETRY_MS = 5000;
const NIGHTLY_CHECK_MS = 60_000;
const IDLE_UNMOUNT_MS = 600;

/** Keeps the TV display awake and re-acquires the lock if the tab becomes visible again. */
function useWakeLock() {
  useEffect(() => {
    const wl = (navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<WakeLockSentinelLike> } })
      .wakeLock;
    if (!wl) return;
    let active = true;
    let sentinel: WakeLockSentinelLike | null = null;

    const acquire = async () => {
      if (!active || document.visibilityState !== "visible") return;
      try {
        if (sentinel && !sentinel.released) return;
        sentinel = await wl.request("screen");
      } catch {
        // Wake Lock may be denied by power policy or unsupported on older TV browsers.
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") void acquire();
    };

    void acquire();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      active = false;
      document.removeEventListener("visibilitychange", onVisibility);
      void sentinel?.release().catch(() => {});
      sentinel = null;
    };
  }, []);
}

/** Hides the mouse pointer after `delayMs` of inactivity. */
function useHiddenCursor(delayMs: number): boolean {
  const [hidden, setHidden] = useState(false);

  useEffect(() => {
    let timer = 0;
    const wake = () => {
      setHidden(false);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setHidden(true), delayMs);
    };
    wake();
    const events = ["mousemove", "mousedown", "touchstart", "keydown"] as const;
    for (const ev of events) window.addEventListener(ev, wake, { passive: true });
    return () => {
      window.clearTimeout(timer);
      for (const ev of events) window.removeEventListener(ev, wake);
    };
  }, [delayMs]);

  return hidden;
}

/** Local digital clock fallback (black background + big clock + mosque name). */
function BlackClock({ mosqueName }: { mosqueName: string }) {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const hours = String(now.getHours()).padStart(2, "0");
  const minutes = String(now.getMinutes()).padStart(2, "0");

  return (
    <div className="flex size-full flex-col items-center justify-center bg-black px-8 text-center text-night-ink select-none">
      <div
        className="font-sans text-[clamp(4.5rem,18vw,15rem)] leading-none font-light tracking-tight tabular-nums text-white"
        dir="ltr"
      >
        {hours}:{minutes}
      </div>
      {mosqueName && (
        <p className="mt-6 max-w-[80vw] truncate font-serif text-[clamp(1.5rem,3.6vw,3.2rem)] font-normal text-night-muted">
          {mosqueName}
        </p>
      )}
    </div>
  );
}

/** Full-screen idle view: public prayer-times iframe when enabled & reachable, black + clock otherwise. */
function IdleView({
  slug,
  mosqueName,
  mode,
  rev,
  active,
}: {
  slug: string;
  mosqueName: string;
  mode: "prayer_times" | "black";
  rev: number;
  active: boolean;
}) {
  const [readySlug, setReadySlug] = useState<string | null>(null);

  useEffect(() => {
    if (!active || mode !== "prayer_times" || !slug) return;
    const ac = new AbortController();
    let retryTimer = 0;

    const check = async () => {
      const ok = await probePrayerPage(slug, ac.signal);
      if (ac.signal.aborted) return;
      setReadySlug(ok ? slug : null);
      if (!ok) {
        retryTimer = window.setTimeout(() => void check(), PRAYER_RETRY_MS);
      }
    };

    void check();
    return () => {
      ac.abort();
      window.clearTimeout(retryTimer);
    };
  }, [active, mode, slug, rev]);

  if (mode === "prayer_times" && slug && readySlug === slug) {
    return (
      <iframe
        src={prayerTimesPageUrl(slug)}
        title={mosqueName || "Sadā"}
        onError={() => setReadySlug(null)}
        className="block size-full border-0 bg-night"
      />
    );
  }

  return <BlackClock mosqueName={mosqueName} />;
}

/** Pairing screen: huge code `ABCD-2345`, countdown, auto-renew on expiry, FR + AR instructions. */
function PairingView({
  userCode,
  expiresAt,
  hasStudioHint,
  onExpired,
}: {
  userCode: string | null;
  expiresAt: number | null;
  hasStudioHint: boolean;
  onExpired: () => void;
}) {
  const { t } = useTranslation();
  const [nowMs, setNowMs] = useState(() => Date.now());
  const expiredFiredRef = useRef<number | null>(null);

  useEffect(() => {
    if (expiresAt === null) return;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [expiresAt]);

  const remainingSec = expiresAt === null ? null : Math.max(0, Math.ceil((expiresAt - nowMs) / 1000));

  useEffect(() => {
    if (expiresAt !== null && remainingSec === 0 && expiredFiredRef.current !== expiresAt) {
      expiredFiredRef.current = expiresAt;
      onExpired();
    }
  }, [expiresAt, remainingSec, onExpired]);

  const formattedCountdown = remainingSec === null ? null : formatCountdown(remainingSec);

  return (
    <div className="sada-nuit flex size-full flex-col items-center justify-center px-8 py-10 text-center select-none">
      <div className="flex max-w-[90vw] flex-col items-center gap-6">
        <div className="flex flex-col items-center gap-1">
          <p className="m-0 text-[clamp(0.95rem,1.6vw,1.35rem)] font-semibold uppercase tracking-[0.18em] text-leaf">
            {t("app.name")} · {t("screen.kicker")}
          </p>
          <p lang="ar" dir="rtl" className="sada-arabe m-0 text-[clamp(1.15rem,2vw,1.6rem)] text-night-muted">
            {t("screen.kickerAr")}
          </p>
        </div>

        <div className="my-2 rounded-2xl border border-white/15 bg-deeper/90 px-[clamp(2rem,6vw,5rem)] py-[clamp(1.5rem,4vh,3rem)] shadow-2xl">
          {userCode ? (
            <div
              dir="ltr"
              data-testid="pairing-code"
              className="font-mono text-[clamp(3.2rem,11vw,9.5rem)] leading-none font-bold tracking-[0.14em] tabular-nums text-white"
            >
              {userCode}
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2 py-4">
              <p className="m-0 text-[clamp(1.2rem,2.5vw,2rem)] text-night-muted">{t("screen.pairingWaiting")}</p>
              <p lang="ar" dir="rtl" className="sada-arabe m-0 text-[clamp(1.3rem,2.6vw,2.1rem)] text-night-muted">
                {t("screen.pairingWaitingAr")}
              </p>
            </div>
          )}
        </div>

        {formattedCountdown !== null && (
          <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-[clamp(1rem,1.8vw,1.45rem)] tabular-nums text-leaf">
            <span data-testid="pairing-countdown">{t("screen.expiresIn", { time: formattedCountdown })}</span>
            <span aria-hidden="true" className="text-white/25">·</span>
            <span lang="ar" dir="rtl" className="sada-arabe">
              {t("screen.expiresInAr", { time: formattedCountdown })}
            </span>
          </div>
        )}

        <div className="mt-2 flex flex-col items-center gap-2">
          <p className="m-0 text-[clamp(1.15rem,2.4vw,2rem)] font-medium text-night-ink">
            {t("screen.pairingInstruction")}
          </p>
          <p lang="ar" dir="rtl" className="sada-arabe m-0 text-[clamp(1.35rem,2.8vw,2.35rem)] text-night-muted">
            {t("screen.pairingInstructionAr")}
          </p>
        </div>

        {hasStudioHint && (
          <div className="mt-1 flex flex-col items-center gap-1 rounded-xl border border-leaf/30 bg-white/5 px-6 py-3">
            <p className="m-0 text-[clamp(1rem,1.9vw,1.5rem)] text-leaf">{t("screen.pairingStudioHint")}</p>
            <p lang="ar" dir="rtl" className="sada-arabe m-0 text-[clamp(1.15rem,2.1vw,1.7rem)] text-night-muted">
              {t("screen.pairingStudioHintAr")}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

/** Discreet `?debug=1` diagnostic panel in the top-left corner. */
function DebugOverlay({
  phase,
  idleMode,
  offline,
  transport,
  rev,
  lastPollAt,
  audioDesired,
  audioBlocked,
  recitation,
  hostLabel,
}: {
  phase: ScreenPhase;
  idleMode: string | null;
  offline: boolean;
  transport: string;
  rev: number | null;
  lastPollAt: number | null;
  audioDesired: boolean;
  audioBlocked: boolean;
  recitation: string;
  hostLabel: string;
}) {
  const { t } = useTranslation();
  const [tick, setTick] = useState(() => Date.now());

  useEffect(() => {
    const id = window.setInterval(() => setTick(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const pollText = useMemo(() => {
    if (lastPollAt === null) return t("screen.debug.never");
    const d = new Date(lastPollAt);
    const hms = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
    const ago = Math.max(0, Math.round((tick - lastPollAt) / 1000));
    return `${hms} (${ago}s)`;
  }, [lastPollAt, tick, t]);

  const audioText = !audioDesired ? "off" : audioBlocked ? "blocked (muted)" : "on";

  return (
    <aside
      data-testid="debug-overlay"
      dir="ltr"
      className="pointer-events-none fixed top-3 left-3 z-50 rounded-lg border border-white/15 bg-black/80 px-3 py-2 font-mono text-[0.75rem] leading-relaxed text-white/90 tabular-nums backdrop-blur-xs"
    >
      <div>
        <span className="text-white/50">{t("screen.debug.state")}:</span>{" "}
        {phase}
        {phase === "idle" && idleMode ? ` (${idleMode})` : ""}
        {offline ? " [offline]" : ""}
      </div>
      <div>
        <span className="text-white/50">{t("screen.debug.transport")}:</span> {transport}
      </div>
      <div>
        <span className="text-white/50">{t("screen.debug.rev")}:</span> {rev ?? "—"}
      </div>
      <div>
        <span className="text-white/50">{t("screen.debug.lastPoll")}:</span> {pollText}
      </div>
      <div>
        <span className="text-white/50">{t("screen.debug.audio")}:</span> {audioText} · {hostLabel}
      </div>
      <div>
        <span className="text-white/50">{t("screen.debug.recitation")}:</span> {recitation}
      </div>
    </aside>
  );
}

/** Standalone TV receiver page served at `/ecran`: no TopBar, no login, no session calls. */
export default function Screen() {
  const { t } = useTranslation();
  const { search } = useLocation();
  const hostOpts = useMemo(() => parseHostOptions(search), [search]);

  const [state, dispatch] = useReducer(screenReducer, undefined, () => {
    const bootstrapped = bootstrapCredentialFromHash(CREDENTIAL_KEY);
    return initialScreenState(bootstrapped ?? loadCredential());
  });

  const videoRef = useRef<HTMLVideoElement>(null);
  const [startedAt] = useState<number>(() => Date.now());
  const phaseRef = useRef<ScreenPhase>(state.phase);

  const desiredAudio = Boolean(state.server?.audio);
  const audioDesiredRef = useRef<boolean>(desiredAudio);

  useEffect(() => {
    phaseRef.current = state.phase;
  }, [state.phase]);

  useEffect(() => {
    audioDesiredRef.current = desiredAudio;
  }, [desiredAudio]);

  useWakeLock();
  const cursorHidden = useHiddenCursor(CURSOR_HIDE_MS);

  const handleUnauthorized = useCallback(() => {
    clearCredential();
    notifyHostCredential("");
    dispatch({ type: "UNAUTHORIZED" });
  }, []);

  const handlePairExpired = useCallback(() => {
    dispatch({ type: "PAIR_EXPIRED" });
  }, []);

  const applyAudioAndPlay = useCallback((video: HTMLVideoElement, wantAudio: boolean) => {
    if (!wantAudio) {
      video.muted = true;
      dispatch({ type: "AUDIO_BLOCKED", blocked: false });
      if ((video.srcObject || video.currentSrc) && video.paused) video.play().catch(() => {});
      return;
    }
    if (!video.srcObject && !video.currentSrc) {
      return;
    }
    video.muted = false;
    const playPromise = video.play();
    if (playPromise && typeof playPromise.then === "function") {
      playPromise
        .then(() => {
          dispatch({ type: "AUDIO_BLOCKED", blocked: false });
        })
        .catch((err: unknown) => {
          const name = err instanceof Error ? err.name : "";
          if (name === "AbortError") return;
          video.muted = true;
          video.play().catch(() => {});
          dispatch({ type: "AUDIO_BLOCKED", blocked: true });
        });
    } else {
      dispatch({ type: "AUDIO_BLOCKED", blocked: false });
    }
  }, []);

  // 1. Pairing: obtain a code whenever we are in pairing phase without an active challenge.
  const needsChallenge = state.phase === "pairing" && state.pairing === null;
  useEffect(() => {
    if (!needsChallenge) return;
    const ac = new AbortController();
    let retryTimer = 0;

    const requestCode = async () => {
      try {
        const res = await startPairing(hostOpts.mosqueHint, ac.signal);
        if (ac.signal.aborted) return;
        dispatch({
          type: "PAIR_STARTED",
          deviceCode: res.device_code,
          userCode: res.user_code,
          expiresIn: res.expires_in,
          interval: res.interval,
          now: Date.now(),
        });
      } catch {
        if (ac.signal.aborted) return;
        dispatch({ type: "PAIR_FAILED" });
        retryTimer = window.setTimeout(() => void requestCode(), PAIR_RETRY_MS);
      }
    };

    void requestCode();
    return () => {
      ac.abort();
      window.clearTimeout(retryTimer);
    };
  }, [needsChallenge, hostOpts.mosqueHint]);

  // 2. Pairing: poll approval status while a challenge is active.
  const pairingDeviceCode = state.phase === "pairing" ? state.pairing?.deviceCode ?? null : null;
  const pairingIntervalMs = state.pairing?.intervalMs ?? PAIR_RETRY_MS;
  const pairingIntervalRef = useRef<number>(pairingIntervalMs);
  useEffect(() => {
    pairingIntervalRef.current = pairingIntervalMs;
  }, [pairingIntervalMs]);

  useEffect(() => {
    if (!pairingDeviceCode) return;
    const ac = new AbortController();
    let timer = 0;

    const schedule = (delayMs: number) => {
      if (ac.signal.aborted) return;
      timer = window.setTimeout(() => void tick(), delayMs);
    };

    const tick = async () => {
      const res = await pollPairing(pairingDeviceCode, ac.signal);
      if (ac.signal.aborted) return;
      switch (res.kind) {
        case "approved":
          saveCredential(res.credential);
          notifyHostCredential(res.credential);
          dispatch({
            type: "PAIR_APPROVED",
            credential: res.credential,
            name: res.name,
            mosque: res.mosque,
          });
          return;
        case "pending":
          dispatch({
            type: "PAIR_PENDING",
            expiresIn: res.expiresIn,
            interval: res.interval,
            now: Date.now(),
          });
          schedule(Math.max(1000, res.interval * 1000));
          return;
        case "expired":
          dispatch({ type: "PAIR_EXPIRED" });
          return;
        case "rate_limited":
          schedule(res.retryAfterMs);
          return;
        case "error":
          dispatch({ type: "PAIR_FAILED" });
          schedule(Math.max(PAIR_RETRY_MS, pairingIntervalRef.current));
          return;
      }
    };

    schedule(pairingIntervalRef.current);
    return () => {
      ac.abort();
      window.clearTimeout(timer);
    };
  }, [pairingDeviceCode]);

  // 3. Paired state polling: sequential fetch every `poll_s`, instant retry on network `online`.
  useEffect(() => {
    const cred = state.credential;
    if (!cred) return;
    const ac = new AbortController();
    let timer = 0;
    let inFlight = false;
    let pollMs = 5000;

    const schedule = () => {
      if (ac.signal.aborted) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void poll(), pollMs);
    };

    const poll = async () => {
      if (ac.signal.aborted || inFlight) return;
      inFlight = true;
      const res = await fetchScreenState(cred, ac.signal);
      inFlight = false;
      if (ac.signal.aborted) return;
      if (res.kind === "unauthorized") {
        handleUnauthorized();
        return;
      }
      if (res.kind === "ok") {
        pollMs = Math.max(1, res.data.poll_s || 5) * 1000;
        notifyHostState(res.data);
        dispatch({ type: "STATE_RECEIVED", data: res.data, now: Date.now() });
      } else {
        dispatch({ type: "POLL_FAILED" });
      }
      schedule();
    };

    const onOnline = () => {
      if (!inFlight) {
        window.clearTimeout(timer);
        void poll();
      }
    };

    window.addEventListener("online", onOnline);
    void poll();
    return () => {
      ac.abort();
      window.clearTimeout(timer);
      window.removeEventListener("online", onOnline);
    };
  }, [state.credential, handleUnauthorized]);

  // 4. Android overlay mode: hand control back to the app underneath whenever idle is confirmed.
  useEffect(() => {
    if (hostOpts.isOverlay && state.phase === "idle") {
      notifyHostIdle();
    }
  }, [hostOpts.isOverlay, state.phase, state.lastPollAt]);

  // 5. Live stream player: only mounted/rebuilt when live status or credential changes.
  const isLive = state.phase === "live";
  // Lite mode reads instead of watching: with captions on, the player and its <video> are never created.
  const captioned = isLive && Boolean(state.server?.captions_screens);
  // Nothing is captioned outside a khutba: a class or a prayer keeps its picture, even in lite mode.
  const textOnly = hostOpts.lite && captioned && state.server?.captions_live !== false;
  const playing = isLive && !textOnly;
  useEffect(() => {
    if (!playing || !state.credential || !videoRef.current) return;
    const cred = state.credential;
    const video = videoRef.current;
    const bearer = () => ({ Authorization: `Bearer ${cred}` });
    return playStream(video, {
      whepUrl: "/api/v1/screen/whep",
      directUrl: "/api/v1/screen/direct",
      hlsUrl: "/api/v1/screen/hls/index.m3u8",
      headers: bearer,
      hlsHeaders: bearer,
      credentials: "omit",
      nativeHls: false,
      onState: (transport) => dispatch({ type: "TRANSPORT_CHANGED", transport }),
      onUnauthorized: handleUnauthorized,
      onPlay: (v) => applyAudioAndPlay(v, audioDesiredRef.current),
      // The relay's WebRTC carries no AAC (the programme's audio): a screen that must be heard plays HLS there. The
      // direct picture carries Opus: it is heard, and comes first.
      preferHls: desiredAudio,
    });
  }, [playing, state.credential, handleUnauthorized, applyAudioAndPlay, desiredAudio]);

  // 6. Audio setting changes during a live apply in-place without rebuilding the player.
  useEffect(() => {
    if (!playing || !videoRef.current) return;
    applyAudioAndPlay(videoRef.current, desiredAudio);
  }, [playing, desiredAudio, applyAudioAndPlay]);

  // 7. Autoplay with sound refused: unlock audio on the very first user gesture.
  useEffect(() => {
    if (!playing || !state.audioBlocked) return;
    const unlock = () => {
      if (videoRef.current && audioDesiredRef.current) {
        applyAudioAndPlay(videoRef.current, true);
      }
    };
    const events = ["pointerdown", "touchstart", "click", "keydown"] as const;
    for (const ev of events) window.addEventListener(ev, unlock, { capture: true, once: true });
    return () => {
      for (const ev of events) window.removeEventListener(ev, unlock, { capture: true });
    };
  }, [playing, state.audioBlocked, applyAudioAndPlay]);

  // 8. Smooth idle fade-out: keep the idle view mounted briefly during the transition to live, then free it.
  const [settledPhase, setSettledPhase] = useState<ScreenPhase>(state.phase);
  useEffect(() => {
    const delay = state.phase === "live" ? IDLE_UNMOUNT_MS : 0;
    const id = window.setTimeout(() => setSettledPhase(state.phase), delay);
    return () => window.clearTimeout(id);
  }, [state.phase]);
  const mountIdle =
    !hostOpts.isOverlay &&
    Boolean(state.server) &&
    (state.phase === "idle" || (state.phase === "live" && settledPhase === "idle"));

  // 9. Nightly preventive reload around 04:00 local time while idle (24/7 browser hygiene).
  useEffect(() => {
    const id = window.setInterval(() => {
      if (shouldNightlyReload(new Date(), startedAt, phaseRef.current, hostOpts.isOverlay)) {
        window.location.reload();
      }
    }, NIGHTLY_CHECK_MS);
    return () => window.clearInterval(id);
  }, [startedAt, hostOpts.isOverlay]);

  // 10. Qur'an follow-along: text beside the picture from the first recited word, until RECITATION_HOLD_MS of
  // silence. Only classes change on the video's box: remounting it would reconnect the player.
  const followRecitation = isLive && Boolean(state.server?.recitation_screens);
  const { position } = useRecitationPosition(state.credential, isLive, followRecitation);
  const reciting = useHeld(position !== null, followRecitation);
  // French captions of the khutba are subtitles over the full picture: people watch the imam. Only the text-only
  // page gives them the whole screen. A recitation being followed always wins.
  const { captions, off: captionsOff } = useCaptions(state.credential, isLive, captioned);
  const split = reciting;
  const recitationLabel = position
    ? `${position.surah}:${position.ayah}:${position.word}`
    : followRecitation
      ? "—"
      : "off";

  const videoVisible = isLive && ["direct", "webrtc", "hls"].includes(state.transport);
  const hostLabel = hostOpts.isOverlay ? "android+overlay" : hostOpts.isAndroid ? "android" : "web";

  return (
    <div
      className={`fixed inset-0 overflow-hidden bg-black text-night-ink ${cursorHidden ? "cursor-none" : ""}`}
    >
      {state.phase === "pairing" && (
        <PairingView
          key={state.pairing?.deviceCode ?? "pending"}
          userCode={state.pairing?.userCode ?? null}
          expiresAt={state.pairing?.expiresAt ?? null}
          hasStudioHint={Boolean(hostOpts.mosqueHint)}
          onExpired={handlePairExpired}
        />
      )}

      {mountIdle && state.server && !hostOpts.isOverlay && (
        <div
          className={`absolute inset-0 transition-opacity duration-500 ${
            state.phase === "idle" ? "opacity-100" : "pointer-events-none opacity-0"
          }`}
        >
          <IdleView
            slug={state.server.mosque.slug}
            mosqueName={state.server.mosque.name}
            mode={state.server.idle}
            rev={state.server.rev}
            active={state.phase === "idle"}
          />
        </div>
      )}

      {playing && (
        <div
          data-testid="video-box"
          className={`absolute inset-y-0 left-0 bg-black transition-[width,opacity] duration-700 ${
            split ? "w-[32%]" : "w-full"
          } ${videoVisible ? "opacity-100" : "opacity-0"}`}
        >
          <video
            ref={videoRef}
            autoPlay
            muted
            playsInline
            // Android WebView draws a grey "play" icon on a <video> without a poster until the first frame.
            poster={BLANK_POSTER}
            className="size-full bg-black object-contain"
          />
        </div>
      )}

      {followRecitation && (
        <div
          data-testid="quran-panel"
          className={`pointer-events-none absolute inset-y-0 right-0 w-[68%] transition-opacity duration-700 ${
            reciting ? "opacity-100" : "opacity-0"
          }`}
        >
          <QuranFollow position={position} />
        </div>
      )}

      {/* Unmounted off the khutba: the sentences still waiting to be read go too. */}
      {captioned && !reciting && (textOnly || !captionsOff) && (
        <div data-testid="captions-panel" className="pointer-events-none absolute inset-0">
          {textOnly ? <CaptionsPanel captions={captions} /> : <CaptionsSubtitles captions={captions} />}
        </div>
      )}

      {playing && state.audioBlocked && (
        <div
          role="status"
          data-testid="audio-hint"
          className="fixed bottom-8 left-1/2 z-30 flex -translate-x-1/2 flex-col items-center gap-0.5 rounded-full border border-white/20 bg-black/80 px-6 py-3 text-center shadow-lg backdrop-blur-xs"
        >
          <span className="text-[clamp(0.95rem,1.8vw,1.35rem)] font-medium text-white">
            {t("screen.touchForSound")}
          </span>
          <span lang="ar" dir="rtl" className="sada-arabe text-[clamp(1.05rem,2vw,1.5rem)] text-leaf">
            {t("screen.touchForSoundAr")}
          </span>
        </div>
      )}

      {state.offline && (
        <div
          role="status"
          data-testid="offline-badge"
          className="pointer-events-none fixed right-4 bottom-4 z-40 inline-flex items-center gap-2.5 rounded-full border border-white/15 bg-black/75 px-3.5 py-1.5 text-[0.85rem] text-night-ink backdrop-blur-xs"
        >
          <span aria-hidden="true" className="inline-block size-2 animate-pulse rounded-full bg-leaf" />
          <span>{t("screen.reconnecting")}</span>
          <span aria-hidden="true" className="text-white/30">·</span>
          <span lang="ar" dir="rtl" className="sada-arabe text-[0.95rem] text-night-muted">
            {t("screen.reconnectingAr")}
          </span>
        </div>
      )}

      {hostOpts.debug && (
        <DebugOverlay
          phase={state.phase}
          idleMode={state.server?.idle ?? null}
          offline={state.offline}
          transport={state.transport}
          rev={state.server?.rev ?? null}
          lastPollAt={state.lastPollAt}
          audioDesired={desiredAudio}
          audioBlocked={state.audioBlocked}
          recitation={recitationLabel}
          hostLabel={hostLabel}
        />
      )}
    </div>
  );
}
