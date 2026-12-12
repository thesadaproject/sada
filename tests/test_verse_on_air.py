"""The verse subtitle drawn on air is remembered per session, so the clips cut from that stream (which already
carries it) do not burn a second verse card over it.

The engine draws it now, whoever composes the picture: the mark follows the overlay's visibility alone."""

import datetime as dt
from pathlib import Path

from test_recitation import SAMPLE_VERSES

from sada.pipeline import clips as clipmod
from sada.pipeline import recitation
from sada.session_media import Media, verse_on_air
from sada.state import Machine, MachineParams, Signals

DAY = dt.datetime(2027, 2, 21)


def _tarawih(where):
    plan = [(DAY.replace(hour=20), {"kind": "tarawih", "reciters": ["A"], "mode": "video"})]
    return Machine([p[0] for p in plan], MachineParams(), extras=[p[1] for p in plan], pos_fn=lambda: where["v"])


def test_the_session_remembers_when_the_verse_subtitle_is_drawn_on_air():
    where = {"v": (0, 100.0)}
    m = _tarawih(where)
    sig = Signals(now=DAY.replace(hour=20, minute=10), t=10.0, voice_run=60.0, silence_run=0.0)
    m.set_overlay("verse", {"visible": True})  # before the live: nothing on air yet
    m.command("tarawih", sig)
    where["v"] = (0, 160.0)
    m.set_overlay("verse", {"visible": False})
    where["v"] = (0, 200.0)
    m.set_overlay("banner", {"visible": True, "title": "Tarawih"})  # another overlay changes nothing
    m.set_overlay("verse", {"visible": True})
    where["v"] = (1, 12.0)
    m.set_overlay("verse", {"visible": False})  # the reciter stopped: the verse leaves the picture
    assert m.live.verse_marks == [
        {"at": 0.0, "on": True},
        {"at": 60.0, "on": False},
        {"at": 100.0, "on": True},
        {"at": None, "on": False, "recording": 1, "pos": 12.0},
    ]


def test_a_verse_never_shown_leaves_no_mark():
    m = _tarawih({"v": (0, 100.0)})
    m.command("tarawih", Signals(now=DAY.replace(hour=20, minute=10), t=10.0, voice_run=60.0, silence_run=0.0))
    assert m.live.verse_marks == []
    m.set_overlay("verse", {"visible": True})
    assert m.live.verse_marks == [{"at": 0.0, "on": True}]


def test_who_composes_the_picture_no_longer_decides_whether_the_verse_is_on_air():
    m = _tarawih({"v": (0, 100.0)})
    m.command("tarawih", Signals(now=DAY.replace(hour=20, minute=10), t=10.0, voice_run=60.0, silence_run=0.0))
    m.set_studio_composes(True)
    m.set_overlay("verse", {"visible": True})
    m.set_studio_composes(False)  # the engine composes: the verse is still drawn, the mark stays
    assert m.live.verse_marks == [{"at": 0.0, "on": True}]


def test_on_air_spans_are_placed_on_the_session_timeline():
    s = {
        "recording": 0,
        "verse_marks": [
            {"at": 0.0, "on": True},
            {"at": 60.0, "on": False},
            {"at": 100.0, "on": True},
            {"at": None, "on": False, "recording": 1, "pos": 12.0},
            {"at": None, "on": True, "recording": 1, "pos": 40.0},
        ],
    }
    media = Media("live.mkv", None, 100.0, None, offsets=(0.0, 900.0))
    assert verse_on_air(s, media) == [(0.0, 60.0), (100.0, 812.0), (840.0, None)]
    # not assembled: a mark in another recording cannot be placed, it is left out (the span stays open)
    assert verse_on_air(s) == [(0.0, 60.0), (100.0, None)]


def test_a_verse_already_subtitled_on_air_gets_no_card_in_the_clip(tmp_path: Path):
    rec = recitation.to_matches(
        [
            {"surah": 4, "ayah": 1, "start": 10.0, "end": 20.0, "confidence": 0.9, "events": 10},
            {"surah": 1, "ayah": 2, "start": 30.0, "end": 34.0, "confidence": 0.9, "events": 5},
        ],
        SAMPLE_VERSES,
        segments=[],
    )
    segs = [{"start": 10.0, "end": 20.0, "text": ""}, {"start": 30.0, "end": 34.0, "text": ""}]

    def cards(matches):
        out = tmp_path / "c.ass"
        clipmod.build_ass(segs, matches, 0.0, 40.0, str(out))
        return out.read_text()

    plain = cards(rec)
    assert "Craignez votre Seigneur" in plain
    marked = clipmod.mark_on_air(rec, [(5.0, 25.0)])
    assert [bool(m.get("on_air")) for m in marked] == [True, False]
    on_air = cards(marked)
    assert "Craignez votre Seigneur" not in on_air  # 4:1 was on screen already
    assert on_air.count("Dialogue:") < plain.count("Dialogue:")
    # rerun with other spans: the mark follows the spans, it is not kept from a previous pass
    assert not any(m.get("on_air") for m in clipmod.mark_on_air(marked, []))
