"""The words kept during the live, and the transcript the pipeline makes of them."""

from __future__ import annotations

import json
import wave

import numpy as np
import pytest

from sada.captions import draft as live
from sada.captions import supervisor
from sada.captions.asr import Heard, words_of
from sada.captions.meaning import Caption
from sada.pipeline import live_draft
from sada.session_media import Media

RATE = 16000


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def kept(tmp_path, now=1000.0, monotonic=50.0):
    return live.Draft(str(tmp_path / live.FILE), clock=lambda: now, monotonic=lambda: monotonic)


# ------------------------------------------------------------------ written during the live


def test_an_utterance_is_placed_in_the_recording_being_written(tmp_path):
    d = kept(tmp_path)
    d.add(Heard("كلام", "ar"), 40, 45, [], False, "local")  # nothing known of the recording yet: not kept
    d.place(0, 980.0)
    d.add(Heard("كلام", "ar", model="m"), 40, 45, [Caption("Parole", "verse", "1:1")], False, "local")
    d.place(1, 996.0)  # the encoder was started again
    d.add(Heard("Paroles", "fr", -0.3), 47, 49, [], True, "local")
    d.add(Heard("قديم", "ar"), 42, 44, [], False, "gladia")  # said before the new recording: still in the old one
    a, b, c = lines(tmp_path / live.FILE)
    assert (a["recording"], a["start"], a["end"], a["model"]) == (0, 10, 15, "m")
    assert a["captions"] == [{"text": "Parole", "kind": "verse", "ref": "1:1"}] and a["confidence"] is None
    assert (b["recording"], b["start"], b["confidence"], b["doubt"]) == (1, 1, -0.3, True)
    assert (c["recording"], c["start"], c["engine"]) == (0, 12, "gladia")


def test_a_disk_that_refuses_never_costs_a_caption_nor_says_a_word(tmp_path, caplog):
    d = live.Draft(str(tmp_path / "absent" / live.FILE), clock=lambda: 1000.0, monotonic=lambda: 50.0)
    d.place(0, 980.0)
    for _n in range(3):
        d.add(Heard("كلام سري", "ar"), 40, 45, [], False, "local")
    assert len(caplog.records) == 1 and "سري" not in caplog.text
    (tmp_path / "absent").mkdir()
    d.add(Heard("كلام", "ar"), 40, 45, [], False, "local")
    assert len(lines(d.path)) == 1


def test_words_of_a_ctc_model():
    assert words_of([" يا", " رب", "نا"], [0.5, 1.0, 1.2], 3.0) == (("يا", 0.5, 0.75), ("ربنا", 1.0, 1.45))


def test_the_process_is_told_which_recording_is_being_written(monkeypatch):
    told = []
    monkeypatch.setattr(supervisor, "tell", lambda _p, line: told.append(line))
    monkeypatch.setattr(supervisor.time, "time", lambda: now[0])
    now, configs = [1000.0], []

    class Process:
        returncode = None

        def poll(self):
            return None

    s = supervisor.Supervisor(
        "http://x", 0, lambda: "rtsp://cam", ask=lambda: {"enabled": True}, models_ready=lambda: True,
        start_process=lambda c: configs.append(c) or Process(), clock=lambda: now[0], draft=lambda: "/run/captions.jsonl",
    )  # fmt: skip
    for position in ((0, 20.0), (0, 20.6), (0, 21.0), (1, 0.5)):
        s.follow(True, False, position=position)
        s.look()
        now[0] += 1
    assert configs[0]["draft"] == "/run/captions.jsonl" and "run" in told
    assert [line for line in told if line.startswith("at")] == ["at 0 980.000", "at 1 1002.500"]


# ------------------------------------------------------------------ read by the pipeline


def test_a_draft_follows_the_recordings_of_the_session(tmp_path):
    said = [
        {"recording": 0, "start": 90, "end": 95, "text": "before the session"},
        {"recording": 0, "start": 110, "end": 115, "text": "a"},
        {"recording": 1, "start": 5, "end": 9, "text": "b"},
        {"recording": 2, "start": 5, "end": 9, "text": "another session"},
    ]
    text = "\n".join(json.dumps(u) for u in said) + '\n{"recording": 0, "sta'  # cut short by a crash
    (tmp_path / live.FILE).write_text(text, encoding="utf-8")
    data = {"recordings": ["0.mkv", "1.mkv", "2.mkv"]}
    s = {"recording": 0, "end_recording": 1}
    joined = Media("all.mkv", None, 100.0, 330.0, (0.0, 300.0))
    assert [(u["text"], u["start"]) for u in live_draft.load(tmp_path, data, s, joined)] == [("a", 10), ("b", 205)]
    first_only = Media("0.mkv", None, 100.0, 330.0)  # the recordings could not be joined
    assert [u["text"] for u in live_draft.load(tmp_path, data, s, first_only)] == ["a"]
    assert live_draft.load(tmp_path / "none", data, s, joined) == []


