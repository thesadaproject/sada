"""Face at the minbar: frontal face detection on the camera (YuNet, without GPU).

A separate ffmpeg reads the camera a few frames per second, cropped to the minbar region (`face_roi`), in a small
BGR format. Each frame is passed to YuNet: "face" = at least one frontal face whose score exceeds `threshold`.

Two signals come out of it:

* **arrival** (`settled_run`): the same face has been standing at the same place for some seconds. The imam is at the
  minbar: the session starts without waiting for 20 s of voice. Someone walking past the camera does not stay at one
  place, so does not count (see `SettledFaces`).
* **departure** (`absence_run`): no frontal face any more.

Departure is the end-of-khutba signal: the imam standing facing the congregation is seen frontally;
during the prayer he turns his back (qibla) and the room is in profile or from behind, so no
frontal face is left in front of the minbar. The audio signal alone is not enough — a full
room is never silent.

Privacy: this is face *detection*, never recognition. No frame is written, no identity is computed, no template is
kept: the module knows that somebody faces the camera, not who. Only a score, durations and a boolean leave it.

Cost: the camera is read only while a decision depends on it (`FaceMonitor.watch`), decoded on one thread without the
frames nothing refers to. 640x360 finds a face 32 px high in a 720p picture; 320x180 needed 60 px, i.e. missed an imam
filmed from the back of the room. The model (232 KB, YuNet
2023mar, MIT licence) is embedded in `sada/models/`.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import source
from .i18n import _

FRAME_TIMEOUT = 5.0  # no frame for this long: source considered lost
MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"


@dataclass
class _Spot:
    """A face seen at one place: where, since when, and in how many of the frames looked at since."""

    x: float
    y: float
    size: float
    since: float
    last: float
    hits: int = 1
    looks: int = 1


@dataclass
class SettledFaces:
    """How long the same face has been standing at the same place (pure: no I/O, no identity).

    "The same" is a matter of place only: a face within `radius` face widths of where it was first seen. A person at
    the minbar sways and turns their head, and stays within it; a person walking past leaves it in a second or two.
    """

    radius: float = 2.0  # in face widths
    gap_s: float = 2.5  # not seen for this long (head turned, hand in front): the face has left
    ratio: float = 0.5  # ... and it was seen in at least this share of the frames
    _spots: list[_Spot] = field(default_factory=list, repr=False)

    def update(self, faces, now: float) -> float:
        """Faces of a new frame, `(x, y, w, h, ..., score)` → longest stay in seconds (0: nobody has settled)."""
        for s in self._spots:
            s.looks += 1
        taken: set[int] = set()
        for f in faces:
            cx, cy, size = float(f[0]) + float(f[2]) / 2, float(f[1]) + float(f[3]) / 2, max(1.0, float(f[2]))
            near = [
                (abs(cx - s.x) + abs(cy - s.y), i)
                for i, s in enumerate(self._spots)
                if i not in taken and abs(cx - s.x) <= self.radius * s.size and abs(cy - s.y) <= self.radius * s.size
            ]
            if near:
                i = min(near)[1]
                self._spots[i].hits += 1
                self._spots[i].last = now
                taken.add(i)
            else:
                taken.add(len(self._spots))
                self._spots.append(_Spot(cx, cy, size, now, now))
        self._spots = [s for s in self._spots if now - s.last <= self.gap_s]
        return max(
            (s.last - s.since for s in self._spots if s.hits >= 3 and s.hits >= self.ratio * s.looks), default=0.0
        )

    def reset(self) -> None:
        self._spots.clear()


#: The camera came back within this delay: what was seen before still holds.
RECONNECT_S = 60.0


@dataclass
class FaceGate:
    """Pure temporal decision (no I/O), testable with a fake detector.

    `detect(image, roi)` must return the list of faces found in the ROI region,
    each face being a tuple whose last element is the score (0–1).
    """

    detect: object  # callable(image, roi) -> [(x, y, w, h, score), …]
    roi: tuple[float, ...] = (0.0, 0.0, 1.0, 1.0)  # x0, y0, x1, y1 as fractions
    threshold: float = 0.6  # minimum score for a frontal face
    hold_s: float = 4.0  # a face seen counts as "present" for this delay
    min_size: float = 0.06  # smallest face that can "settle", as a share of the zone's width: a wide shot of the room
    # is full of small faces that do not move, and none of them is about to give the khutba
    _seen_close: bool = field(default=False, repr=False)  # somebody that big was seen: smaller faces are the room's
    _last_face: float | None = field(default=None, repr=False)
    _last_seen: float | None = field(default=None, repr=False)
    last_score: float | None = field(default=None, repr=False)
    settled: SettledFaces = field(default_factory=SettledFaces, repr=False)
    settled_run: float = field(default=0.0, repr=False)  # seconds the same face has been standing there

    def reset(self) -> None:
        """The camera was not looked at for a while: what was seen before says nothing about now."""
        self._last_face = self._last_seen = self.last_score = None
        self._seen_close = False
        self.settled.reset()
        self.settled_run = 0.0

    def update(self, image: np.ndarray, now: float) -> bool:
        """New frame → frontal face at instant `now`?"""
        if len(self.roi) != 4:
            raise ValueError(_("face zone: 4 fractions expected, {count} received", count=len(self.roi)))
        x0, y0, x1, y1 = self.bounds(image.shape)
        zone = image[y0:y1, x0:x1]
        faces = self.detect(zone, None) or []
        scores = [float(f[-1]) for f in faces if len(f)]
        best = max(scores) if scores else 0.0
        self.last_score = best
        self._last_seen = now
        smallest = self.min_size * zone.shape[1]
        close = [f for f in faces if len(f) and float(f[-1]) >= self.threshold and float(f[2]) >= smallest]
        self.settled_run = self.settled.update(close, now)
        self._seen_close = self._seen_close or bool(close)
        # a camera that only ever sees small faces (a very wide shot) still tells the end of the khutba by them
        if close or (best >= self.threshold and not self._seen_close):
            self._last_face = now
        return self.present(now)

    def bounds(self, shape: tuple[int, ...]) -> tuple[int, int, int, int]:
        """Usable region in pixels (at least 1×1, within the frame)."""
        h, w = shape[0], shape[1]
        fx0, fy0, fx1, fy1 = self.roi
        bx0 = min(max(int(round(fx0 * w)), 0), w - 1)
        by0 = min(max(int(round(fy0 * h)), 0), h - 1)
        bx1 = min(max(int(round(fx1 * w)), bx0 + 1), w)
        by1 = min(max(int(round(fy1 * h)), by0 + 1), h)
        return bx0, by0, bx1, by1

    def present(self, now: float) -> bool:
        return self._last_face is not None and (now - self._last_face) <= self.hold_s

    def absence_run(self, now: float) -> float | None:
        """Seconds elapsed since the last frontal face (None: no face seen yet)."""
        return None if self._last_face is None else now - self._last_face


def yunet_detector(threshold: float = 0.6, size: tuple[int, int] = (640, 360)):
    """Ready-to-use YuNet detector: callable(BGR image, roi) -> [(x, y, w, h, score)]."""
    import cv2

    # Nothing else here uses OpenCV. One thread: a frame takes about 10 ms, and spreading it over every core of a
    # small server costs more than it saves, at the expense of the encoder.
    cv2.setNumThreads(1)

    det = cv2.FaceDetectorYN.create(str(MODEL), "", size, threshold, 0.3, 5000)

    def detect(image, _roi=None):
        det.setInputSize((image.shape[1], image.shape[0]))
        _scores, faces = det.detect(image)
        if faces is None:
            return []
        return [tuple(f) for f in faces]

    return detect


class FaceMonitor(threading.Thread):
    """Camera reader thread; `present()` and `absence_run()` are safe from any thread."""

    def __init__(self, url: str, gate: FaceGate, width: int = 640, height: int = 360, fps: float = 3.0, log=print):
        super().__init__(daemon=True, name="faces")
        self.url, self.gate, self.width, self.height, self.fps, self.log = url, gate, width, height, fps, log
        # The minbar region is cropped by ffmpeg, before the picture is reduced: a small region is seen closer, and the
        # gate then looks at the whole of what it receives.
        self.roi = tuple(gate.roi)
        if len(self.roi) != 4:
            raise ValueError(_("face zone: 4 fractions expected, {count} received", count=len(self.roi)))
        gate.roi = (0.0, 0.0, 1.0, 1.0)
        self.stop_flag = threading.Event()
        self._watching = threading.Event()
        self._lock = threading.Lock()
        self._present = False
        self._settled = 0.0
        self._absence: float | None = None
        self._score: float | None = None
        self._last_frame = 0.0
        self.connected = False
        self.proc: subprocess.Popen | None = None

    @property
    def frame_bytes(self) -> int:
        return self.width * self.height * 3

    def watch(self, on: bool) -> None:
        """Reads the camera only while something depends on it: an orchestrator waits for days between two khutbas."""
        if on == self._watching.is_set():
            return
        if on:
            self._watching.set()
        else:
            self._watching.clear()
            self._terminate()

    def filters(self) -> str:
        x0, y0, x1, y1 = (min(max(float(v), 0.0), 1.0) for v in self.roi)
        w, h = max(x1 - x0, 0.02), max(y1 - y0, 0.02)
        crop = "" if (w, h) == (1.0, 1.0) else f"crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x0:.4f}:ih*{y0:.4f},"
        # the proportions are kept (bars, not a stretched face): a region is rarely 16:9
        size = f"{self.width}:{self.height}"
        return (
            f"fps={self.fps:g},{crop}scale={size}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
            f"pad={size}:(ow-iw)/2:(oh-ih)/2,format=bgr24"
        )

    def run(self) -> None:
        while not self.stop_flag.is_set():
            if not self._watching.wait(0.5):
                continue
            seen = self.gate._last_seen
            if seen is None or time.monotonic() - seen > RECONNECT_S:
                self.gate.reset()
            else:  # a reconnection in the middle of a khutba: how long the minbar has been empty is still known
                self.gate.settled.reset()
            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-threads",
                "1",
                "-skip_frame",
                "noref",
                "-skip_loop_filter",
                "all",
                *source.input_options(self.url),
                "-i",
                self.url,
                "-an",
                "-vf",
                self.filters(),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-",
            ]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if self._watching.is_set():  # else switched off while it was starting
                    self._read(self.proc)
                self._terminate()
            except Exception as e:  # noqa: BLE001 - we restart, the camera may come back
                self.log(_("Face: error {error}", error=e))
            self.connected = False
            with self._lock:
                self._present, self._absence, self._score, self._settled = False, None, None, 0.0
            if self.stop_flag.wait(2.0):
                break

    def _read(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        while self._watching.is_set() and not self.stop_flag.is_set():
            frame = proc.stdout.read(self.frame_bytes)
            if len(frame) < self.frame_bytes:
                return
            img = np.frombuffer(frame, dtype=np.uint8).reshape(self.height, self.width, 3)
            now = time.monotonic()
            try:
                present = self.gate.update(img, now)
            except ValueError as e:
                self.log(_("Face: frame ignored ({error})", error=e))
                continue
            with self._lock:
                self.connected = True
                self._last_frame = now
                self._present = present
                self._settled = self.gate.settled_run
                self._absence = self.gate.absence_run(now)
                self._score = self.gate.last_score

    def _alive(self) -> bool:
        return self.connected and (time.monotonic() - self._last_frame) <= FRAME_TIMEOUT

    def present(self) -> bool | None:
        """True/False, or None if the camera no longer provides frames (detection unusable)."""
        with self._lock:
            return self._present if self._alive() else None

    def absence_run(self) -> float | None:
        """Seconds without a frontal face, or None if detection is not usable."""
        with self._lock:
            return self._absence if self._alive() else None

    def settled_run(self) -> float | None:
        """Seconds the same face has been standing at the minbar (0: nobody), or None if detection is not usable."""
        with self._lock:
            return self._settled if self._alive() else None

    def last_score(self) -> float | None:
        with self._lock:
            return self._score

    def stop(self) -> None:
        self.stop_flag.set()
        self._terminate()

    def _terminate(self) -> None:
        proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()
