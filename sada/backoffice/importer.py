"""Import of the pipeline runs: data/state/<run>/sessions.json + data/output/<run>/session*/ -> khutbas + clips.

Idempotent: a khutba is identified by (mosque, run, session) and a clip by (khutba, number); re-running
the import overwrites neither validation decisions nor corrections. Janaza sessions (excluded from the pipeline)
are never imported. Tarawih replays are registered separately (`import_tarawih`) and enriched with their
recitation, notes, and clips when the post-live pipeline finishes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from sqlalchemy import select, update

from .. import runs, session_media
from ..events import kind_label
from ..i18n import _
from ..pipeline import notes
from ..pipeline import verses as verses_mod
from ..pipeline.output import SessionOutput
from . import db, orm, search
from .models import Clip, Khutba


def _theme(path: Path) -> str:
    return notes.theme_from_markdown(path.read_text(encoding="utf-8")) if path.exists() else ""


def _ffmpeg() -> str | None:
    """ffmpeg from PATH, otherwise the copy shipped next to the app (tools/bin) by the all-in-one install."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    # A user service does not inherit the login PATH: also look in the usual user folder.
    for bin_ in (Path(__file__).resolve().parents[2] / "tools" / "bin", Path.home() / ".local" / "bin"):
        for name in ("ffmpeg.exe", "ffmpeg"):
            if (bin_ / name).exists():
                return str(bin_ / name)
    return None


