"""Unit tests for Tilawa post-live recitation tracking (`sada.pipeline.recitation`).

No test here requires Node.js, ffmpeg, or the Tilawa ONNX model: the subprocess is mocked
and fixtures are derived from real spike scan traces.
"""

from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import pytest

from sada import paths
from sada.backoffice import search
from sada.pipeline import notes, quran, recitation, subtitles, translate
from sada.pipeline.arabic import normalize
from sada.pipeline.verses import Match, for_display, shown, to_dicts

# Small fixture derived from the real spike scan of a 2-rak'ah tarawih recording (Fatiha + An-Nisa).
SPIKE_OUTPUT = {
    "model": {
        "id": "tilawa-v3-full-c16-l256-int8",
        "version": "1",
        "tier": "full",
        "backend": "onnxruntime-node",
    },
    "duration": 300.014,
    "runs": [
        {"surah": 1, "ayah": 2, "start": 2.4, "end": 4.8, "confidence": 0.74, "events": 3},
        {"surah": 1, "ayah": 3, "start": 5.96, "end": 7.0, "confidence": 0.7769, "events": 2},
        {"surah": 1, "ayah": 4, "start": 9.72, "end": 11.24, "confidence": 0.7219, "events": 3},
        {"surah": 4, "ayah": 1, "start": 53.52, "end": 83.68, "confidence": 0.7901, "events": 23},
        {"surah": 4, "ayah": 2, "start": 85.6, "end": 104.2, "confidence": 0.9204, "events": 15},
        {"surah": 4, "ayah": 6, "start": 241.44, "end": 286.4, "confidence": 0.8575, "events": 34},
    ],
}

SAMPLE_VERSES = [
    {
        "surah": 1,
        "ayah": 2,
        "surah_name": "Al-Faatiha",
        "text": "الحمد لله رب العالمين",
        "fr": "Louange à Allah, Seigneur de l'univers.",
    },
    {
        "surah": 1,
        "ayah": 3,
        "surah_name": "Al-Faatiha",
        "text": "الرحمن الرحيم",
        "fr": "Le Tout Miséricordieux, le Très Miséricordieux,",
    },
    {
        "surah": 1,
        "ayah": 4,
        "surah_name": "Al-Faatiha",
        "text": "مالك يوم الدين",
        "fr": "Maître du Jour de la rétribution.",
    },
    {
        "surah": 4,
        "ayah": 1,
        "surah_name": "An-Nisaa",
        "text": "يا أيها الناس اتقوا ربكم الذي خلقكم من نفس واحدة",
        "fr": "Ô hommes ! Craignez votre Seigneur qui vous a créés d'un seul être,",
    },
    {
        "surah": 4,
        "ayah": 2,
        "surah_name": "An-Nisaa",
        "text": "وآتوا اليتامى أموالهم",
        "fr": "Et donnez aux orphelins leurs biens;",
    },
    {
        "surah": 4,
        "ayah": 6,
        "surah_name": "An-Nisaa",
        "text": "وابتلوا اليتامى حتى إذا بلغوا النكاح",
        "fr": "Et éprouvez (la capacité) des orphelins jusqu'à ce qu'ils atteignent (l'aptitude) au mariage;",
    },
]
for _v in SAMPLE_VERSES:
    _v["norm"] = normalize(_v["text"])


def _write_wav(path: Path, *, rate: int = 16000, channels: int = 1, duration_s: float = 1.0) -> Path:
    nframes = int(rate * duration_s)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * nframes * channels)
    return path


def test_parse_output_valid_and_invalid():
    runs = recitation.parse_output(json.dumps(SPIKE_OUTPUT))
    assert runs is not None
    assert len(runs) == len(SPIKE_OUTPUT["runs"])
    assert runs[1] == {"surah": 1, "ayah": 3, "start": 5.96, "end": 7.0, "confidence": 0.7769, "events": 2}

    # Invalid JSON / wrong schema -> None
    assert recitation.parse_output("not json") is None
    assert recitation.parse_output("[]") is None
    assert recitation.parse_output('{"runs": "bad"}') is None
    assert recitation.parse_output('{"runs": [{"surah": "x"}]}') is None

    # Out-of-range surah/ayah or inverted timestamps are skipped safely
    filtered = recitation.parse_output(
        json.dumps(
            {
                "runs": [
                    {"surah": 0, "ayah": 1, "start": 1.0, "end": 2.0, "confidence": 0.8, "events": 2},
                    {"surah": 2, "ayah": 1, "start": 5.0, "end": 3.0, "confidence": 0.8, "events": 2},
                    {"surah": 2, "ayah": 2, "start": 5.0, "end": 9.0, "confidence": 1.5, "events": 4},
                ]
            }
        )
    )
    assert filtered == [{"surah": 2, "ayah": 2, "start": 5.0, "end": 9.0, "confidence": 1.0, "events": 4}]


