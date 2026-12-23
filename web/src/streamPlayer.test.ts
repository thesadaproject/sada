// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { playStream } from "./streamPlayer";

describe("playStream", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("sends Bearer header on WHEP POST and DELETEs the WHEP session on stop", async () => {
    const close = vi.fn();
    const setRemoteDescription = vi.fn().mockResolvedValue(undefined);
    class FakePeerConnection {
      iceGatheringState = "complete";
      connectionState = "new";
      localDescription: { sdp: string } | null = null;
      ontrack: ((e: { track: MediaStreamTrack }) => void) | null = null;
      onconnectionstatechange: (() => void) | null = null;
      onicegatheringstatechange: (() => void) | null = null;
      addTransceiver = vi.fn();
      createOffer = vi.fn().mockResolvedValue({ type: "offer", sdp: "v=0-offer" });
      setLocalDescription = vi.fn(async (d: { sdp: string }) => { this.localDescription = d; });
      setRemoteDescription = setRemoteDescription;
      close = close;
    }

    vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
    vi.stubGlobal("MediaStream", class { addTrack = vi.fn(); });

    fetchMock.mockResolvedValueOnce(
      new Response("v=0-answer", { status: 201, headers: { Location: "/api/v1/screen/whep/sess-9" } }),
    );
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

    const video = document.createElement("video");
    const states: string[] = [];
    const stop = playStream(video, {
      whepUrl: "/api/v1/screen/whep",
      hlsUrl: "/api/v1/screen/hls/index.m3u8",
      headers: () => ({ Authorization: "Bearer sscr_1.secret" }),
      credentials: "omit",
      onState: (s) => states.push(s),
    });

    await vi.waitFor(() => expect(setRemoteDescription).toHaveBeenCalledTimes(1));

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/screen/whep",
      expect.objectContaining({
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/sdp", Authorization: "Bearer sscr_1.secret" },
        body: "v=0-offer",
      }),
    );
    expect(states).toEqual(["connecting"]);

    stop();
    expect(close).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/screen/whep/sess-9",
      expect.objectContaining({
        method: "DELETE",
        credentials: "omit",
        headers: { Authorization: "Bearer sscr_1.secret" },
        keepalive: true,
      }),
    );
  });

  it("stops and calls onUnauthorized when WHEP returns 401", async () => {
    const close = vi.fn();
    class FakePeerConnection {
      iceGatheringState = "complete";
      localDescription: { sdp: string } | null = null;
      addTransceiver = vi.fn();
      createOffer = vi.fn().mockResolvedValue({ type: "offer", sdp: "v=0" });
      setLocalDescription = vi.fn(async (d: { sdp: string }) => { this.localDescription = d; });
      setRemoteDescription = vi.fn();
      close = close;
    }

    vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
    vi.stubGlobal("MediaStream", class { addTrack = vi.fn(); });
    fetchMock.mockResolvedValueOnce(new Response("unauthorized", { status: 401 }));

    const onUnauthorized = vi.fn();
    const video = document.createElement("video");
    const stop = playStream(video, {
      whepUrl: "/api/v1/screen/whep",
      hlsUrl: "/api/v1/screen/hls/index.m3u8",
      headers: () => ({ Authorization: "Bearer sscr_1.revoked" }),
      credentials: "omit",
      onState: () => undefined,
      onUnauthorized,
    });

    await vi.waitFor(() => expect(onUnauthorized).toHaveBeenCalledTimes(1));
    expect(close).toHaveBeenCalledTimes(1);
    stop();
  });

  it("goes straight to HLS without touching WebRTC when preferHls is set", async () => {
    const created = vi.fn();
    vi.stubGlobal("RTCPeerConnection", class { constructor() { created(); } });
    fetchMock.mockResolvedValue(new Response("", { status: 404 }));
    const states: string[] = [];
    const stop = playStream(document.createElement("video"), {
      whepUrl: "/api/v1/screen/whep",
      hlsUrl: "/api/v1/screen/hls/index.m3u8",
      preferHls: true,
      onState: (st) => states.push(st),
    });
    await vi.waitFor(() => expect(states.length).toBeGreaterThan(0));
    stop();
    expect(created).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalledWith("/api/v1/screen/whep", expect.anything());
  });

  describe("a decoder that shows nothing", () => {
    /** Connects, then answers each stats check with the next [received, decoded] pair. */
    const connected = async (counts: [number, number][]) => {
      vi.useFakeTimers();
      const made: { connectionState: string; onconnectionstatechange: (() => void) | null }[] = [];
      const close = vi.fn();
      class FakePeerConnection {
        iceGatheringState = "complete";
        connectionState = "new";
        localDescription = { sdp: "v=0" };
        onconnectionstatechange: (() => void) | null = null;
        constructor() { made.push(this); }
        addTransceiver = vi.fn();
        createOffer = vi.fn().mockResolvedValue({});
        setLocalDescription = vi.fn().mockResolvedValue(undefined);
        setRemoteDescription = vi.fn().mockResolvedValue(undefined);
        getStats = vi.fn(async () => {
          const [framesReceived, framesDecoded] = counts.shift() ?? [0, 0];
          return new Map([["v", { type: "inbound-rtp", kind: "video", framesReceived, framesDecoded }]]);
        });
        close = close;
      }
      vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
      vi.stubGlobal("MediaStream", class { addTrack = vi.fn(); });
      fetchMock.mockImplementation(async () => new Response("v=0", { status: 201 }));
      const stop = playStream(document.createElement("video"), {
        whepUrl: "/whep", hlsUrl: "/hls", onState: () => undefined,
      });
      await vi.advanceTimersByTimeAsync(0);
      made[0].connectionState = "connected";
      made[0].onconnectionstatechange?.();
      return { close, stop };
    };

    it("leaves WebRTC when pictures arrive and none is decoded", async () => {
      const { close, stop } = await connected([[100, 0], [200, 0]]);
      await vi.advanceTimersByTimeAsync(4000);
      expect(close).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(4000);
      expect(close).toHaveBeenCalledTimes(1);
      stop();
    });

    it("keeps WebRTC while pictures are decoded, or while none arrives", async () => {
      const { close, stop } = await connected([[100, 90], [200, 180], [200, 180], [200, 180], [300, 280]]);
      await vi.advanceTimersByTimeAsync(20_000);
      expect(close).not.toHaveBeenCalled();
      stop();
    });
  });
});