def _extract_video(rec: str | None, start: float | None, end: float | None, out: Path, log) -> str | None:
    """Extracts the session from the live recording (stream copy, no re-encoding) into an MP4 playable on a phone."""
    if out.exists() and out.stat().st_size > 0:
        return str(out)
    ffmpeg = _ffmpeg()
    if not rec or start is None or not Path(rec).exists() or not ffmpeg:
        log(_("video extraction impossible ({recording}): ffmpeg or recording missing", recording=rec))
        return None
    dur = (end - start) if end is not None else None
    if dur is not None and dur <= 0:
        log(_("video extraction impossible ({recording}): empty duration", recording=rec))
        return None
    tmp = out.with_name(f".{out.stem}.{os.getpid()}.{threading.get_ident()}.tmp{out.suffix}")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}", "-i", rec]
    cmd += (["-t", f"{dur:.2f}"] if dur is not None else []) + [
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    try:
        subprocess.run(cmd, check=True, timeout=max(600, int((dur or 0) * 0.5)), capture_output=True)
        tmp.replace(out)
        log(_("session video -> {path}", path=out))
        return str(out)
    except Exception as e:  # noqa: BLE001
        log(_("video extraction impossible ({recording}): {error}", recording=rec, error=e))
        return None
    finally:
        tmp.unlink(missing_ok=True)


def khutba_label(session: dict) -> str:
    """Readable label of a session: "Dars — title · session 7", otherwise "Session 1 — 12 h 30"."""
    kind = session.get("kind") or "khutba"
    title = (session.get("title") or "").strip()
    if kind != "khutba" and title:
        label = f"{kind_label(kind)} — {title}"
        if session.get("session_no"):
            label += f" · séance {session['session_no']}"
        return label
    planned = session.get("planned") or ""
    return f"Session {int(session.get('index', 0)) + 1}" + (f" — {planned.replace(':', ' h ')}" if planned else "")


def import_run(conn, mosque: dict, run_id: str, extract_video: bool = True, log=print) -> dict:
    dirs = db.mosque_dirs(mosque)
    out = dirs["output"] / run_id
    if not runs.RUN_RE.match(run_id) or not out.is_dir():
        raise FileNotFoundError(_("run not found: {path}", path=out))
    sj = dirs["state"] / run_id / runs.SESSIONS
    data = runs.load(sj) if sj.exists() else {}
    recs = {s["index"]: s for s in data.get("sessions", [])}
    date = runs.run_date(run_id)
    res = {"run": run_id, "khutbas_new": 0, "clips_new": 0, "skipped": []}
    for sdir in sorted(out.glob("session*")):
        idx = runs.session_index(sdir.name)
        o = SessionOutput(sdir)
        if idx is None or not o.is_transcribed():
            continue
        s = recs.get(idx, {})
        if not runs.produces_content(s):
            res["skipped"].append(sdir.name)
            continue
        # Same output folder already held by another mosque: importing would let the two overwrite each
        # other (files, search index). Leave it alone and say so.
        if conn.scalar(
            select(Khutba.id).where(Khutba.output_dir == str(sdir), Khutba.mosque_id != mosque["id"]).limit(1)
        ):
            log(_("{run} {session}: folder shared with another mosque, not imported", run=run_id, session=sdir.name))
            res["skipped"].append(sdir.name)
            continue
        # the recording(s) as the pipeline read them: one assembled file when the session spans several
        media = session_media.session_media(data, s, sdir)
        rec_path, start, end = media.live, media.start, media.end
        tr = o.read(o.transcript, {})
        verses = o.read(o.verses, [])
        duration = (end - start) if (start is not None and end is not None) else tr.get("duration")
        planned = s.get("planned") or ""
        n_verses = len(verses_mod.for_display(verses))
        k = orm.first(conn, Khutba, mosque_id=mosque["id"], run_id=run_id, session_index=idx)
        if not k:
            label = khutba_label(dict(s, index=idx))
            kind = s.get("kind") or "khutba"
            cur = Khutba(
                mosque_id=mosque["id"],
                run_id=run_id,
                session_index=idx,
                label=label,
                planned=planned,
                date=date,
                start_clock=s.get("start_clock"),
                end_clock=s.get("end_clock"),
                duration_s=duration,
                imam_id=mosque.get("default_imam_id"),
                speaker=(s.get("speaker") or "").strip(),
                theme=_theme(o.notes),
                output_dir=str(sdir),
                recording=rec_path,
                start_pos=start,
                end_pos=end,
                verses_count=n_verses,
                kind=kind,
                title=s.get("title") or "",
                series=s.get("series") or "",
                session_no=s.get("session_no"),
                imported_at=db.now_iso(),
            )
            conn.add(cur)
            conn.flush()
            k = orm.first(conn, Khutba, id=cur.id)
            res["khutbas_new"] += 1
            db.audit(
                conn,
                mosque["id"],
                None,
                "import.khutba",
                "khutba",
                k["id"],
                run=run_id,
                session=runs.session_number(idx),
            )
        else:
            derived = {}
            if k["verses_count"] != n_verses:  # derived field: refreshed (no human data touched)
                derived["verses_count"] = n_verses
            if k["output_dir"] != str(sdir):  # tarawih replays are first registered before pipeline output exists
                derived["output_dir"] = str(sdir)
            if (s.get("kind") or "khutba") == "tarawih" and not k["theme"]:
                summary = _theme(o.notes)
                if summary:
                    derived["theme"] = summary
            if derived:
                conn.execute(update(Khutba).where(Khutba.id == k["id"]).values(**derived))
                orm.done(conn)
                k = orm.first(conn, Khutba, id=k["id"])
            # La nature (khutba / dars / conférence) vient de sessions.json : une séance importée avant
            # que l'orchestrateur la renseigne, ou avant la colonne, resterait sinon « khutba » et
            # apparaîtrait dans la mauvaise liste. Le libellé n'est recalculé que s'il était automatique.
            kind = s.get("kind") or "khutba"
            if (k["kind"] or "khutba") != kind:
                ancien = khutba_label(dict(s, index=idx, kind=k["kind"] or "khutba", title=k["title"] or ""))
                label = khutba_label(dict(s, index=idx)) if k["label"] == ancien else k["label"]
                conn.execute(
                    update(Khutba)
                    .where(Khutba.id == k["id"])
                    .values(
                        kind=kind,
                        title=k["title"] or s.get("title") or "",
                        series=k["series"] or s.get("series") or "",
                        session_no=k["session_no"] if k["session_no"] is not None else s.get("session_no"),
                        label=label,
                    )
                )
                k = orm.first(conn, Khutba, id=k["id"])
        if extract_video and not (k["video_path"] and Path(k["video_path"]).exists()):
            v = _extract_video(rec_path, start, end, o.video, log)
            if v:
                conn.execute(update(Khutba).where(Khutba.id == k["id"]).values(video_path=v))
        for c in o.manifest_entries():
            ci = c["idx"]
            if orm.first(conn, Clip, khutba_id=k["id"], idx=ci):
                continue
            t = db.now_iso()
            cur = Clip(
                mosque_id=mosque["id"],
                khutba_id=k["id"],
                idx=ci,
                kind=c["kind"],
                why=c["why"],
                title=c.get("title") or "",
                start=c["start"],
                end=c["end"],
                file_path=str(o.clips / c["file"]),
                video_source=c["video_source"],
                source_offset=c["source_offset"],
                crop=json.dumps(c["crop"]) if c.get("crop") else None,
                created_at=t,
                updated_at=t,
            )
            conn.add(cur)
            conn.flush()
            res["clips_new"] += 1
            db.audit(conn, mosque["id"], None, "import.clip", "clip", cur.id, file=c["file"])
        orm.done(conn)  # the import is kept even if the index below fails
        try:
            if k and search.index_sermon(conn, k, o):
                orm.done(conn)
        except Exception as e:  # noqa: BLE001 — an index failure must not block the import
            conn.rollback()
            log(_("{run} {session}: search index failed: {error}", run=run_id, session=sdir.name, error=e))
    return res


def _slate_video(rec: str | None, start: float | None, end: float | None, slate: bytes, out: Path, log) -> str | None:
    """MP4 of an audio-only night: the fixed slate as the picture, the recording's sound only.
    The camera was hidden on air, it stays hidden in the replay (its picture is never read)."""
    if out.exists() and out.stat().st_size > 0:
        return str(out)
    ffmpeg = _ffmpeg()
    if not rec or start is None or not Path(rec).exists() or not ffmpeg:
        log(_("video extraction impossible ({recording}): ffmpeg or recording missing", recording=rec))
        return None
    dur = (end - start) if end is not None else None
    if dur is not None and dur <= 0:
        log(_("video extraction impossible ({recording}): empty duration", recording=rec))
        return None
    tag = f"{os.getpid()}.{threading.get_ident()}"
    png = out.with_name(f".{out.stem}.{tag}.tmp.png")
    tmp = out.with_name(f".{out.stem}.{tag}.tmp{out.suffix}")
    try:
        png.write_bytes(slate)
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "1", "-i", str(png)]
        cmd += ["-ss", f"{start:.2f}", "-i", rec] + (["-t", f"{dur:.2f}"] if dur is not None else [])
        cmd += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p"]
        cmd += ["-r", "1", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(tmp)]
        subprocess.run(cmd, check=True, timeout=max(600, int((dur or 0) * 0.5)), capture_output=True)
        tmp.replace(out)
        log(_("session video -> {path}", path=out))
        return str(out)
    except Exception as e:  # noqa: BLE001
        log(_("video extraction impossible ({recording}): {error}", recording=rec, error=e))
        return None
    finally:
        tmp.unlink(missing_ok=True)
        png.unlink(missing_ok=True)