def test_uthmani_loader_strips_only_the_prefixed_basmala(monkeypatch: pytest.MonkeyPatch):
    rows = [
        {
            "number": 2,
            "ayahs": [
                {"numberInSurah": 1, "text": "بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ ذَٰلِكَ الْكِتَابُ"},
                {"numberInSurah": 2, "text": "لَا رَيْبَ فِيهِ"},
            ],
        },
        {"number": 9, "ayahs": [{"numberInSurah": 1, "text": "بَرَاءَةٌ مِنَ اللَّهِ"}]},
    ]
    monkeypatch.setattr(quran, "_get", lambda edition: rows if edition == "quran-uthmani" else [])
    assert quran.load_uthmani_text() == {
        (2, 1): "ذَٰلِكَ الْكِتَابُ",
        (2, 2): "لَا رَيْبَ فِيهِ",
        (9, 1): "بَرَاءَةٌ مِنَ اللَّهِ",
    }


def test_available_checks_env_dir_and_node_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tdir = tmp_path / "tilawa"
    tdir.mkdir()
    (tdir / "scan.mjs").write_text("// stub", encoding="utf-8")
    (tdir / "node_modules").mkdir()

    monkeypatch.delenv("SADA_TILAWA", raising=False)
    monkeypatch.setenv("SADA_TILAWA_DIR", str(tdir))
    monkeypatch.setattr(recitation.shutil, "which", lambda name: "/fake/node" if name == "node" else None)
    recitation._NODE_VER_CACHE.clear()

    # Node >= 20.12 -> available
    monkeypatch.setattr(recitation, "_node_version", lambda exe: (22, 18))
    assert recitation.available() is True

    # Disabled explicitly via SADA_TILAWA=0
    monkeypatch.setenv("SADA_TILAWA", "0")
    assert recitation.available() is False
    monkeypatch.delenv("SADA_TILAWA", raising=False)

    # Node too old -> unavailable
    monkeypatch.setattr(recitation, "_node_version", lambda exe: (20, 11))
    assert recitation.available() is False
    monkeypatch.setattr(recitation, "_node_version", lambda exe: (20, 12))
    assert recitation.available() is True

    # Missing node_modules -> unavailable
    (tdir / "node_modules").rmdir()
    assert recitation.available() is False


def test_to_matches_shape_and_start_correction():
    segments = [
        {"start": 0.0, "end": 5.2, "text": "الحمد لله رب العالمين"},
        {"start": 5.2, "end": 8.0, "text": "الرحمن الرحيم"},
        {"start": 9.0, "end": 12.0, "text": "مالك يوم الدين"},
        # Surah 4 starts at 44.0s, Tilawa locked 9.52s late at 53.52s -> moved back to 44.0s
        {"start": 44.0, "end": 65.0, "text": "يا أيها الناس اتقوا ربكم"},
        {"start": 84.0, "end": 105.0, "text": "وآتوا اليتامى أموالهم"},
        # Long gap (> 8s) before 4:6 at 241.44s: containing segment starts at 230.0s (11.44s earlier <= 15s) -> moved back
        {"start": 230.0, "end": 250.0, "text": "وابتلوا اليتامى"},
    ]

    matches = recitation.to_matches(SPIKE_OUTPUT["runs"], SAMPLE_VERSES, segments)
    expected_keys = set(to_dicts([Match(1, 2, "Al-Faatiha", 80.0, 0.0, 1.0, "", "", "")])[0].keys())
    assert len(matches) == 6
    for m in matches:
        assert set(m.keys()) == expected_keys
        assert m["confidence"] == "sûr"
        assert m["via"] == "recitation"
        assert m["candidates"] == []
        assert m["coverage"] == 1.0

    # First run (new surah 1): 2.4s inside [0.0, 5.2] (2.4s <= 15s) -> moved back to 0.0s
    assert matches[0]["ref"] == "1:2"
    assert matches[0]["start"] == 0.0
    assert matches[0]["end"] == 4.8
    assert matches[0]["score"] == 74.0
    assert "الحمد لله" in matches[0]["heard"]

    # Consecutive ayah in same surah (gap 1.16s <= 8s): NOT shifted back to 5.2s
    assert matches[1]["ref"] == "1:3"
    assert matches[1]["start"] == 5.96
    assert matches[1]["score"] == 77.69

    # New surah 4:1 locked 9.52s late inside [44.0, 65.0] -> moved back to 44.0s
    assert matches[3]["ref"] == "4:1"
    assert matches[3]["start"] == 44.0
    assert matches[3]["end"] == 83.68

    # Same surah 4:2 with gap 1.92s <= 8s -> stays at 85.6s
    assert matches[4]["ref"] == "4:2"
    assert matches[4]["start"] == 85.6

    # Same surah 4:6 after 137s gap (> 8s) -> moved back to 230.0s
    assert matches[5]["ref"] == "4:6"
    assert matches[5]["start"] == 230.0


