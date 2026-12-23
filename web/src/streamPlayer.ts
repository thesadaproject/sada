import type Hls from "hls.js";

/** Transport state reported by the stream player. */
export type MonitorState = "connecting" | "direct" | "webrtc" | "hls" | "offline";

export type StreamOptions = {
  whepUrl: string;
  hlsUrl: string;
  /** Signalling of the direct picture (Sada Studio -> this screen, on the mosque's network), tried before the relay. */
  directUrl?: string;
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
  /** Skip the relay's WebRTC and play HLS directly. The relay drops AAC on WebRTC, so a player that must be heard
   *  (a screen with audio on) reads HLS, which keeps the programme's AAC track. */
  preferHls?: boolean;
};

const RETRY_MS = 5000;
const ICE_WAIT_MS = 1500;
const DIRECT_RETRY_MS = 30_000;
/** No new frame for this long: the direct picture is lost. Also what the first frame may take after the answer. */
const DIRECT_STALL_MS = 4000;
/** Frames arrive but none is decoded yet: a slow box may take this long to start its decoder. */
const DIRECT_DECODE_MS = 10_000;
const DIRECT_CHECK_MS = 500;
/** Gathering and signalling together (the server itself waits 6 s for the Studio): then the relay starts. */
const DIRECT_ANSWER_MS = 9000;

/** The complete SDP offer: candidates are gathered first (no trickle ICE), 1.5 s at most. */
async function fullOffer(conn: RTCPeerConnection): Promise<string> {
  await conn.setLocalDescription(await conn.createOffer());
  await new Promise<void>((done) => {
    if (conn.iceGatheringState === "complete") return done();
    const timer = window.setTimeout(done, ICE_WAIT_MS);
    conn.onicegatheringstatechange = () => {
      if (conn.iceGatheringState === "complete") {
        window.clearTimeout(timer);
        done();
      }
    };
  });
  return conn.localDescription?.sdp ?? "";
}

/** Video frames of a connection so far; null when the browser does not say. */
async function videoFrames(conn: RTCPeerConnection): Promise<{ received: number; decoded: number } | null> {
  let frames: { received: number; decoded: number } | null = null;
  (await conn.getStats()).forEach((s: RTCInboundRtpStreamStats) => {
    if (s.type !== "inbound-rtp" || s.kind !== "video") return;
    if (s.framesReceived === undefined && s.framesDecoded === undefined) return;
    const decoded = s.framesDecoded ?? 0;
    frames = { received: Math.max(s.framesReceived ?? 0, decoded), decoded };
  });
  return frames;
}
const DECODE_CHECK_MS = 4000;
/** Checks in a row where pictures arrive and none is decoded before WebRTC is given up for HLS. */
const DECODE_STUCK_CHECKS = 2;

/** Plays a live stream over WebRTC (WHEP) first, falling back to HLS, retrying every 5 s on failure.
 *  With `directUrl`, the picture of the mosque's Studio is tried before, then again every 30 s while the relay plays:
 *  the relay is only left once direct frames are decoded, and is back as soon as they stop.
 *  Returns a stop function that closes the peer connection, DELETEs the WHEP session, and destroys hls.js. */
