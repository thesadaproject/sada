"""Qur'an words and optional Hamidullah translation served to paired Studio devices."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import client

from sada.backoffice import studio_quran


@pytest.fixture(autouse=True)
def clear_quran_cache():
    studio_quran.reset()
    yield
    studio_quran.reset()


def pair_studio(env):
    anon = client(env)
    start = anon.post("/api/v1/studio/pair/start").json()
    paired = client(env, "responsable").ecrire("/studio/devices/pair", {"user_code": start["user_code"], "name": "PC"})
    assert paired.status_code == 200, paired.text
    return anon.post("/api/v1/studio/pair/poll", json={"device_code": start["device_code"]}).json()["device_secret"]


def pair_screen(env):
    anon = client(env)
    start = anon.post("/api/v1/screen/pair/start").json()
    paired = client(env, "responsable").ecrire(
        "/screen/devices/pair", {"user_code": start["user_code"], "name": "Écran"}
    )
    assert paired.status_code == 200, paired.text
    return anon.post("/api/v1/screen/pair/poll", json={"device_code": start["device_code"]}).json()["device_secret"]


def studio_client(env, credential):
    return client(env, headers={"Authorization": f"Bearer {credential}"})


def test_quran_route_requires_studio_device_credential(env):
    path = "/api/v1/studio/quran/1"
    assert client(env).get(path).status_code == 401
    screen_credential = pair_screen(env)
    assert studio_client(env, screen_credential).get(path).status_code == 401


def test_quran_payload_uses_committed_uthmani_words_and_ayah_indexes(env, monkeypatch):
    calls = []

    def translations():
        calls.append(True)
        return [
            {"surah": 1, "ayah": 1, "fr": "Traduction 1:1"},
            {"surah": 53, "ayah": 1, "fr": "Traduction 53:1"},
            {"surah": 2, "ayah": 282, "fr": "Traduction 2:282"},
        ]

    monkeypatch.setattr(studio_quran, "load_verses", translations)
    bearer = pair_studio(env)
    api = studio_client(env, bearer)
    root = Path(__file__).resolve().parents[1] / "web" / "public" / "quran"

    for surah, ayah, french in ((1, 1, "Traduction 1:1"), (53, 1, "Traduction 53:1"), (2, 282, "Traduction 2:282")):
        asset = json.loads((root / f"{surah}.json").read_text(encoding="utf-8"))
        response = api.get(f"/api/v1/studio/quran/{surah}")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["surah"] == asset["surah"]
        assert payload["name_ar"] == asset["name_ar"]
        assert payload["name_translit"] == asset["name_translit"]
        assert len(payload["ayahs"]) == len(asset["ayahs"])
        assert payload["ayahs"][ayah - 1] == {"words": asset["ayahs"][ayah - 1], "fr": french}
        assert all(row["words"] == words for row, words in zip(payload["ayahs"], asset["ayahs"], strict=True))
    assert len(calls) == 1


def test_quran_response_has_strong_etag_and_returns_not_modified(env, monkeypatch):
    monkeypatch.setattr(studio_quran, "load_verses", lambda: [])
    api = studio_client(env, pair_studio(env))

    response = api.get("/api/v1/studio/quran/1")
    assert response.status_code == 200
    etag = response.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"') and not etag.startswith("W/")
    assert response.headers["cache-control"] == "private, max-age=86400"

    cached = api.get("/api/v1/studio/quran/1", headers={"If-None-Match": etag})
    assert cached.status_code == 304 and cached.content == b""
    assert cached.headers["etag"] == etag
    assert cached.headers["cache-control"] == "private, max-age=86400"


def test_quran_translation_failure_keeps_arabic_and_returns_null_translations(env, monkeypatch):
    def unavailable():
        raise OSError("translation API unavailable")

    monkeypatch.setattr(studio_quran, "load_verses", unavailable)
    api = studio_client(env, pair_studio(env))
    response = api.get("/api/v1/studio/quran/53")

    assert response.status_code == 200
    assert response.json()["ayahs"]
    assert all(ayah["fr"] is None for ayah in response.json()["ayahs"])


def test_quran_asset_falls_back_to_the_vite_copy_in_the_runtime_image(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[1] / "web" / "public" / "quran" / "1.json"
    built = tmp_path / "dist-quran"
    built.mkdir()
    (built / "1.json").write_bytes(source.read_bytes())
    monkeypatch.setattr(studio_quran, "_SOURCE_ASSETS", tmp_path / "source-not-in-image")
    monkeypatch.setattr(studio_quran, "_BUILT_ASSETS", built)
    monkeypatch.setattr(studio_quran, "load_verses", lambda: [])

    result = studio_quran.get(1)
    assert result is not None
    body, _etag = result
    assert json.loads(body)["name_translit"] == "Al-Faatiha"


def test_unknown_quran_surah_is_not_found(env):
    api = studio_client(env, pair_studio(env))
    assert api.get("/api/v1/studio/quran/0").status_code == 404
    assert api.get("/api/v1/studio/quran/115").status_code == 404
    assert api.get("/api/v1/studio/quran/unknown").status_code == 404
