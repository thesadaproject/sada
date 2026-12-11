"""The media of a session, whole, whatever the number of recordings it spans.

The encoder opens a new recording at each (re)launch: after a crash, and after a signal loss (the reconnection screen
is not recorded, the programme resumes in a new file). A session that was on air across such a boundary therefore
spans recordings `recording` .. `end_recording` (see `state.SessionRec`): the first one from `start_pos`, the ones in
between whole, the last one up to `end_file_pos`.

Everything downstream (transcription, verses, clips, the back office's khutba, its clips and replays) reads ONE
recording and two positions. So a session on several recordings is assembled once into one file: the whole files,
concatenated without re-encoding (the live one and the clean one the same way, so they stay aligned), and the
positions become `start_pos` and `end` in that file. The gap (the reconnection screen) is not in any file, hence not in
the assembled one: the times of the transcript are those of what was recorded, one after the other.

`session_media` is cheap and pure when nothing needs assembling (one recording, or a run recorded before this
existed); the pipeline builds the assembled files, the back office only reads what the pipeline left (`build=False`).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import runs
from .i18n import _

log = logging.getLogger("sada")

SIDECAR = "media.json"  # what the assembly left in the session's output folder
FAILED = "media.failed"  # an assembly that could not be done: not tried again before RETRY_FAILED_S
RETRY_FAILED_S = 6 * 3600.0
LIVE_ALL = "recording_all.mkv"
CLEAN_ALL = "recording_all_clean.mkv"


@dataclass(frozen=True)
class Media:
    live: str | None
    clean: str | None
    start: float | None
    end: float | None  # None: to the end of the file
    # where each recording of the range starts on the assembled timeline (s from the start of the first file); empty
    # when nothing was assembled. A position `p` in the k-th recording is `offsets[k] + p` in the assembled file.
    offsets: tuple[float, ...] = ()

    def position(self, k: int, pos: float) -> float | None:
        """`pos` s into the k-th recording of the range, on the assembled timeline (None: not assembled / out of range)."""
        return round(self.offsets[k] + pos, 1) if 0 <= k < len(self.offsets) else None


def place_mark(s: dict, m: dict, media: Media | None) -> float | None:
    """A mark the control room made during session `s` ({"at"} or, once the session went on in another recording,
    {"recording", "pos"}), in s from the start of the session; None when it cannot be placed (never guessed)."""
    at = m.get("at")
    if at is not None:
        return float(at)
    start = media.start if media is not None else None
    if media is None or start is None or m.get("recording") is None:
        return None
    placed = media.position(int(m["recording"]) - (s.get("recording") or 0), float(m.get("pos") or 0.0))
    return round(max(placed - start, 0.0), 1) if placed is not None else None


def verse_on_air(s: dict, media: Media | None = None) -> list[tuple[float, float | None]]:
    """Spans of session `s` (s from its start; end None: to the end) where Sada Studio drew the verse subtitle on
    air: the stream, and so the clips cut from it, already carry it."""
    spans: list[tuple[float, float | None]] = []
    since = None
    for m in s.get("verse_marks") or []:
        at = place_mark(s, m, media)
        if at is None:
            continue
        if m.get("on") and since is None:
            since = at
        elif not m.get("on") and since is not None:
            spans.append((since, at))
            since = None
    if since is not None:
        spans.append((since, None))
    return spans


def indexes(data: dict, s: dict) -> list[int]:
    """Numbers of the recordings the session spans, in order (one for a run recorded before the range existed)."""
    recs = data.get("recordings") or []
    first = s.get("recording")
    if first is None:
        first = len(recs) - 1
    last = s.get("end_recording")
    if last is None or not 0 <= first <= last < len(recs):
        return [first] if 0 <= first < len(recs) else []
    return list(range(first, last + 1))


def _legacy(data: dict, s: dict) -> Media:
    live, clean = runs.sources(data, s)
    return Media(live, clean, s.get("start_pos"), s.get("end_pos"))


def _duration(path: str) -> float | None:
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        ).stdout.strip()
        value = float(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return value if value > 0 else None


def _concat(paths: list[str], dest: Path) -> bool:
    exe = shutil.which("ffmpeg")
    if not exe:
        return False
    listing = dest.with_suffix(".txt")
    listing.write_text("".join("file '{}'\n".format(p.replace("'", "'\\''")) for p in paths), encoding="utf-8")
    tmp = dest.with_name(dest.stem + ".tmp.mkv")
    try:
        subprocess.run(
            [exe, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(tmp)],
            check=True,
            capture_output=True,
            timeout=3600,
        )
        os.replace(tmp, dest)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        listing.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


def _usable(path: str | None) -> bool:
    return bool(path) and Path(path).exists() and Path(path).stat().st_size > 0


def needs_assembly(data: dict, s: dict, outdir: Path) -> bool:
    """The session spans several recordings and nothing was assembled yet (and no recent failure to wait out)."""
    if len(indexes(data, s)) <= 1 or (Path(outdir) / SIDECAR).exists():
        return False
    failed = Path(outdir) / FAILED
    try:
        return not failed.exists() or time.time() - failed.stat().st_mtime > RETRY_FAILED_S
    except OSError:
        return True


def session_media(data: dict, s: dict, outdir: Path, build: bool = False, clean: bool = True) -> Media:
    """Recording(s) of the session as ONE live file, one clean file (or None) and the positions in them.

    `outdir`: the session's output folder, where the assembled files and the sidecar are kept. `build`: assemble now
    if it was not done (pipeline); otherwise (back office) the answer is the assembled files if they exist, else the
    first recording as before."""
    nums = indexes(data, s)
    if len(nums) <= 1:
        return _legacy(data, s)
    side = outdir / SIDECAR
    if side.exists():
        try:
            m = json.loads(side.read_text(encoding="utf-8"))
            if _usable(m.get("live")):
                clean_path = m.get("clean") if _usable(m.get("clean")) else None
                return Media(m["live"], clean_path, m["start"], m["end"], tuple(m.get("offsets") or ()))
        except (OSError, ValueError, KeyError):
            pass
    if not build or not needs_assembly(data, s, Path(outdir)):
        return _legacy(data, s)
    built = _assemble(data, s, nums, Path(outdir), clean)
    if built is None:
        try:  # not tried again at every look: whoever asks next within RETRY_FAILED_S gets the first recording
            Path(outdir).mkdir(parents=True, exist_ok=True)
            (Path(outdir) / FAILED).write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass
    return built or _legacy(data, s)


def _assemble(data: dict, s: dict, nums: list[int], outdir: Path, clean: bool = True) -> Media | None:
    recs, cleans = data.get("recordings") or [], data.get("recordings_clean") or []
    lives = [recs[i] for i in nums]
    if not all(_usable(p) for p in lives):
        log.warning(
            _("session {index}: a recording of its range is missing, only the first one is used", index=s.get("index"))
        )
        return None
    before = [_duration(p) for p in lives[:-1]]
    if any(d is None for d in before):
        log.warning(
            _("session {index}: duration of a recording unknown, only the first one is used", index=s.get("index"))
        )
        return None
    outdir.mkdir(parents=True, exist_ok=True)
    live_all = outdir / LIVE_ALL
    if not _concat(lives, live_all):
        log.warning(
            _("session {index}: the recordings could not be joined, only the first one is used", index=s.get("index"))
        )
        return None
    clean_all = None
    if clean and len(cleans) == len(recs):
        parts = [cleans[i] for i in nums]
        if all(_usable(p) for p in parts) and _concat(parts, outdir / CLEAN_ALL):
            clean_all = str(outdir / CLEAN_ALL)
    last = s.get("end_file_pos")
    end = None if last is None else round(sum(before) + float(last), 3)
    offsets, total = [], 0.0
    for d in before:
        offsets.append(round(total, 3))
        total += d
    offsets.append(round(total, 3))
    media = Media(str(live_all), clean_all, s.get("start_pos"), end, tuple(offsets))
    (outdir / SIDECAR).write_text(
        json.dumps(
            {"live": media.live, "clean": media.clean, "start": media.start, "end": media.end, "offsets": offsets},
            indent=1,
        ),
        encoding="utf-8",
    )
    (outdir / FAILED).unlink(missing_ok=True)
    log.info(_("session {index}: {count} recordings joined", index=s.get("index"), count=len(nums)))
    return media
