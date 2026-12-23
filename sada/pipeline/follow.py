"""The vertical crop follows the speaker: face positions -> a calm camera path -> an ffmpeg crop.

A few small pictures per second go through the face detector of the live (YuNet, CPU, see `sada.faces`).
The main face is the largest and steadiest one; the small faces of the room are ignored. The camera has a
dead zone, a speed limit and a smoothing. When no face is seen it keeps the last position.

Privacy: detection only, never identification. No picture and no face is written: only the crop positions
reach the ffmpeg command, and they are not kept.
"""

from __future__ import annotations

import subprocess
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np

from . import binaries

FPS = 5.0  # pictures analysed per second
WIDTH = 640  # width of these pictures
SCORE = 0.6  # minimum score of a face
MIN_HEIGHT = 0.10  # face height / picture height: below, it is someone in the room
SAME_SIZE = 0.6  # a later face is the same speaker only if it is about as tall
MIN_SEEN = 3  # a face seen fewer times is noise
LOST_S = 1.0  # a face is still the same one after this gap

# Camera, in widths of the crop: the feel is the same for every picture size.
DEAD_ZONE = 0.15  # the face may be this far from the centre: the camera does not chase it
MAX_SPEED = 0.5  # widths per second
SMOOTH_S = 0.35  # softens each start and stop
PASSES = 300  # enough for the path to settle (a few milliseconds)

CropPath = list[tuple[float, float]]  # [(seconds, centre 0-1), ...]


@dataclass(frozen=True)
class Face:
    """One face, as fractions of the picture."""

    x: float  # horizontal centre
    y: float  # vertical centre
    w: float
    h: float


def _near(a: Face, b: Face) -> bool:
    return abs(a.x - b.x) < 1.2 * a.w and abs(a.y - b.y) < 0.8 * a.h and SAME_SIZE < b.h / a.h < 1 / SAME_SIZE


def main_face(frames: Sequence[Sequence[Face]], fps: float = FPS) -> list[float | None]:
    """Horizontal centre of the main face in each picture, None when it is not seen."""
    tracks: list[dict[int, Face]] = []
    for i, faces in enumerate(frames):
        live = [t for t in tracks if i - max(t) <= LOST_S * fps]
        for face in sorted((f for f in faces if f.h >= MIN_HEIGHT), key=lambda f: -f.h):
            near = [t for t in live if i not in t and _near(t[max(t)], face)]
            if near:
                min(near, key=lambda t: abs(t[max(t)].x - face.x))[i] = face
            else:
                tracks.append({i: face})
    tracks = sorted((t for t in tracks if len(t) >= MIN_SEEN), key=lambda t: -sum(f.h**2 for f in t.values()))
    out: list[float | None] = [None] * len(frames)
    if not tracks:
        return out
    # The speaker can be lost for a while (he turns, he bends): later faces of his size fill the holes.
    size = median(f.h for f in tracks[0].values())
    taken: list[tuple[int, int]] = []
    for t in tracks:
        first, last = min(t), max(t)
        if median(f.h for f in t.values()) < SAME_SIZE * size or any(first <= b and a <= last for a, b in taken):
            continue
        taken.append((first, last))
        for i, face in t.items():
            out[i] = face.x
    return out


def camera(seen: Sequence[float | None], crop_w: float, start: float | None = None, fps: float = FPS) -> list[float]:
    """Centre of the crop for each picture. crop_w: crop width / picture width.

    start: centre given by the user; the camera leaves from there, and stays there without a face.
    """
    lo, hi = crop_w / 2, 1 - crop_w / 2
    first = [x for x in seen if x is not None][: int(fps)]
    if start is None:
        start = median(first) if first else 0.5
    if lo >= hi:
        return [0.5] * len(seen)
    pos = last = min(hi, max(lo, start))
    faces = []
    for i in range(len(seen)):
        # Median of the neighbours: one bad detection does not move the camera. No face: the last one holds.
        around = [x for x in seen[max(0, i - 1) : i + 2] if x is not None]
        if around:
            last = min(hi, max(lo, median(around)))
        faces.append(last)
    # The gentlest path that keeps the face in the dead zone. The clip is already recorded, so the camera
    # knows what comes next: it rests, or pans slowly, instead of running after each move.
    face, zone = np.array(faces), DEAD_ZONE * crop_w
    calm = face
    for _pass in range(PASSES if faces else 0):
        ends = np.pad(calm, 1, mode="edge")
        calm = np.clip((ends[:-2] + ends[1:-1] + ends[2:]) / 3, face - zone, face + zone)
    step = MAX_SPEED * crop_w / fps
    path = []
    for x in calm:
        path.append(pos)
        pos += min(step, max(-step, float(x) - pos))
    return _smooth(path, SMOOTH_S * fps)