export function playStream(video: HTMLVideoElement, opts: StreamOptions): () => void {
  let stopped = false;
  let pc: RTCPeerConnection | null = null;
  let hls: Hls | null = null;
  let session: string | null = null;
  let timer = 0;
  let relayRun = 0; // a relay attempt that finds another number was replaced meanwhile
  let direct: RTCPeerConnection | null = null;
  let directSession: string | null = null;
  let directShown = false;
  let directTimer = 0;
  let decodeTimer = 0;
  let cannotDecode = false; // WebRTC showed nothing here: a retry goes back to HLS

  const triggerPlay = () => {
    if (opts.onPlay) opts.onPlay(video);
    else video.play().catch(() => {});
  };

  const remove = (url: string) => {
    fetch(url, {
      method: "DELETE",
      headers: opts.headers?.(),
      credentials: opts.credentials,
      keepalive: true,
    }).catch(() => {});
  };

  const closeSession = () => {
    if (session) remove(session);
    session = null;
  };

  const closeDirectSession = () => {
    if (directSession) remove(directSession);
    directSession = null;
  };

  const cleanupDirect = () => {
    window.clearTimeout(directTimer);
    if (direct) {
      direct.ontrack = null;
      direct.onconnectionstatechange = null;
      direct.onicegatheringstatechange = null;
      direct.close();
      direct = null;
    }
    closeDirectSession();
    if (directShown) {
      directShown = false;
      video.srcObject = null;
    }
  };

  const cleanup = () => {
    relayRun += 1;
    window.clearTimeout(timer);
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
    cleanupDirect();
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
    const run = relayRun;
    // hls.js is only fetched when WebRTC is not available (kept out of the main bundle)
    const { default: HlsJs } = await import("hls.js/light");
    if (stopped || run !== relayRun) return;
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
      const sdp = await fullOffer(conn);
      if (stopped || pc !== conn) return;
      const r = await fetch(opts.whepUrl, {
        method: "POST",
        credentials: opts.credentials,
        headers: { "Content-Type": "application/sdp", ...(opts.headers?.() ?? {}) },
        body: sdp,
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

  /** Direct picture. While the relay plays (`first` false) nothing is touched until direct frames are decoded, by a
   *  <video> nobody sees: browsers only decode for a <video> that plays, and starting takes seconds on a TV box. */
  async function startDirect(first: boolean) {
    if (stopped || !opts.directUrl) return;
    const conn = new RTCPeerConnection();
    direct = conn;
    const hidden = first ? null : document.createElement("video");
    const lost = () => {
      if (hidden) hidden.srcObject = null;
      if (direct !== conn) return;
      const relayStopped = first || directShown;
      cleanupDirect();
      if (stopped) return;
      directTimer = window.setTimeout(() => void startDirect(false), DIRECT_RETRY_MS);
      if (relayStopped) void start();
    };
    const stream = new MediaStream();
    const show = () => {
      cleanup(); // the relay, if it was playing
      directShown = true;
      video.srcObject = stream;
      if (hidden) hidden.srcObject = null;
      opts.onState("direct");
      triggerPlay();
    };
    let received = 0;
    let decoded = 0;
    let progressAt = 0;
    let answeredAt = 0;
    const check = async () => {
      let n: { received: number; decoded: number } | null = null;
      try {
        n = await videoFrames(conn);
      } catch {
        // no statistics: the connection state alone decides
      }
      if (stopped || direct !== conn) {
        if (hidden) hidden.srcObject = null;
        return;
      }
      const connected = conn.connectionState === "connected";
      const now = Date.now();
      // Once a frame was decoded, only decoded frames count; before, arriving ones do, for a while.
      const starting = decoded === 0 && now - answeredAt < DIRECT_DECODE_MS;
      if (n === null ? connected : n.decoded > decoded || (starting && n.received > received)) progressAt = now;
      if (n) ({ received, decoded } = n);
      if (now - progressAt >= DIRECT_STALL_MS) return lost();
      if (!directShown && connected && (n === null || (first ? received : decoded) > 0)) show();
      directTimer = window.setTimeout(() => void check(), DIRECT_CHECK_MS);
    };
    directTimer = window.setTimeout(lost, DIRECT_ANSWER_MS);
    try {
      conn.addTransceiver("video", { direction: "recvonly" });
      conn.addTransceiver("audio", { direction: "recvonly" });
      conn.ontrack = (e) => {
        stream.addTrack(e.track);
        if (!hidden || directShown) return;
        hidden.muted = true;
        hidden.playsInline = true;
        if (hidden.srcObject !== stream) hidden.srcObject = stream;
        hidden.play().catch(() => {});
      };
      conn.onconnectionstatechange = () => {
        if (["failed", "disconnected", "closed"].includes(conn.connectionState)) lost();
      };
      const sdp = await fullOffer(conn);
      if (stopped || direct !== conn) return;
      const r = await fetch(opts.directUrl, {
        method: "POST",
        credentials: opts.credentials,
        headers: { "Content-Type": "application/json", ...(opts.headers?.() ?? {}) },
        body: JSON.stringify({ sdp }),
      });
      if (r.status === 401 && opts.onUnauthorized) {
        if (!stopped && direct === conn) unauthorized();
        return;
      }
      if (r.status !== 200) return lost();
      const answer = (await r.json()) as { session: string; sdp: string };
      const url = `${opts.directUrl}/${encodeURIComponent(answer.session)}`;
      if (stopped || direct !== conn) return remove(url); // left meanwhile: the Studio frees the place
      directSession = url;
      await conn.setRemoteDescription({ type: "answer", sdp: answer.sdp });
      if (stopped || direct !== conn) return;
      window.clearTimeout(directTimer);
      progressAt = answeredAt = Date.now();
      directTimer = window.setTimeout(() => void check(), DIRECT_CHECK_MS);
    } catch {
      lost();
    }
  }

  const onPageHide = () => {
    closeSession();
    closeDirectSession();
  };
  window.addEventListener("pagehide", onPageHide);

  if (opts.directUrl && typeof RTCPeerConnection !== "undefined") {
    opts.onState("connecting");
    void startDirect(true);
  } else {
    void start();
  }
  return () => {
    stopped = true;
    window.removeEventListener("pagehide", onPageHide);
    cleanupDirect();
    cleanup();
  };
}