describe("direct picture", () => {
  const fetchMock = vi.fn();
  let peers: FakePeer[] = [];
  let directAnswer: () => Promise<Response>;

  class FakePeer {
    iceGatheringState = "complete";
    connectionState = "new";
    localDescription: { sdp: string } | null = null;
    ontrack: ((e: { track: unknown }) => void) | null = null;
    onconnectionstatechange: (() => void) | null = null;
    frames = 0;
    decodes = true;
    closed = false;
    addTransceiver = vi.fn();
    createOffer = vi.fn().mockResolvedValue({ type: "offer", sdp: "v=0-offer" });
    setLocalDescription = vi.fn(async (d: { sdp: string }) => { this.localDescription = d; });
    setRemoteDescription = vi.fn().mockResolvedValue(undefined);
    constructor() { peers.push(this); }
    getStats = async () => new Map([["v", {
      type: "inbound-rtp", kind: "video", framesReceived: this.frames, framesDecoded: this.decodes ? this.frames : 0,
    }]]);
    close() { this.closed = true; }
    go(state: string) {
      this.connectionState = state;
      this.onconnectionstatechange?.();
    }
  }

  const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));
  const calls = (method: string, url: string) =>
    fetchMock.mock.calls.filter(([u, init]) => u === url && init?.method === method).length;
  const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
  /** Lets time pass while the direct peer keeps receiving frames. */
  const playing = async (peer: FakePeer, ms: number) => {
    for (let t = 0; t < ms; t += 500) {
      peer.frames += 10;
      await wait(500);
    }
  };

  const play = (more = {}) => {
    const video = document.createElement("video");
    video.play = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(video, "srcObject", { value: null, writable: true }); // the fake stream is accepted
    const states: string[] = [];
    const stop = playStream(video, {
      directUrl: "/direct",
      whepUrl: "/whep",
      hlsUrl: "/hls/index.m3u8",
      headers: () => ({ Authorization: "Bearer sscr_1.secret" }),
      onState: (s) => states.push(s),
      ...more,
    });
    return { video, states, stop };
  };

  beforeEach(() => {
    peers = [];
    directAnswer = () => json({ session: "abc", sdp: "v=0-answer" });
    vi.useFakeTimers();
    fetchMock.mockReset();
    fetchMock.mockImplementation((url: string, init: RequestInit) => {
      if (init.method === "DELETE") return Promise.resolve(new Response(null, { status: 204 }));
      if (url === "/direct") return directAnswer();
      return Promise.resolve(new Response("v=0-relay", { status: 201, headers: { Location: "/whep/relay-1" } }));
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("RTCPeerConnection", FakePeer);
    vi.stubGlobal("MediaStream", class { addTrack = vi.fn(); });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it.each([false, true])("is chosen first, without touching the relay (sound on: %s)", async (preferHls) => {
    const { states, stop } = play({ preferHls });
    await wait(0);
    const [, init] = fetchMock.mock.calls[0];
    expect(JSON.parse(init.body)).toEqual({ sdp: "v=0-offer" });
    expect(init.headers.Authorization).toBe("Bearer sscr_1.secret");
    peers[0].go("connected");
    await playing(peers[0], 10_000);
    expect(states).toEqual(["connecting", "direct"]);
    expect(peers).toHaveLength(1);
    expect(calls("POST", "/whep")).toBe(0);
    stop();
    expect(calls("DELETE", "/direct/abc")).toBe(1);
    expect(peers[0].closed).toBe(true);
  });

  it.each([409, 504, 404])("plays the relay at once when the server answers %s", async (status) => {
    directAnswer = () => json({ code: "x" }, status);
    const { states, stop } = play();
    await wait(0);
    expect(calls("POST", "/whep")).toBe(1);
    peers[1].go("connected");
    expect(states.at(-1)).toBe("webrtc");
    stop();
    expect(calls("DELETE", "/whep/relay-1")).toBe(1);
  });

  it("tries again after 30 s and leaves the relay only once direct frames arrive", async () => {
    directAnswer = () => json({}, 409);
    const { states, stop } = play();
    await wait(0);
    peers[1].go("connected");
    directAnswer = () => json({ session: "abc", sdp: "v=0-answer" });
    await wait(29_000);
    expect(calls("POST", "/direct")).toBe(1);
    await wait(1000);
    expect(calls("POST", "/direct")).toBe(2);
    peers[2].go("connected");
    await wait(1000);
    expect(peers[1].closed).toBe(false); // connected without a frame yet: the relay still plays
    expect(states.at(-1)).toBe("webrtc");
    await playing(peers[2], 1000);
    expect(states.at(-1)).toBe("direct");
    expect(peers[1].closed).toBe(true);
    expect(calls("DELETE", "/whep/relay-1")).toBe(1);
    stop();
  });

  it("keeps the relay's picture while the direct one is not decoded yet", async () => {
    directAnswer = () => json({}, 409);
    const { video, states, stop } = play();
    await wait(0);
    peers[1].go("connected");
    peers[1].ontrack?.({ track: {} });
    const relay = video.srcObject;
    directAnswer = () => json({ session: "abc", sdp: "v=0-answer" });
    await wait(30_000);
    peers[2].decodes = false;
    peers[2].go("connected");
    await playing(peers[2], 6000);
    expect(video.srcObject).toBe(relay);
    expect(peers[1].closed).toBe(false);
    peers[2].decodes = true;
    await playing(peers[2], 1000);
    expect(states.at(-1)).toBe("direct");
    expect(video.srcObject).not.toBe(relay);
    expect(peers[1].closed).toBe(true);
    stop();
  });

  it("leaves a slow box the time to decode its first direct frame, not for ever", async () => {
    const { states, stop } = play();
    await wait(0);
    peers[0].decodes = false;
    peers[0].go("connected");
    await playing(peers[0], 9000);
    expect(states.at(-1)).toBe("direct");
    expect(calls("POST", "/whep")).toBe(0);
    await playing(peers[0], 6000);
    expect(calls("POST", "/whep")).toBe(1);
    stop();
  });

  it("goes back to the relay after 4 s without a frame, then tries direct again", async () => {
    const { states, stop } = play();
    await wait(0);
    peers[0].go("connected");
    await playing(peers[0], 2000);
    expect(states.at(-1)).toBe("direct");
    await wait(3000);
    expect(calls("POST", "/whep")).toBe(0);
    await wait(1500);
    expect(calls("POST", "/whep")).toBe(1);
    expect(calls("DELETE", "/direct/abc")).toBe(1);
    await wait(30_000);
    expect(calls("POST", "/direct")).toBe(2);
    stop();
  });

  it("goes back to the relay at once when the Studio closes", async () => {
    const { stop } = play();
    await wait(0);
    peers[0].go("connected");
    await playing(peers[0], 1000);
    peers[0].go("disconnected");
    await wait(0);
    expect(calls("POST", "/whep")).toBe(1);
    stop();
  });

  it("frees a session answered after the screen left", async () => {
    let answer: (r: Response) => void = () => undefined;
    directAnswer = () => new Promise((done) => { answer = done; });
    const { stop } = play();
    await wait(0);
    stop();
    answer(new Response(JSON.stringify({ session: "late", sdp: "v=0" })));
    await wait(0);
    expect(calls("DELETE", "/direct/late")).toBe(1);
    await wait(60_000);
    expect(calls("POST", "/whep")).toBe(0);
  });

  it("does not wait for ever for a server that says nothing", async () => {
    directAnswer = () => new Promise(() => undefined);
    const { stop } = play();
    await wait(9500);
    expect(calls("POST", "/whep")).toBe(1);
    stop();
  });

  it("stops on a refused credential", async () => {
    directAnswer = () => json({}, 401);
    const onUnauthorized = vi.fn();
    play({ onUnauthorized });
    await wait(60_000);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(calls("POST", "/whep")).toBe(0);
  });
});