def reciter_chapters(s: dict, media: session_media.Media | None = None) -> dict:
    """Reciters of a night and, when the control room switched them, the segments (offsets in s
    from the start of the night). No switch: the reciters only, nothing is guessed.

    `media`: the night as the back office reads it. A mark made after the night went on in another recording
    carries that recording's number and the raw position; on the assembled recording it is the sum of the durations
    of the files before it and the position in its own file (`Media.position`)."""
    start = media.start if media is not None else s.get("start_pos")
    stop = media.end if media is not None else s.get("end_pos")
    end = round(stop - start, 1) if start is not None and stop is not None else None
    marks = []
    for m in s.get("reciter_marks") or []:
        if not m.get("name"):
            continue
        at = m.get("at")
        if at is None and media is not None and start is not None and m.get("recording") is not None:
            first = s.get("recording") or 0
            placed = media.position(int(m["recording"]) - first, float(m.get("pos") or 0.0))
            at = round(max(placed - start, 0.0), 1) if placed is not None else None
        if at is not None:
            marks.append({"at": at, "name": m["name"]})
    segments = []
    for i, m in enumerate(marks):
        until = marks[i + 1]["at"] if i + 1 < len(marks) else end
        segments.append({"name": m["name"], "start": m["at"], "end": until})
    return {"reciters": list(s.get("reciters") or []), "segments": segments}


