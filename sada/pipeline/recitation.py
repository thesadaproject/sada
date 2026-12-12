"""Offline Qur'an recitation tracking via Tilawa (`@tilawa/core` in Node.js).

Complements Whisper fuzzy verse matching (`verses.py`) in the post-live pipeline: Tilawa tracks
continuous Qur'an recitation (tarawih, verses recited inside a khutbah) directly from the 16 kHz
audio, giving accurate verse boundaries even under mosque PA reverb or Warsh/fast recitation.

Graceful degradation: if Node.js (>= 20.12) or `tools/tilawa/node_modules` is absent, or if
`SADA_TILAWA=0`, `available()` returns False and the pipeline keeps using Whisper alone. Any
subprocess failure is logged and returns None so the pipeline is never broken.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from .. import paths
from . import binaries
from .arabic import normalize

MIN_NODE_VERSION = (20, 12)
DEFAULT_TOOLS_DIR = paths.ROOT / "tools" / "tilawa"
START_CORRECTION_GAP_S = 8.0
START_CORRECTION_MAX_S = 15.0

_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})
_NODE_VER_CACHE: dict[str, tuple[int, int] | None] = {}


def tools_dir() -> Path:
    """Directory containing `scan.mjs` and its `node_modules` (`SADA_TILAWA_DIR` overrides)."""
    override = os.environ.get("SADA_TILAWA_DIR", "").strip()
    return Path(override) if override else DEFAULT_TOOLS_DIR


def _disabled() -> bool:
    return os.environ.get("SADA_TILAWA", "").strip().lower() in _DISABLED_VALUES


def _node_version(exe: str) -> tuple[int, int] | None:
    if exe in _NODE_VER_CACHE:
        return _NODE_VER_CACHE[exe]
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            _NODE_VER_CACHE[exe] = None
            return None
        m = re.match(r"v?(\d+)\.(\d+)", r.stdout.strip())
        ver = (int(m.group(1)), int(m.group(2))) if m else None
    except Exception:  # noqa: BLE001
        ver = None
    _NODE_VER_CACHE[exe] = ver
    return ver


def available() -> bool:
    """True when Tilawa scanning is enabled and Node >= 20.12 + `tools/tilawa/node_modules` are ready."""
    if _disabled():
        return False
    tdir = tools_dir()
    if not (tdir / "scan.mjs").is_file() or not (tdir / "node_modules").is_dir():
        return False
    node = shutil.which("node")
    if not node:
        return False
    ver = _node_version(node)
    return ver is not None and ver >= MIN_NODE_VERSION


def _cache_dir() -> Path:
    override = os.environ.get("TILAWA_CACHE_DIR", "").strip()
    return Path(override) if override else (paths.CACHE / "tilawa")


def _probe_wav(wav: Path) -> tuple[float, bool]:
    """Return `(duration_s, is_16k_mono_pcm16)` for `wav`."""
    with wave.open(str(wav), "rb") as w:
        rate = w.getframerate()
        frames = w.getnframes()
        dur = frames / rate if rate > 0 else 0.0
        ok = w.getnchannels() == 1 and rate == 16000 and w.getsampwidth() == 2
        return dur, ok


def parse_output(raw: str) -> list[dict] | None:
    """Parse stdout JSON from `tools/tilawa/scan.mjs` into a validated list of runs, or None."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        return None
    runs: list[dict] = []
    for item in data["runs"]:
        if not isinstance(item, dict):
            return None
        try:
            surah = int(item["surah"])
            ayah = int(item["ayah"])
            start = float(item["start"])
            end = float(item["end"])
            conf = float(item["confidence"])
            events = int(item.get("events", 0))
        except (KeyError, TypeError, ValueError):
            return None
        if surah < 1 or surah > 114 or ayah < 1 or start < 0 or end < start:
            continue
        runs.append(
            {
                "surah": surah,
                "ayah": ayah,
                "start": start,
                "end": end,
                "confidence": max(0.0, min(1.0, conf)),
                "events": events,
            }
        )
    return runs


