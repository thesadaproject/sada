import type Hls from "hls.js";

/** Transport state reported by the stream player. */
export type MonitorState = "connecting" | "webrtc" | "hls" | "offline";

export type StreamOptions = {
  whepUrl: string;
  hlsUrl: string;
  /** Headers attached to WHEP requests (POST offer, DELETE session). */
  headers?: () => Record<string, string>;
  /** Headers attached to HLS requests via hls.js xhrSetup. */
  hlsHeaders?: () => Record<string, string>;
  credentials?: RequestCredentials;
  /** Native <video src> fallback for browsers without MSE (cookie auth only; cannot send Bearer headers). */
  nativeHls?: boolean;
  onState: (s: MonitorState) => void;
  /** Called once when the server rejects authentication with HTTP 401; playback stops immediately. */
  onUnauthorized?: () => void;
  /** Custom playback starter (e.g. to handle unmuted autoplay fallback). Defaults to muted/silent play(). */
  onPlay?: (video: HTMLVideoElement) => void;
  /** Skip WebRTC and play HLS directly. The relay drops AAC on WebRTC, so a player that must be heard
   *  (a screen with audio on) reads HLS, which keeps the programme's AAC track. */
  preferHls?: boolean;
};

const RETRY_MS = 5000;
const ICE_WAIT_MS = 1500;
const DECODE_CHECK_MS = 4000;
/** Checks in a row where pictures arrive and none is decoded before WebRTC is given up for HLS. */
const DECODE_STUCK_CHECKS = 2;

/** Plays a live stream over WebRTC (WHEP) first, falling back to HLS, retrying every 5 s on failure.
 *  Returns a stop function that closes the peer connection, DELETEs the WHEP session, and destroys hls.js. */
