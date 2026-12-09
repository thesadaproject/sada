import { csrf } from "./api";
import { playStream, type MonitorState } from "./streamPlayer";

export type { MonitorState };

/** Plays one control room monitor: WebRTC (WHEP) first, HLS as fallback, both through the back
 *  office proxy (/api/v1/live/watch/<which>/…), which checks the session and the `live` right.
 *  Returns a stop function. `onState` reports "connecting" | "webrtc" | "hls" | "offline". */
export function playMonitor(
  which: "source" | "program" | "preview",
  video: HTMLVideoElement,
  onState: (s: MonitorState) => void,
) {
  const base = `/api/v1/live/watch/${which}`;
  return playStream(video, {
    whepUrl: `${base}/whep`,
    hlsUrl: `${base}/hls/index.m3u8`,
    headers: () => ({ "X-CSRF": csrf() }),
    credentials: "same-origin",
    nativeHls: true,
    onState,
  });
}
