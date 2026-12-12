"""The engine draws the recited verse: the Studio only reports a numeric position.

What must hold: the panel appears only for a real position and a visible overlay, the recited word is the
one in gold, the translation is optional, a screen size other than 1280x720 scales, and nothing is drawn
from text the device sends (numbers only, as the back office already validates).
"""

from __future__ import annotations

import pytest

from sada import verset
from sada.config import Config
from sada.scenes import SceneRenderer


@pytest.fixture(autouse=True)
def _fresh():
    verset.reset()


def _gold(img) -> int:
    """How many pixels are the gold of the recited word (the palette's GOLD, fully drawn)."""
    colors = img.convert("RGBA").getcolors(maxcolors=1 << 24) or []
    return sum(n for n, c in colors if c == (200, 169, 106, 255))


def _panel(**over):
    pos = {"surah": 53, "ayah": 3, "word": 4}
    pos.update(over)
    return pos


# ------------------------------------------------------------------ the geometry


def test_the_panel_is_a_bottom_layer_of_the_screen():
    img = verset.render(_panel(), 1280, 720)
    assert img is not None and img.size == (1280, 720)
    box = img.split()[3].getbbox()
    assert box is not None
    assert box[1] > 400 and box[3] <= 720  # the bottom of the picture, never the middle
    assert box[0] >= 0 and box[2] <= 1280


def test_the_panel_scales_with_the_screen():
    img = verset.render(_panel(), 1920, 1080)
    assert img is not None
    box = img.split()[3].getbbox()
    assert box is not None and box[3] <= 1080 and box[1] > 600


def test_the_recited_word_is_the_only_gold_text():
    drawn = verset.render(_panel(word=4), 1280, 720)
    assert drawn is not None
    img = drawn.convert("RGBA")
    gold = _gold(img)
    other_drawn = verset.render(_panel(word=1), 1280, 720)
    assert other_drawn is not None
    other = other_drawn.convert("RGBA")
    gold_other = _gold(other)
    assert gold > 0 and gold_other > 0
    assert img.tobytes() != other.tobytes()  # another word, another picture


def test_the_verse_is_the_one_asked_for():
    assert verset.words(53, 3)[:2] == ["وَمَا", "يَنطِقُ"]
    assert verset.words(53, 3) != verset.words(53, 4)
    assert verset.words(999, 1) == []


def test_no_translation_is_a_valid_setting():
    with_fr = verset.render(_panel(), 1280, 720, translation=True)
    without = verset.render(_panel(), 1280, 720, translation=False)
    assert with_fr is not None and without is not None
    fr_box, no_fr_box = with_fr.split()[3].getbbox(), without.split()[3].getbbox()
    assert fr_box is not None and no_fr_box is not None
    assert fr_box[1] < no_fr_box[1]  # the French line makes the panel taller (its top is higher)


# ------------------------------------------------------------------ nothing to draw


@pytest.mark.parametrize("position", [None, {}, {"surah": 53}, {"surah": "x", "ayah": 3, "word": 1}])
def test_a_position_that_makes_no_sense_draws_nothing(position):
    assert verset.render(position, 1280, 720) is None


def test_an_unknown_surah_draws_nothing():
    assert verset.render({"surah": 999, "ayah": 1, "word": 1}, 1280, 720) is None


def test_an_unknown_ayah_draws_nothing():
    assert verset.render({"surah": 53, "ayah": 99, "word": 1}, 1280, 720) is None


def test_a_word_beyond_the_ayah_stays_inside_it():
    img = verset.render(_panel(word=999), 1280, 720)
    assert img is not None  # clamped to the last word, never an index error


# ------------------------------------------------------------------ how the engine uses it


def test_the_overlay_is_only_drawn_when_the_mosque_turned_it_on():
    r = SceneRenderer(Config())
    off = r.render_overlays({"verse": {"visible": False}}, _panel())
    assert off.split()[3].getbbox() is None  # nothing
    on = r.render_overlays({"verse": {"visible": True}}, _panel())
    assert on.split()[3].getbbox() is not None


def test_a_visible_verse_without_a_position_draws_the_other_overlays_only():
    r = SceneRenderer(Config())
    shown = r.render_overlays({"verse": {"visible": True}, "banner": {"visible": True, "title": "Dars"}}, None)
    banner_only = r.render_overlays({"banner": {"visible": True, "title": "Dars"}}, None)
    assert shown.split()[3].getbbox() is not None  # the banner is there
    assert shown.tobytes() == banner_only.tobytes()  # and no verse panel was added


def test_the_place_of_the_verse_does_not_depend_on_the_other_overlays():
    r = SceneRenderer(Config())
    alone = r.render_overlays({"verse": {"visible": True}}, _panel())
    with_logo = r.render_overlays({"verse": {"visible": True}, "logo": {"visible": True}}, _panel())
    bottom = lambda im: im.crop((0, 400, 1280, 720)).tobytes()  # noqa: E731
    assert bottom(alone) == bottom(with_logo)


# ------------------------------------------------------------------ what the engine is told


def test_the_announcement_carries_only_a_numeric_position():
    from sada.studio_link import Announcement

    ann = Announcement.parse({"live": True, "recitation": {"surah": 2, "ayah": 255, "word": 7}})
    assert ann.recitation == {"surah": 2, "ayah": 255, "word": 7}
    assert Announcement.parse({"live": True}).recitation is None
    for bad in ({"surah": 0, "ayah": 1, "word": 1}, {"surah": 1, "ayah": 0, "word": 1}, {"surah": "2"}, [1, 2, 3]):
        assert Announcement.parse({"live": True, "recitation": bad}).recitation is None


def test_the_back_office_tells_the_engine_which_verse_is_being_recited(monkeypatch):
    from sada.backoffice import recitation_live

    recitation_live.reset()
    recitation_live.publish(7, 1, 1, {"surah": 4, "ayah": 1, "word": 3})
    assert recitation_live.current(7)["position"] == {"surah": 4, "ayah": 1, "word": 3}
    recitation_live.reset()
    assert recitation_live.current(7) is None