def scan(wav: str | Path, log=print) -> list[dict] | None:
    """Run `tools/tilawa/scan.mjs` on `wav` and return smoothed ayah runs, or None on any failure."""
    wav_path = Path(wav)
    if not wav_path.is_file():
        log(f"recitation: audio file not found: {wav_path}")
        return None
    node = shutil.which("node")
    script = tools_dir() / "scan.mjs"
    if not node or not script.is_file():
        log("recitation: node or scan.mjs unavailable")
        return None

    tmp_dir: tempfile.TemporaryDirectory | None = None
    scan_wav = wav_path
    duration_s = 0.0
    try:
        try:
            duration_s, is_pcm16_16k = _probe_wav(wav_path)
        except Exception:  # noqa: BLE001 — non-WAV or unusual header: let ffmpeg convert it
            duration_s, is_pcm16_16k = 0.0, False

        if not is_pcm16_16k:
            tmp_dir = tempfile.TemporaryDirectory(prefix="sada_tilawa_")
            scan_wav = Path(tmp_dir.name) / "audio16k.wav"
            subprocess.run(
                [
                    binaries.ffmpeg(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(wav_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(scan_wav),
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            duration_s, _ = _probe_wav(scan_wav)

        cache = _cache_dir()
        cache.mkdir(parents=True, exist_ok=True)
        # Generous timeout: real RTF is ~0.05x, plus headroom for first-run model download (68 MB).
        timeout_s = max(120, int(duration_s * 1.5) + 120)
        env = {**os.environ, "TILAWA_TELEMETRY": "0", "TILAWA_CACHE_DIR": str(cache)}
        proc = subprocess.run(
            [node, str(script), str(scan_wav), "--cache-dir", str(cache)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = err[-1][:200] if err else f"exit {proc.returncode}"
            log(f"recitation: tilawa scan failed ({detail})")
            return None
        runs = parse_output(proc.stdout)
        if runs is None:
            log("recitation: invalid JSON output from tilawa scanner")
            return None
        return runs
    except subprocess.TimeoutExpired:
        log("recitation: tilawa scan timed out")
        return None
    except Exception as exc:  # noqa: BLE001 — never break the post-live pipeline
        log(f"recitation: tilawa scan error ({exc})")
        return None
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


def _overlapping_text(start: float, end: float, segments: list[dict]) -> str:
    """Transcript text overlapping `[start, end]`, or `""` when no segment matches."""
    if not segments:
        return ""
    parts: list[str] = []
    for seg in segments:
        s0, s1 = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
        if s1 < start or s0 > end:
            continue
        span = max(1e-6, s1 - s0)
        overlap = min(s1, end) - max(s0, start)
        mid = (s0 + s1) / 2.0
        contains_run = s0 <= start and end <= s1
        if contains_run or (start <= mid <= end) or (overlap / span >= 0.3):
            text = str(seg.get("text") or "").strip()
            if text:
                parts.append(text)
    return " ".join(parts)


def to_matches(
    runs: list[dict],
    verses: list[dict],
    segments: list[dict] | None = None,
) -> list[dict]:
    """Convert smoothed Tilawa runs into dicts with the same shape as `verses.to_dicts`.

    Start correction: Tilawa locks the first ayah of a surah or rak'ah 5–15 s late, so when a run
    begins a new surah or follows a gap > 8 s, move its start back to the transcript segment's start
    only when its normalized text begins with this verse (at most 15 s earlier, and not before the
    previous run). An invocation or a preceding ayah therefore keeps its own boundary.
    """
    by_key = {(int(v["surah"]), int(v["ayah"])): v for v in verses}
    segs = sorted(segments or [], key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0))))
    ordered = sorted(runs, key=lambda r: (float(r["start"]), float(r["end"])))

    matches: list[dict] = []
    prev_surah: int | None = None
    prev_end: float | None = None

    for run in ordered:
        surah = int(run["surah"])
        ayah = int(run["ayah"])
        v = by_key.get((surah, ayah))
        if v is None:
            continue
        start = float(run["start"])
        end = max(start, float(run["end"]))

        new_surah = prev_surah is None or surah != prev_surah
        after_gap = prev_end is not None and (start - prev_end) > START_CORRECTION_GAP_S
        if (new_surah or after_gap) and segs:
            for seg in segs:
                s0, s1 = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
                if s0 <= start <= s1:
                    verse_words = str(v.get("norm") or normalize(v.get("text") or "")).split()
                    heard_words = normalize(str(seg.get("text") or "")).split()
                    prefix_len = min(3, len(verse_words), len(heard_words))
                    begins_with_verse = bool(prefix_len >= 2 and heard_words[:prefix_len] == verse_words[:prefix_len])
                    if (
                        begins_with_verse
                        and 0.0 < (start - s0) <= START_CORRECTION_MAX_S
                        and (prev_end is None or s0 >= prev_end)
                    ):
                        start = s0
                    break

        heard = _overlapping_text(start, end, segs)
        conf = float(run.get("confidence", 0.0))
        matches.append(
            {
                "surah": surah,
                "ayah": ayah,
                "surah_name": v["surah_name"],
                "score": round(conf * 100.0, 2),
                "start": round(start, 2),
                "end": round(end, 2),
                "heard": heard,
                "verse_text": v["text"],
                "verse_fr": v["fr"],
                "coverage": 1.0,
                "ref": f"{surah}:{ayah}",
                "confidence": "sûr",
                "candidates": [],
                "via": "recitation",
            }
        )
        prev_surah = surah
        prev_end = end

    return matches


def _overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    if a0 == a1 or b0 == b1:
        return a0 <= b1 and b0 <= a1
    return a0 < b1 and b0 < a1


def merge(whisper_matches: list[dict], recited: list[dict]) -> list[dict]:
    """Recitation runs own their time range; remove Whisper references they overlap."""
    if not recited:
        return sorted(whisper_matches, key=lambda m: (float(m["start"]), float(m["end"])))

    def replaced(whisper: dict) -> bool:
        w0, w1 = float(whisper["start"]), float(whisper["end"])
        for rec in recited:
            r0, r1 = float(rec["start"]), float(rec["end"])
            if _overlaps(w0, w1, r0, r1):
                return True
        return False

    def following_basmala_surah(whisper: dict) -> dict | None:
        ref = str(whisper.get("ref") or f"{whisper.get('surah')}:{whisper.get('ayah')}")
        if ref != "1:1":
            return None
        end = float(whisper["end"])
        following = min(
            (m for m in recited if float(m["start"]) >= end),
            key=lambda m: float(m["start"]),
            default=None,
        )
        if following and int(following.get("surah") or 0) not in (1, 9) and float(following["start"]) - end <= 20.0:
            return following
        return None

    kept = []
    out_recited = [dict(m) for m in recited]
    for whisper in whisper_matches:
        following = following_basmala_surah(whisper)
        if following:
            target = next(
                (
                    m
                    for m in out_recited
                    if m.get("ref") == following.get("ref") and float(m["start"]) == float(following["start"])
                ),
                None,
            )
            if target:
                target["clip_start"] = min(float(target.get("clip_start", whisper["start"])), float(whisper["start"]))
            continue
        if not replaced(whisper):
            kept.append(whisper)
    return sorted(kept + out_recited, key=lambda m: (float(m["start"]), float(m["end"])))