export function playStream(video: HTMLVideoElement, opts: StreamOptions): () => void {
  let stopped = false;
  let pc: RTCPeerConnection | null = null;
  let hls: Hls | null = null;
  let session: string | null = null;
  let timer = 0;
  let iceTimer = 0;
  let decodeTimer = 0;
  let cannotDecode = false; // WebRTC showed nothing here: a retry goes back to HLS

  const triggerPlay = () => {
    if (opts.onPlay) opts.onPlay(video);
    else video.play().catch(() => {});
  };

  const closeSession = () => {
    if (!session) return;
    const url = session;
    session = null;
    fetch(url, {
      method: "DELETE",
      headers: opts.headers?.(),
      credentials: opts.credentials,
      keepalive: true,
    }).catch(() => {});
  };

  const cleanup = () => {
    window.clearTimeout(timer);
    window.clearTimeout(iceTimer);
    window.clearInterval(decodeTimer);
    if (pc) {
      pc.ontrack = null;
      pc.onconnectionstatechange = null;
      pc.onicegatheringstatechange = null;
      pc.close();
      pc = null;
    }
    closeSession();
    if (hls) {
      hls.destroy();
      hls = null;
    }
    video.onloadeddata = null;
    video.onerror = null;
    video.srcObject = null;
    video.removeAttribute("src");
  };

  const unauthorized = () => {
    stopped = true;
    cleanup();
    opts.onUnauthorized?.();
  };

  const later = () => {
    cleanup();
    if (stopped) return;
    opts.onState("offline");
    timer = window.setTimeout(start, RETRY_MS);
  };

  const startHls = async () => {
    cleanup();
    if (stopped) return;
    // hls.js is only fetched when WebRTC is not available (kept out of the main bundle)
    const { default: HlsJs } = await import("hls.js/light");
    if (stopped) return;
    if (HlsJs.isSupported()) {
      const hlsConfig: ConstructorParameters<typeof HlsJs>[0] = {
        liveSyncDurationCount: 2,
        lowLatencyMode: true,
        manifestLoadingMaxRetry: 1,
      };
      if (opts.hlsHeaders) {
        const getHeaders = opts.hlsHeaders;
        hlsConfig.xhrSetup = (xhr) => {
          for (const [key, value] of Object.entries(getHeaders())) {
            if (value) xhr.setRequestHeader(key, value);
          }
        };
      }
      const player = new HlsJs(hlsConfig);
      hls = player;
      player.on(HlsJs.Events.MANIFEST_PARSED, () => {
        opts.onState("hls");
        triggerPlay();
      });
      player.on(HlsJs.Events.ERROR, (_evt, data) => {
        if (data.response?.code === 401 && opts.onUnauthorized) {
          unauthorized();
          return;
        }
        if (data.fatal) later();
      });
      player.loadSource(opts.hlsUrl);
      player.attachMedia(video);
    } else if (opts.nativeHls && video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = opts.hlsUrl;
      video.onloadeddata = () => opts.onState("hls");
      video.onerror = () => later();
      triggerPlay();
    } else {
      later();
    }
  };

  /** A TV box can lose its hardware decoder (or never get one): the connection stays "connected" on a black
   *  picture, with no event. Pictures received but none decoded says so; HLS uses another decoder path. */
  const watchDecoder = (conn: RTCPeerConnection) => {
    window.clearInterval(decodeTimer);
    let received = 0;
    let decoded = 0;
    let stuck = 0;
    decodeTimer = window.setInterval(async () => {
      const stats = await conn.getStats().catch(() => null);
      if (!stats || stopped || pc !== conn) return;
      stats.forEach((s) => {
        if (s.type !== "inbound-rtp" || s.kind !== "video") return;
        const arriving = (s.framesReceived ?? 0) > received;
        const showing = (s.framesDecoded ?? 0) > decoded;
        received = s.framesReceived ?? 0;
        decoded = s.framesDecoded ?? 0;
        // A hidden page may stop decoding on purpose.
        stuck = arriving && !showing && !document.hidden ? stuck + 1 : 0;
      });
      if (stuck >= DECODE_STUCK_CHECKS) {
        cannotDecode = true;
        void startHls();
      }
    }, DECODE_CHECK_MS);
  };

  async function start() {
    if (stopped) return;
    opts.onState("connecting");
    if (opts.preferHls || cannotDecode || typeof RTCPeerConnection === "undefined") return void startHls();
    const conn = new RTCPeerConnection();
    pc = conn;
    conn.addTransceiver("video", { direction: "recvonly" });
    conn.addTransceiver("audio", { direction: "recvonly" });
    const stream = new MediaStream();
    conn.ontrack = (e) => {
      stream.addTrack(e.track);
      if (video.srcObject !== stream) video.srcObject = stream;
      triggerPlay();
    };
    conn.onconnectionstatechange = () => {
      if (pc !== conn) return;
      if (conn.connectionState === "connected") {
        opts.onState("webrtc");
        watchDecoder(conn);
      }
      // media blocked (UDP filtered, no public address announced): try HLS
      if (conn.connectionState === "failed") void startHls();
      if (conn.connectionState === "disconnected") later();
    };
    try {
      await conn.setLocalDescription(await conn.createOffer());
      if (stopped || pc !== conn) return;
      await new Promise<void>((done) => {
        if (conn.iceGatheringState === "complete") return done();
        iceTimer = window.setTimeout(done, ICE_WAIT_MS);
        conn.onicegatheringstatechange = () => {
          if (conn.iceGatheringState === "complete") {
            window.clearTimeout(iceTimer);
            done();
          }
        };
      });
      if (stopped || pc !== conn) return;
      const r = await fetch(opts.whepUrl, {
        method: "POST",
        credentials: opts.credentials,
        headers: { "Content-Type": "application/sdp", ...(opts.headers?.() ?? {}) },
        body: conn.localDescription?.sdp ?? "",
      });
      if (stopped || pc !== conn) return;
      if (r.status === 401 && opts.onUnauthorized) return unauthorized();
      if (r.status === 404) return later();
      if (r.status !== 201) return void startHls();
      session = r.headers.get("Location");
      await conn.setRemoteDescription({ type: "answer", sdp: await r.text() });
    } catch {
      if (!stopped && pc === conn) void startHls();
    }
  }

  const onPageHide = () => closeSession();
  window.addEventListener("pagehide", onPageHide);

  start();
  return () => {
    stopped = true;
    window.removeEventListener("pagehide", onPageHide);
    cleanup();
  };
}