def test_start_correction_respects_15s_limit_and_prev_end():
    runs = [
        {"surah": 1, "ayah": 2, "start": 20.0, "end": 25.0, "confidence": 0.8, "events": 3},
        {"surah": 4, "ayah": 1, "start": 30.0, "end": 40.0, "confidence": 0.8, "events": 5},
    ]
    segments = [
        # Segment starts 18s earlier than 20.0 (> 15s limit) -> must NOT shift
        {"start": 2.0, "end": 24.0, "text": "الحمد لله"},
        # Segment starts at 22.0 which overlaps prev_end=25.0 -> must NOT shift before prev_end
        {"start": 22.0, "end": 35.0, "text": "يا أيها الناس"},
    ]
    matches = recitation.to_matches(runs, SAMPLE_VERSES, segments)
    assert matches[0]["start"] == 20.0
    assert matches[1]["start"] == 30.0


def test_start_correction_does_not_pull_start_back_over_an_invocation():
    runs = [{"surah": 4, "ayah": 1, "start": 20.0, "end": 30.0, "confidence": 0.9, "events": 8}]
    segments = [
        {
            "start": 10.0,
            "end": 35.0,
            "text": "أعوذ بالله من الشيطان الرجيم يا أيها الناس اتقوا ربكم",
        }
    ]
    matches = recitation.to_matches(runs, SAMPLE_VERSES, segments)
    assert matches[0]["start"] == 20.0


def test_merge_prefers_recited_over_overlapping_whisper():
    whisper = [
        {"ref": "2:153", "start": 10.0, "end": 18.0, "via": "arabe", "confidence": "sûr"},
        {"ref": "4:1", "start": 45.0, "end": 70.0, "via": "arabe", "confidence": "faible"},
        {"ref": "4:2", "start": 88.0, "end": 95.0, "via": "francais", "confidence": "trad"},
        {"ref": "65:3", "start": 120.0, "end": 130.0, "via": "francais", "confidence": "ia"},
        {"ref": "8:1", "start": 45.0, "end": 50.0, "via": "arabe", "confidence": "sûr"},
        {"ref": "8:2", "start": 50.0, "end": 70.0, "via": "arabe", "confidence": "sûr"},
    ]
    recited = [
        {"ref": "4:1", "start": 44.0, "end": 83.68, "via": "recitation", "confidence": "sûr"},
        {"ref": "4:2", "start": 85.6, "end": 104.2, "via": "recitation", "confidence": "sûr"},
    ]
    merged = recitation.merge(whisper, recited)
    assert [(m["ref"], m["via"]) for m in merged] == [
        ("2:153", "arabe"),
        ("4:1", "recitation"),
        ("4:2", "recitation"),
        ("65:3", "francais"),
    ]  # every Whisper match overlapping a recitation run is covered by the run
    assert ("8:2", "arabe") not in [(m["ref"], m["via"]) for m in merged]  # 50%+ of its span is replaced
    assert recitation.merge(whisper, []) == sorted(whisper, key=lambda m: (m["start"], m["end"]))