def _smooth(path: list[float], sigma: float) -> list[float]:
    """Centred average: no delay, and never faster than the path it is given."""
    if not path:
        return path
    n = max(1, int(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-n, n + 1) / sigma) ** 2)
    return np.convolve(np.pad(path, n, mode="edge"), k / k.sum(), mode="valid").tolist()


def simplify(path: CropPath, tolerance: float) -> CropPath:
    """Fewer points, never further than `tolerance` from the path."""
    if len(path) < 3:
        return path
    (t0, x0), (t1, x1) = path[0], path[-1]
    off = [abs(x - (x0 + (x1 - x0) * (t - t0) / (t1 - t0))) for t, x in path]
    i = max(range(len(off)), key=off.__getitem__)
    if off[i] <= tolerance:
        return [path[0], path[-1]]
    return simplify(path[: i + 1], tolerance)[:-1] + simplify(path[i:], tolerance)


def position(path: CropPath, t: float) -> float:
    """Centre of the crop at second `t`."""
    i = bisect_right(path, t, key=lambda p: p[0])
    if i in (0, len(path)):
        return path[min(i, len(path) - 1)][1]
    (t0, x0), (t1, x1) = path[i - 1], path[i]
    return x0 + (x1 - x0) * (t - t0) / (t1 - t0)


def expression(path: CropPath) -> str:
    """The path as an ffmpeg expression of `t`. The tests are a balanced tree: ffmpeg limits the depth."""
    if len(path) == 1:
        return f"{path[0][1]:.5f}"
    if len(path) == 2:
        (t0, x0), (t1, x1) = path
        if abs(x1 - x0) < 1e-5:
            return f"{x0:.5f}"
        return f"({x0:.5f}+({(x1 - x0) / (t1 - t0):.6f})*(clip(t,{t0:.3f},{t1:.3f})-{t0:.3f}))"
    m = len(path) // 2
    return f"if(lt(t,{path[m][0]:.3f}),{expression(path[: m + 1])},{expression(path[m:])})"


def pictures(src: str, start: float, dur: float, top: float, bottom: float) -> Iterator[np.ndarray]:
    """Small BGR pictures of the extract, without the bands the crop removes."""
    keep = 1 - top - bottom
    vf = f"fps={FPS:g},crop=iw:ih*{keep:.4f}:0:ih*{top:.4f},scale={WIDTH}:-2:flags=fast_bilinear"
    cmd = [binaries.ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}"]
    cmd += ["-i", str(Path(src).resolve()), "-map", "0:v:0", "-vf", vf, "-c:v", "ppm", "-f", "image2pipe", "-"]
    # PPM: each picture gives its own size, also when ffmpeg turned a phone video upright.
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert proc.stdout is not None
    try:
        while proc.stdout.readline().strip() == b"P6":
            w, h = map(int, proc.stdout.readline().split())
            proc.stdout.readline()  # largest value: 255
            data = proc.stdout.read(w * h * 3)
            if len(data) < w * h * 3:
                return
            yield np.ascontiguousarray(np.frombuffer(data, np.uint8).reshape(h, w, 3)[:, :, ::-1])
    finally:
        proc.kill()
        proc.stdout.close()
        proc.wait()


def crop_path(images: Iterable[np.ndarray], detect: Callable, start: float | None = None) -> CropPath | None:
    """Path of the crop over these pictures; None when no speaker is found or nothing can move."""
    frames: list[list[Face]] = []
    w = h = 1
    for image in images:
        h, w = image.shape[:2]
        frames.append(
            [
                Face((f[0] + f[2] / 2) / w, (f[1] + f[3] / 2) / h, f[2] / w, f[3] / h)
                for f in map(_floats, detect(image))
            ]
        )
    crop_w = h * 9 / 16 / w
    seen = main_face(frames)
    if crop_w >= 1 or all(x is None for x in seen):
        return None
    path = [(i / FPS, x) for i, x in enumerate(camera(seen, crop_w, start))]
    return simplify(path, 0.002 * crop_w)  # about two pixels of the clip


def _floats(face: Sequence) -> list[float]:
    return [float(v) for v in face]


def follow(src: str, start: float, dur: float, crop: dict | None) -> CropPath | None:
    """Crop path of the extract [start, start + dur] of `src`; None = keep the fixed crop."""
    from ..faces import yunet_detector

    c = crop or {}
    images = pictures(src, start, dur, c.get("top", 0.0), c.get("bottom", 0.0))
    return crop_path(images, yunet_detector(SCORE), c.get("x"))
