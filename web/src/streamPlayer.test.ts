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