def test_scan_subprocess_success_and_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tdir = tmp_path / "tilawa"
    tdir.mkdir()
    (tdir / "scan.mjs").write_text("// stub", encoding="utf-8")
    (tdir / "node_modules").mkdir()
    wav = _write_wav(tmp_path / "audio.wav", rate=16000, channels=1, duration_s=2.0)

    monkeypatch.setenv("SADA_TILAWA_DIR", str(tdir))
    monkeypatch.delenv("TILAWA_CACHE_DIR", raising=False)
    monkeypatch.setattr(paths, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(recitation.shutil, "which", lambda name: "/fake/node" if name == "node" else None)

    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["env"] = kwargs.get("env")
        seen["timeout"] = kwargs.get("timeout")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(SPIKE_OUTPUT), stderr="")

    monkeypatch.setattr(recitation.subprocess, "run", fake_run)
    logs: list[str] = []
    runs = recitation.scan(wav, log=logs.append)
    assert runs is not None and len(runs) == len(SPIKE_OUTPUT["runs"])
    assert seen["cmd"][0] == "/fake/node"
    assert seen["cmd"][1] == str(tdir / "scan.mjs")
    assert seen["cmd"][2] == str(wav)
    assert seen["env"]["TILAWA_TELEMETRY"] == "0"
    assert seen["env"]["TILAWA_CACHE_DIR"] == str(tmp_path / "cache" / "tilawa")
    assert seen["timeout"] >= 120

    # Non-zero exit -> logs and returns None
    monkeypatch.setattr(
        recitation.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom\n"),
    )
    assert recitation.scan(wav, log=logs.append) is None
    assert any("boom" in m for m in logs)

    # Timeout -> logs and returns None
    def raise_timeout(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 1))

    monkeypatch.setattr(recitation.subprocess, "run", raise_timeout)
    assert recitation.scan(wav, log=logs.append) is None
    assert any("timed out" in m for m in logs)

    # Missing file -> returns None
    assert recitation.scan(tmp_path / "missing.wav", log=logs.append) is None


def test_scan_converts_non_16k_wav_with_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tdir = tmp_path / "tilawa"
    tdir.mkdir()
    (tdir / "scan.mjs").write_text("// stub", encoding="utf-8")
    (tdir / "node_modules").mkdir()
    wav = _write_wav(tmp_path / "stereo44k.wav", rate=44100, channels=2, duration_s=1.0)

    monkeypatch.setenv("SADA_TILAWA_DIR", str(tdir))
    monkeypatch.setattr(paths, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(recitation.shutil, "which", lambda name: "/fake/node" if name == "node" else None)
    monkeypatch.setattr(recitation.binaries, "find_ffmpeg", lambda: "/fake/ffmpeg")

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "/fake/ffmpeg":
            _write_wav(Path(cmd[-1]), rate=16000, channels=1, duration_s=1.0)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"runs": []}), stderr="")

    monkeypatch.setattr(recitation.subprocess, "run", fake_run)
    assert recitation.scan(wav, log=lambda *_: None) == []
    assert calls[0][0] == "/fake/ffmpeg"
    assert calls[1][0] == "/fake/node"
    assert calls[1][2] != str(wav)


def test_recitation_matches_work_with_all_consumers(tmp_path: Path):
    """via='recitation' is treated as firm across verses, subtitles, translate, notes, and search."""
    rec = recitation.to_matches(
        [
            {"surah": 1, "ayah": 2, "start": 2.0, "end": 5.0, "confidence": 0.74, "events": 3},
            {"surah": 4, "ayah": 1, "start": 10.0, "end": 20.0, "confidence": 0.9, "events": 10},
        ],
        SAMPLE_VERSES,
        segments=[{"start": 0.0, "end": 6.0, "text": "الحمد لله رب العالمين"}],
    )

    # 1:2 ("الحمد لله رب العالمين") is NOT dropped as a ritual formula when via="recitation"
    assert [m["ref"] for m in shown(rec)] == ["1:2", "4:1"]
    disp = for_display(rec)
    assert [m["ref"] for m in disp] == ["1:2", "4:1"]
    assert all(not m.get("ambiguous") for m in disp)

    # Search citations index both verses
    assert search._citations(rec) == [(1, 2, 0.0), (4, 1, 10.0)]

    # Subtitles use clean Quranic text even when heard == "" (4:1 had no overlapping Whisper segment)
    segs = [
        {"start": 0.0, "end": 6.0, "text": "الحمد لله رب العالمين"},
        {"start": 10.0, "end": 20.0, "text": ""},
    ]
    us = subtitles.units(segs, shown(rec), translate.empty())
    assert len(us) == 2
    assert us[1]["verse"] == "4:1"
    assert "يا أيها الناس" in (us[1]["ar"] or "")
    assert "Craignez votre Seigneur" in (us[1]["fr"] or "")

    # Translate caches full Hamidullah without needing an LLM call
    tr_cache = translate.translate_session(segs, rec, tmp_path / "tr.json", use_llm=False)
    assert tr_cache["verse_fr"]["4:1@10.0"] == SAMPLE_VERSES[3]["fr"]

    # Notes render cleanly
    md, _extra = notes.build_notes("tarawih", segs, rec, {"duration": 25.0}, use_llm=False)
    assert "**1:2**" in md and "**4:1**" in md


