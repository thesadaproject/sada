"""The orchestrator relays the stream, it never composes it (docs/decisions/0001-the-studio-composes.md).

This was undone several times. If one of these tests is in your way, the answer is not to change it: put the visual
element in Sada Studio, or ask the maintainer.
"""

import ast
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_setup_mode import make

from sada import encoder as enc_mod
from sada import orchestrator, studio_link
from sada.config import Config
from sada.encoder import STUCK_GRACE_S, Encoder

SADA = Path(orchestrator.__file__).parent
ENGINE = ("encoder.py", "orchestrator.py", "orchestrator_plan.py", "orchestrator_setup.py")


def _cmd(tmp_path, **kw):
    enc = Encoder(Config(width=320, height=180, fps=10, **kw), tmp_path, log=lambda _m: None)
    return enc.ffmpeg_cmd(str(tmp_path / "r.mkv"), str(tmp_path / "c.mkv"))


def test_ffmpeg_reads_the_source_and_nothing_else(tmp_path):
    cmd = _cmd(tmp_path)
    assert cmd.count("-i") == 1
    assert "-filter_complex" not in cmd
    filters = " ".join(cmd[i + 1] for i, a in enumerate(cmd) if a in ("-vf", "-af"))
    for forbidden in ("overlay", "zmq", "volume", "drawtext", "blend", "movie", "colorchannelmixer"):
        assert forbidden not in filters


def test_the_engine_has_no_drawing_code():
    for name in ENGINE:
        tree = ast.parse((SADA / name).read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom | ast.Import) for a in n.names}
        assert not imported & {"SceneRenderer", "render_custom_scene", "gabarit_antenne", "transitions", "zmq"}, name
    assert not any(hasattr(Encoder, m) for m in ("show", "show_image", "set_overlay", "mic"))


@pytest.mark.parametrize("publisher", ["device", "obs", "regie", "unknown", None])
def test_scenes_overlays_and_mute_are_state_only(monkeypatch, publisher):
    """Whoever publishes: the state is there for the Studio to draw, the encoder is given nothing."""
    o = make(monkeypatch)
    o._follow_publisher(studio_link.Announcement.parse({"publisher": publisher}))
    o.manual("start")
    o.manual("scene", "priere")
    o.set_overlay("banner", {"visible": True, "title": "Soirée"})
    o.set_mute(True)
    st = o.status()
    assert st["compositing"] == "studio"
    assert st["scene"] == "priere" and st["overlays"]["banner"]["visible"] and st["mic_muted"] and not st["mic"]


def test_only_a_named_publisher_changes_who_feeds_the_relay(monkeypatch):
    o = make(monkeypatch)
    assert o.studio_feeds is False
    for publisher, expected in [("device", True), (None, True), ("unknown", True), ("obs", False), ("device", True)]:
        o._follow_publisher(studio_link.Announcement.parse({"publisher": publisher}))
        assert o.studio_feeds is expected
    o._follow_publisher(None)  # back office silent
    assert o.studio_feeds is True


def test_an_output_that_no_longer_advances_is_started_again(tmp_path, monkeypatch):
    class Proc:
        killed = False

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True

    now = [1000.0]
    monkeypatch.setattr(enc_mod.time, "monotonic", lambda: now[0])
    enc = Encoder(Config(), tmp_path, log=lambda _m: None)
    enc.proc, enc.wanted, enc._opened = Proc(), True, True
    enc.proc.stdout = ["out_time_us=1000000\n"]
    enc._read_progress(enc.proc)
    now[0] += STUCK_GRACE_S - 1
    enc._tick()
    assert not enc.proc.killed
    enc.proc.stdout = ["out_time_us=1000000\n"]  # ffmpeg talks, its output does not move
    enc._read_progress(enc.proc)
    now[0] += 2
    enc._tick()
    assert enc.proc.killed


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_the_picture_changes_size_and_the_live_goes_on(tmp_path):
    """WebRTC adapts to the network: the Studio's picture changes size during the live, odd sizes included."""
    parts = []
    for i, size in enumerate(("320x180", "214x120", "160x90")):
        part = tmp_path / f"{i}.ts"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s={size}:r=10", "-f", "lavfi", "-i", "sine",
             "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(part)],
            check=True,
        )  # fmt: skip
        parts.append(part.read_bytes())
    src = tmp_path / "src.ts"
    src.write_bytes(b"".join(parts))
    cmd = _cmd(tmp_path, camera_url=str(src), rtmp_urls=[], preview_url="")
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=codec_type,width,height,nb_read_packets",
         "-of", "json", str(tmp_path / "r.mkv")],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    streams = {s["codec_type"]: s for s in json.loads(probe.stdout)["streams"]}
    assert (streams["video"]["width"], streams["video"]["height"]) == (320, 180)
    assert int(streams["video"]["nb_read_packets"]) >= 50  # 6 s at 10 fps
    assert int(streams["audio"]["nb_read_packets"]) >= 250  # 6 s of sound: never silent after a change


def test_a_fresh_ffmpeg_that_still_says_zero_is_left_alone(tmp_path):
    enc = Encoder(Config(), tmp_path, log=lambda _m: None)
    killed = []
    enc.proc = type("P", (), {"poll": lambda _s: None, "kill": lambda _s: killed.append(1)})()
    enc.proc.stdout = ["out_time_us=0\n"]
    enc.wanted, enc._spawned_at = True, enc_mod.time.monotonic()
    enc._read_progress(enc.proc)
    enc._tick()
    assert enc._opened and not killed
