"""The vertical crop follows the speaker: synthetic positions only, no real picture."""

import re
import subprocess

import numpy as np
import pytest

from sada.pipeline import binaries, clips, follow
from sada.pipeline.follow import Face, camera, expression, main_face, position, simplify

CROP_W = 0.27  # 9:16 in a 16:9 picture, without the bottom banner


def speaker(x, h=0.27):
    return Face(x, 0.35, h / 2, h)


def steps(path):
    return np.abs(np.diff(path))


def test_the_main_face_is_the_large_steady_one():
    frames = [[Face(0.1, 0.8, 0.03, 0.06), speaker(0.5 + i / 1000), Face(0.8, 0.5, 0.06, 0.12)] for i in range(20)]
    assert main_face(frames) == [pytest.approx(0.5 + i / 1000) for i in range(20)]


def test_room_faces_and_single_detections_do_not_count():
    frames = [[Face(0.1, 0.8, 0.03, 0.08)] for _ in range(20)]
    frames[7] = [speaker(0.8)]
    assert main_face(frames) == [None] * 20


def test_a_passer_by_does_not_take_the_camera():
    frames = [[speaker(0.5)] + ([speaker(0.9, 0.3)] if 10 <= i < 16 else []) for i in range(60)]
    assert main_face(frames) == [0.5] * 60


def test_the_speaker_is_found_again_but_not_replaced_by_a_small_face():
    frames = [[speaker(0.4)]] * 20 + [[Face(0.8, 0.5, 0.06, 0.12)]] * 20 + [[speaker(0.7)]] * 15
    assert main_face(frames) == [0.4] * 20 + [None] * 20 + [0.7] * 15


def test_small_moves_and_noise_leave_the_camera_still():
    noise = np.random.default_rng(1).uniform(-0.1, 0.1, 100) * CROP_W
    path = camera([0.5 + n for n in noise], CROP_W, start=0.5)
    assert np.ptp(path) < 0.05 * CROP_W


def test_the_camera_follows_a_move_calmly():
    path = camera([0.4] * 25 + [0.65] * 50, CROP_W, start=0.4)
    assert path[0] == pytest.approx(0.4, abs=0.01)
    assert abs(path[-1] - 0.65) <= (follow.DEAD_ZONE + 0.01) * CROP_W
    assert steps(path).max() <= follow.MAX_SPEED * CROP_W / follow.FPS + 1e-9
    assert (np.diff(path) >= -1e-9).all()  # never back and forth


def test_without_a_face_the_camera_holds_then_moves_without_a_jump():
    path = camera([0.6] * 30 + [None] * 40 + [0.3] * 40, CROP_W, start=0.6)
    assert path[35:55] == pytest.approx([0.6] * 20, abs=0.02)
    assert steps(path).max() <= follow.MAX_SPEED * CROP_W / follow.FPS + 1e-9
    assert abs(path[-1] - 0.3) <= (follow.DEAD_ZONE + 0.01) * CROP_W


def test_the_given_x_is_the_start_and_the_fallback():
    assert camera([None] * 10, CROP_W, start=0.7) == pytest.approx([0.7] * 10)
    assert camera([0.4] * 60, CROP_W, start=0.6)[0] == pytest.approx(0.6, abs=0.02)
    assert camera([0.4] * 60, CROP_W)[0] == pytest.approx(0.4)


def test_the_crop_stays_in_the_picture():
    path = camera([0.02] * 40 + [0.98] * 60, CROP_W)
    assert min(path) >= CROP_W / 2 - 1e-9 and max(path) <= 1 - CROP_W / 2 + 1e-9


def test_simplify_stays_close():
    path = [(i / 5, 0.5 + 0.1 * np.sin(i / 9)) for i in range(300)]
    short = simplify(path, 0.001)
    assert len(short) < 150
    assert max(abs(position(short, t) - x) for t, x in path) <= 0.001 + 1e-9


def test_pictures_without_a_face_give_no_path():
    images = [np.zeros((308, 640, 3), np.uint8)] * 10
    assert follow.crop_path(images, lambda _image: []) is None
    found = follow.crop_path(images, lambda _image: [(300, 60, 40, 80, 0.9)])
    assert found and position(found, 1) == pytest.approx(0.5)


def test_the_fixed_crop_is_unchanged():
    fixed = clips.crop_filter({"x": 0.53, "bottom": 0.145})
    assert "iw*0.5300-ow/2" in fixed and "ih*0.8550" in fixed and "if(" not in fixed


def test_follow_0_and_failures_keep_the_fixed_crop(monkeypatch):
    def broken(*_a):
        raise RuntimeError("no detector")

    logs = []
    monkeypatch.setattr(follow, "follow", broken)
    assert clips.speaker_path("x.mp4", 0, 5, {"follow": 0.0}, logs.append) is None and not logs
    assert clips.speaker_path("x.mp4", 0, 5, None, logs.append) is None and len(logs) == 1


def test_expression_depth_is_small():
    text = expression([(i / 5, (i % 7) / 7) for i in range(1000)])
    depth = top = 0
    for c in re.findall(r"[()]", text):
        depth += 1 if c == "(" else -1
        top = max(top, depth)
    assert depth == 0 and top < 20


@pytest.mark.skipif(not binaries.find_ffmpeg(), reason="ffmpeg missing")
def test_ffmpeg_keeps_a_moving_mark_in_the_centre(tmp_path):
    """A white bar moves over a black picture, with a white banner at the bottom that must stay out."""
    fps, n, w, h = 10, 60, 640, 360
    path = [(i / 5, 0.3 + 0.4 * i / 30) for i in range(31)]
    raw = np.zeros((n, h, w), np.uint8)
    for i in range(n):
        x = round(position(path, i / fps) * w)
        raw[i, :, x - 5 : x + 5] = 255
    raw[:, 312:] = 255
    out = subprocess.run(
        [binaries.ffmpeg(), "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}"]
        + ["-r", str(fps), "-i", "-", "-vf", f"format=yuv420p,{clips.crop_filter({'bottom': 0.145}, path)}"]
        + ["-f", "rawvideo", "-pix_fmt", "gray", "-"],
        input=raw.tobytes(),
        capture_output=True,
        check=True,
    ).stdout
    got = np.frombuffer(out, np.uint8).reshape(-1, clips.H, clips.W)
    assert len(got) == n
    for frame in got[::10]:
        assert np.flatnonzero(frame[900] > 128).mean() == pytest.approx(clips.W / 2, abs=15)
        assert (frame[-1] > 128).mean() < 0.1  # no banner