def test_tarawih_notes_sont_factuelles_et_ne_demandent_pas_de_resume_llm(monkeypatch):
    seen = []

    def forbidden(*args, **kwargs):
        seen.append((args, kwargs))
        raise AssertionError("a tarawih must not request a sermon summary")

    monkeypatch.setattr(notes.llm, "ask_json", forbidden)
    matches = [
        {
            "via": "recitation",
            "surah": 53,
            "ayah": ayah,
            "surah_name": "An-Najm",
            "start": float(ayah),
            "end": float(ayah + 1),
            "ref": f"53:{ayah}",
            "confidence": "sûr",
            "score": 90,
            "heard": "",
            "coverage": 1.0,
            "verse_text": "نص",
            "verse_fr": "Texte",
        }
        for ayah in (1, 2, 4)
    ]
    md, extra = notes.build_notes(
        "nuit",
        [{"start": 0.0, "end": 2.0, "text": "الحمد لله"}],
        matches,
        {"duration": 3.0},
        use_llm=True,
        kind="tarawih",
    )
    assert not seen
    assert "Sourates récitées : An-Najm (1–4)." in md
    assert extra["summary"]["method"] == "recitation"
    assert "# Notes de tarawih" in md


def test_recitation_merge_retire_les_refs_whisper_couvertes_et_la_basmala_fausse():
    whisper = [
        {
            "ref": "1:1",
            "surah": 1,
            "ayah": 1,
            "start": 75.93,
            "end": 79.81,
            "confidence": "court",
        },
        {
            "ref": "53:1",
            "surah": 53,
            "ayah": 1,
            "start": 81.85,
            "end": 84.73,
            "confidence": "court",
        },
        {
            "ref": "7:71",
            "surah": 7,
            "ayah": 71,
            "start": 203.27,
            "end": 217.18,
            "confidence": "faible",
        },
    ]
    recited = [
        {"ref": "53:2", "surah": 53, "ayah": 2, "start": 84.73, "end": 88.52, "via": "recitation"},
        {"ref": "53:23", "surah": 53, "ayah": 23, "start": 190.24, "end": 232.56, "via": "recitation"},
    ]
    merged = recitation.merge(whisper, recited)
    assert [m["ref"] for m in merged] == ["53:1", "53:2", "53:23"]
    assert merged[1]["clip_start"] == 75.93  # basmala stays in the clip but not the verse list

    from sada.pipeline.select import recitation_clips

    middle = [
        {
            "ref": f"53:{ayah}",
            "surah": 53,
            "ayah": ayah,
            "surah_name": "An-Najm",
            "start": 90.0 + (ayah - 3) * 4.5,
            "end": 94.4 + (ayah - 3) * 4.5,
            "via": "recitation",
        }
        for ayah in range(3, 23)
    ]
    clips = recitation_clips(merged + middle, 250.0, log=lambda *_: None)
    assert clips and clips[0]["start"] == 75.93 and "versets 1–" in clips[0]["title"]