@pytest.fixture
def session(tmp_path, monkeypatch):
    """60 s of sound: six utterances of 8 s between 2 s of silence, and the draft the live made of them, 1.5 s late."""
    rng = np.random.default_rng(1)
    audio = np.zeros(60 * RATE, np.int16)
    said = []
    for n in range(6):
        a = n * 10 + 1
        loud = np.repeat(rng.uniform(300, 9000, 80), RATE // 10)
        audio[a * RATE : (a + 8) * RATE] = (rng.standard_normal(8 * RATE) * loud).clip(-32000, 32000).astype(np.int16)
        pcm = audio[a * RATE : (a + 8) * RATE].tobytes()
        said.append(
            {"language": "ar", "text": f"كلام {n}", "words": [["كلام", 0.0, 4.0], [str(n), 4.0, 8.0]], "doubt": False,
             "start": a + 1.5, "end": a + 9.5, "confidence": None, "levels": live.levels(pcm), "model": "m"}
        )  # fmt: skip
    wav = tmp_path / "audio.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(audio.tobytes())
    monkeypatch.setattr(
        live_draft, "speech", lambda a: np.abs(a[: len(a) // 480 * 480].reshape(-1, 480)).max(axis=1) > 50
    )
    calls = []

    def again(sound, _out):
        with wave.open(sound) as w:
            calls.append(w.getnframes() / w.getframerate())
        return {"model": "big", "language": "fr", "segments": [{"start": 0.5, "end": 8.0, "text": "Mes chers frères"}]}

    return said, str(wav), tmp_path, again, calls


def test_only_what_needs_it_is_transcribed_again(session):
    said, wav, work, again, calls = session
    said[2] = {**said[2], "language": "fr", "text": "Mais chair frère", "confidence": -0.3, "words": []}
    res = live_draft.transcribe(said, wav, work, again)
    assert len(calls) == 1 and calls[0] < 12  # 8 s of sixty
    assert [s["text"] for s in res["segments"]][:4] == ["كلام 0", "كلام 1", "Mes chers frères", "كلام 3"]
    starts = [s["start"] for s in res["segments"]]
    assert starts == pytest.approx([1, 11, 21.4, 31, 41, 51], abs=0.2)  # found again in the sound, not 1.5 s late
    assert res["segments"][3]["words"][1]["s"] == pytest.approx(35, abs=0.1) and res["duration"] == 60
    assert res["model"] == "m + big" and res["draft"]["kept"] == pytest.approx(5 / 6, abs=0.03)
    assert not list(work.glob("draft_missing*"))


def test_a_passage_the_second_pass_skipped_is_heard_once_more(session):
    said, wav, work, again, calls = session
    said = [{**u, "doubt": n in (1, 2, 3)} for n, u in enumerate(said)]
    two = [{"start": 0.5, "end": 8.0, "text": "un"}, {"start": 10.5, "end": 18.0, "text": "deux"}]
    answers = [two, [{"start": 0.5, "end": 8.0, "text": "trois"}]]
    res = live_draft.transcribe(said, wav, work, lambda s, o: {**again(s, o), "segments": answers[len(calls) - 1]})
    assert len(calls) == 2 and [s["text"] for s in res["segments"]][1:4] == ["un", "deux", "trois"]
    live_draft.transcribe(said, wav, work, lambda s, o: {**again(s, o), "segments": []})
    assert len(calls) == 3  # a recogniser that hears nothing is not asked again


def test_dropped_doubtful_and_half_heard_utterances_are_done_again(session):
    said, wav, work, again, calls = session
    said[1]["doubt"], said[4]["confidence"] = True, -0.9
    said[3]["words"] = [["كلام", 0.0, 4.0]]  # its French end was cut out
    del said[5]
    live_draft.transcribe(said, wav, work, again)
    assert calls[0] == pytest.approx(8 * 3 + 4 + 4, abs=4)


def test_a_draft_that_covers_too_little_changes_nothing(session):
    said, wav, work, again, calls = session
    assert live_draft.transcribe([], wav, work, again) is None
    assert live_draft.transcribe(said[:2], wav, work, again) is None
    assert live_draft.transcribe([{**u, "language": "fr"} for u in said], wav, work, again) is None
    other = [{**u, "levels": said[(n + 3) % 6]["levels"][::-1]} for n, u in enumerate(said)]
    assert live_draft.transcribe(other, wav, work, again) is None  # not the sound of this recording
    blind = [{**u, "levels": []} for u in said]
    assert live_draft.transcribe(blind, wav, work, again) is None  # nothing to find their place with
    assert calls == []


def test_a_segment_over_two_pieces_is_cut_between_them():
    words = [{"w": "un", "s": 3.0, "e": 3.5}, {"w": "deux", "s": 5.2, "e": 5.6}]
    seg = {"start": 3.0, "end": 5.6, "text": "un deux", "words": words}
    a, b = live_draft.put_back([seg], [(0.0, 100.0, 104.0), (5.0, 200.0, 204.0)])
    assert (a["text"], a["start"], b["text"], b["start"]) == ("un", 103.0, "deux", 200.2)