def import_tarawih(conn, mosque: dict, run_id: str, extract_video: bool = True, slate=None, log=print) -> int:
    """Each finished tarawih night of a run becomes its own entry (kind `tarawih`, night number,
    reciters, chapters), playable over its slate. Its transcript, recitation, and clips are attached when
    the post-live pipeline has produced them. An audio-only night is replayed over the fixed slate
    (`slate`: PNG bytes or a function returning them).
    Returns the number of new entries."""
    dirs = db.mosque_dirs(mosque)
    sj = dirs["state"] / run_id / runs.SESSIONS
    if not runs.RUN_RE.match(run_id) or not sj.exists():
        return 0
    data = runs.load(sj)
    new = 0
    for s in data.get("sessions", []):
        if s.get("kind") != "tarawih" or not runs.is_done(s) or s.get("start_pos") is None:
            continue
        idx = s["index"]
        sdir = dirs["output"] / run_id / f"tarawih{runs.session_number(idx)}"
        k = orm.first(conn, Khutba, mosque_id=mosque["id"], run_id=run_id, session_index=idx)
        has_video = bool(k and k["video_path"] and Path(k["video_path"]).exists())
        # A night on several recordings (signal lost then back, encoder relaunched) is assembled into one file, once:
        # when its entry is created, when its video still has to be made, or when it was imported cut at the first
        # recording (before this existed). Afterwards the sidecar answers, nothing is done at each look.
        repair = k is not None and session_media.needs_assembly(data, s, sdir)
        media = session_media.session_media(
            data, s, sdir, build=k is None or repair or (extract_video and not has_video), clean=False
        )
        rec_path, start, end = media.live, media.start, media.end
        chapters = reciter_chapters(s, media)
        if k is not None and rec_path != k["recording"] and media.offsets:
            # imported cut at the first recording: the entry is completed and its short video made again
            conn.execute(
                update(Khutba)
                .where(Khutba.id == k["id"])
                .values(
                    recording=rec_path,
                    start_pos=start,
                    end_pos=end,
                    duration_s=(end - start) if end is not None and start is not None else None,
                    speaker=", ".join(chapters["reciters"]),
                    chapters=json.dumps(chapters, ensure_ascii=False),
                    video_path=None,
                )
            )
            if k["video_path"]:
                Path(k["video_path"]).unlink(missing_ok=True)
            k = orm.first(conn, Khutba, id=k["id"])
        if not k:
            sdir.mkdir(parents=True, exist_ok=True)
            night = s.get("night")
            name = (s.get("title") or "").strip() or "Tarawih"  # "Qiyam" for the prayer at a fixed hour
            cur = Khutba(
                mosque_id=mosque["id"],
                run_id=run_id,
                session_index=idx,
                label=f"{name} · {_('night {n}', n=night)}" if night else name,
                planned=s.get("planned") or "",
                # a qiyam after midnight belongs to the night that began the evening before, not to the day it is on
                date=s.get("night_date") or runs.run_date(run_id),
                start_clock=s.get("start_clock"),
                end_clock=s.get("end_clock"),
                duration_s=(end - start) if end is not None else None,
                speaker=", ".join(chapters["reciters"]),
                output_dir=str(sdir),
                recording=rec_path,
                start_pos=start,
                end_pos=end,
                kind="tarawih",
                title=name,
                series=s.get("mode") or "audio",
                session_no=night,
                chapters=json.dumps(chapters, ensure_ascii=False),
                imported_at=db.now_iso(),
            )
            conn.add(cur)
            conn.flush()
            k = orm.first(conn, Khutba, id=cur.id)
            new += 1
            db.audit(conn, mosque["id"], None, "import.tarawih", "khutba", k["id"], run=run_id, night=night)
        if extract_video and not (k["video_path"] and Path(k["video_path"]).exists()):
            target = Path(k["output_dir"]) / "video.mp4"
            if (s.get("mode") or "audio") == "video":
                v = _extract_video(rec_path, start, end, target, log)
            else:
                v = _slate_video(rec_path, start, end, slate() if callable(slate) else slate or b"", target, log)
            if v:
                conn.execute(update(Khutba).where(Khutba.id == k["id"]).values(video_path=v))
        orm.done(conn)
    return new


def scan(conn, mosque: dict, extract_video: bool = True, log=print) -> list[dict]:
    """Imports every run present in the mosque's output folder (and the tarawih nights of every run)."""
    out = db.mosque_dirs(mosque)["output"]
    results = []
    state = db.mosque_dirs(mosque)["state"]
    for d in sorted(state.glob("*")) if state.is_dir() else []:
        if d.is_dir() and runs.RUN_RE.match(d.name):
            try:
                import_tarawih(conn, mosque, d.name, extract_video, slate=lambda: _tarawih_slate(conn, mosque), log=log)
            except Exception as e:  # noqa: BLE001
                log(_("import {run}: {error}", run=d.name, error=e))
    for d in sorted(out.glob("*")) if out.is_dir() else []:
        if (
            d.is_dir()
            and runs.RUN_RE.match(d.name)
            and any(SessionOutput(x).is_transcribed() for x in d.glob("session*"))
        ):
            try:
                results.append(import_run(conn, mosque, d.name, extract_video, log))
            except Exception as e:  # noqa: BLE001
                log(_("import {run}: {error}", run=d.name, error=e))
    return results


def _tarawih_slate(conn, mosque: dict) -> bytes:
    """The mosque's tarawih slate, as drawn on air (without a reciter's name: several recite)."""
    from . import screens

    return screens.preview(mosque, screens.saved(conn, mosque["id"]), "tarawih", conn=conn)