def test_recitation_runs_split_a_long_transcript_segment_for_units_and_backoffice():
    recited = recitation.to_matches(
        [
            {"surah": 4, "ayah": 1, "start": 2.0, "end": 12.0, "confidence": 0.9, "events": 8},
            {"surah": 4, "ayah": 2, "start": 14.0, "end": 27.0, "confidence": 0.9, "events": 8},
        ],
        SAMPLE_VERSES,
    )
    segments = [{"start": 0.0, "end": 30.0, "text": "يا أيها الناس اتقوا ربكم وآتوا اليتامى أموالهم"}]
    units = subtitles.units(segments, shown(recited), translate.empty())
    assert [(unit["start"], unit["end"], unit["verse"]) for unit in units] == [
        (2.0, 12.0, "4:1"),
        (14.0, 27.0, "4:2"),
    ]

    from sada.backoffice import content

    rows = content.transcript_rows({"segments": segments, "verses": recited, "translations": {}, "corrections": {}})
    assert [(row["start"], row["end"], row["verse"]["ref"]) for row in rows] == [
        (2.0, 12.0, "4:1"),
        (14.0, 27.0, "4:2"),
    ]
    assert len({row["i"] for row in rows}) == 2


def test_covered_recitation_segments_are_not_sent_to_the_translation_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    recited = recitation.to_matches(
        [
            {"surah": 4, "ayah": 1, "start": 0.0, "end": 12.0, "confidence": 0.9, "events": 8},
            {"surah": 4, "ayah": 2, "start": 13.0, "end": 28.0, "confidence": 0.9, "events": 8},
        ],
        SAMPLE_VERSES,
    )
    calls = []
    monkeypatch.setattr(translate.llm, "ask_json", lambda *args, **kwargs: calls.append(args) or {})
    translate.translate_session(
        [{"start": 0.0, "end": 30.0, "text": "يا أيها الناس اتقوا ربكم وآتوا اليتامى أموالهم"}],
        recited,
        tmp_path / "translations.json",
        use_llm=True,
    )
    assert calls == []


def test_notes_prompt_compacts_consecutive_verses_and_caps_ranges():
    refs = [{"surah": 53, "ayah": ayah, "surah_name": "An-Najm"} for ayah in range(1, 101)]
    assert notes._verse_ranges(refs) == ["- 53:1–100 (An-Najm)"]

    scattered = [{"surah": (number + 1) * 2, "ayah": 1, "surah_name": "Sourate"} for number in range(45)]
    compact = notes._verse_ranges(scattered, limit=3)
    assert len(compact) == 4 and compact[-1] == "- … 42 autres plages"


def test_pipeline_process_merges_recitation_and_survives_scan_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from sada.pipeline import run as pipeline_run
    from sada.pipeline import transcribe as tr_mod

    outdir = tmp_path / "out"
    src = tmp_path / "live.mkv"
    src.write_bytes(b"")

    def fake_extract(s, dst, start, end):
        _write_wav(Path(dst), rate=16000, channels=1, duration_s=1.0)
        return dst

    monkeypatch.setattr(tr_mod, "extract_audio", fake_extract)
    monkeypatch.setattr(
        tr_mod,
        "transcribe",
        lambda wav, out, model, log, **kw: {
            "duration": 60.0,
            "model": "fake",
            "device": "cpu",
            "compute_type": "int8",
            "language": "ar",
            "segments": [
                {"start": 44.0, "end": 65.0, "text": "يا أيها الناس اتقوا ربكم الذي خلقكم من نفس واحدة"},
            ],
        },
    )
    monkeypatch.setattr(pipeline_run, "load_verses", lambda: SAMPLE_VERSES)
    monkeypatch.setattr(recitation, "available", lambda: True)
    monkeypatch.setattr(
        recitation,
        "scan",
        lambda wav, log=print: [{"surah": 4, "ayah": 1, "start": 53.52, "end": 64.0, "confidence": 0.91, "events": 12}],
    )

    res = pipeline_run.process(str(src), 0.0, None, "test", outdir, use_llm=False, nclips=0)
    assert res["verses"] == 1
    written = json.loads((outdir / "verses.json").read_text(encoding="utf-8"))
    assert len(written) == 1
    assert written[0]["ref"] == "4:1"
    assert written[0]["via"] == "recitation"
    assert written[0]["start"] == 44.0  # start-corrected to segment start

    # If Tilawa scan fails (returns None), Whisper matches remain intact and pipeline succeeds.
    outdir2 = tmp_path / "out2"
    monkeypatch.setattr(recitation, "scan", lambda wav, log=print: None)
    res2 = pipeline_run.process(str(src), 0.0, None, "test2", outdir2, use_llm=False, nclips=0)
    assert res2["verses"] == 1
    written2 = json.loads((outdir2 / "verses.json").read_text(encoding="utf-8"))
    assert written2[0]["ref"] == "4:1" and written2[0]["via"] == "arabe"
