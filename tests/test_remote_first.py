"""Heavy processing is remote by default; a GPU executor is an optional setting, never assumed.

Three rules, each tested on its own:

* with no GPU option at all, transcription goes to the remote provider and Whisper is never loaded;
* with a GPU option (the instance's, or one mosque's), the same request goes to the GPU executor instead;
* the post-live processing can run in a `worker` command started on demand, and never twice at once.
"""

import json

import pytest

from sada.backoffice import tenant_config
from sada.pipeline import executor as gpu
from sada.pipeline import remote as R
from sada.pipeline import transcribe as T

pytest.importorskip("fastapi")

from conftest import _Handler, _wav, audit_rows, client  # noqa: E402

DEAD = "http://127.0.0.1:9/v1"  # nothing listens here: a request that reaches it fails loudly


@pytest.fixture
def product_default(monkeypatch, tmp_path):
    """The product as shipped: no mode chosen, no GPU executor, no transcription file."""
    for name in ("SADA_TRANSCRIPTION_MODE", "SADA_GPU_URL", "SADA_GPU_MODEL", "SADA_GPU_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SADA_TRANSCRIPTION_CONFIG", str(tmp_path / "transcription-absent.json"))
    monkeypatch.setenv("SADA_GPU_CONFIG", str(tmp_path / "gpu-absent.json"))
    monkeypatch.setenv("SADA_LANG", "fr")


def _provider(monkeypatch, url: str, key: str = "sk-provider", model: str = "whisper-provider"):
    """A remote provider at `url`, chosen the usual way (provider fields only: never the mode)."""
    monkeypatch.setenv("SADA_TRANSCRIPTION_PROVIDER", "custom")
    monkeypatch.setenv("SADA_TRANSCRIPTION_URL", url)
    monkeypatch.setenv("SADA_TRANSCRIPTION_MODEL", model)
    monkeypatch.setenv("SADA_TRANSCRIPTION_KEY", key)


def _no_whisper(monkeypatch):
    import faster_whisper

    def forbidden(*a, **k):
        raise AssertionError("Whisper must not be loaded: the processing is remote")

    monkeypatch.setattr(faster_whisper, "WhisperModel", forbidden)


def _says_hello():
    _Handler.plan = [
        (200, {"language": "fr", "segments": [{"start": 0.0, "end": 2.0, "text": " Bonjour.", "avg_logprob": -0.2}]})
    ]


def _run(tmp_path):
    wav = _wav(tmp_path / "audio.wav", 4.0)
    return T.transcribe(str(wav), str(tmp_path / "t.json"), "cpu", log=lambda *_: None, arabic_retry=False)


# ---------------------------------------------------------------- no GPU option: everything remote


def test_the_default_is_remote_and_no_gpu_is_assumed(product_default):
    assert gpu.executor() is None
    assert gpu.view() == {"enabled": False, "url": "", "model": "", "has_key": False}
    s = R.settings()
    assert (s.mode, s.executor) == ("distant", "remote")
    assert R.enabled() and T.backend_name() == "distant"
    vue = R.view()
    assert vue["mode"] == "distant" and vue["executor"] == "remote" and vue["gpu"]["enabled"] is False


def test_without_the_gpu_option_the_audio_goes_to_the_provider(monkeypatch, serveur, tmp_path, product_default):
    _provider(monkeypatch, serveur)
    _no_whisper(monkeypatch)
    _says_hello()
    res = _run(tmp_path)
    assert res["segments"][0]["text"] == "Bonjour."
    assert len(_Handler.seen) == 1
    assert _Handler.seen[0]["auth"] == "Bearer sk-provider" and b"whisper-provider" in _Handler.seen[0]["body"]


def test_without_the_gpu_option_and_without_a_key_it_says_so_instead_of_loading_whisper(
    monkeypatch, tmp_path, product_default
):
    _no_whisper(monkeypatch)
    ok, message = R.probe()
    assert not ok and "SADA_TRANSCRIPTION_MODE=local" in message  # the three ways out, never a silent fallback
    with pytest.raises(R.TranscriptionError, match="GPU"):
        _run(tmp_path)


def test_local_is_an_explicit_choice_and_never_rerouted_to_a_gpu(monkeypatch, serveur, product_default):
    monkeypatch.setenv("SADA_GPU_URL", serveur)
    monkeypatch.setenv("SADA_TRANSCRIPTION_MODE", "local")
    assert (R.settings().mode, R.settings().executor) == ("local", "local")
    assert T.backend_name() == "local" and not R.enabled()
    assert _Handler.seen == []


# ---------------------------------------------------------------- the GPU option, for the instance


def test_with_the_gpu_option_the_same_request_goes_to_the_executor(monkeypatch, serveur, tmp_path, product_default):
    _provider(monkeypatch, DEAD)  # the provider stays configured, and is not used
    monkeypatch.setenv("SADA_GPU_URL", serveur + "/")
    monkeypatch.setenv("SADA_GPU_MODEL", "gpu-model")
    monkeypatch.setenv("SADA_GPU_KEY", "gpu-key")
    _no_whisper(monkeypatch)
    _says_hello()
    s = R.settings()
    assert (s.executor, s.url, s.model, s.key) == ("gpu", serveur, "gpu-model", "gpu-key")
    assert s.label() == "GPU · gpu-model"
    res = _run(tmp_path)
    assert res["segments"][0]["text"] == "Bonjour."
    assert len(_Handler.seen) == 1
    assert _Handler.seen[0]["auth"] == "Bearer gpu-key" and b"gpu-model" in _Handler.seen[0]["body"]


def test_the_gpu_executor_defaults_to_large_v3_and_needs_no_key(monkeypatch, serveur, product_default):
    monkeypatch.setenv("SADA_GPU_URL", serveur)
    assert gpu.executor() == gpu.GpuExecutor(url=serveur, model="large-v3", key="")


def test_the_gpu_setting_file_is_private_and_never_read_back_in_clear(monkeypatch, tmp_path, product_default):
    cfg = tmp_path / "gpu.json"
    monkeypatch.setenv("SADA_GPU_CONFIG", str(cfg))
    vue = gpu.save_config(url="https://gpu.example.org/v1/", model="large-v3", key="secret-gpu")
    assert vue == {"enabled": True, "url": "https://gpu.example.org/v1", "model": "large-v3", "has_key": True}
    assert json.loads(cfg.read_text(encoding="utf-8"))["key"] == "secret-gpu"
    assert oct(cfg.stat().st_mode)[-3:] == "600"
    # saving again without a key keeps it; an empty address switches the option off and goes back to remote
    gpu.save_config(url="https://gpu.example.org/v1", model="")
    kept = gpu.executor()
    assert kept is not None and kept.key == "secret-gpu"
    off = gpu.save_config(url="", model="")
    assert off["enabled"] is False and gpu.executor() is None
    assert R.settings().executor == "remote"


# ---------------------------------------------------------------- the GPU option, for one mosque


def test_the_gpu_option_is_per_mosque_and_the_others_stay_remote(monkeypatch, tmp_path, product_default):
    from sada import paths

    monkeypatch.delenv("SADA_GPU_CONFIG", raising=False)
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    pc, other = {"slug": "mosque-with-a-gpu-pc"}, {"slug": "mosque-without"}
    gpu.save_config(url="http://192.0.2.10:8000/v1", model="large-v3", path=tenant_config.write_path(pc, "gpu"))

    def executor_of(mosque: dict) -> str:
        # what the pipeline process of this mosque sees: the environment `traitement` hands to it
        monkeypatch.delenv("SADA_GPU_CONFIG", raising=False)  # the server process itself has none
        monkeypatch.setenv("SADA_GPU_CONFIG", tenant_config.pipeline_env(mosque)["SADA_GPU_CONFIG"])
        return R.settings().executor

    assert executor_of(pc) == "gpu"
    assert executor_of(other) == "remote"  # no file of its own, no instance file: remote, like the default

    # a GPU server shared by a group of mosques: the instance file is the fallback of every mosque without its own
    monkeypatch.delenv("SADA_GPU_CONFIG")
    gpu.save_config(url="http://192.0.2.20:8000/v1", model="large-v3")
    assert executor_of(other) == "gpu"
    assert executor_of(pc) == "gpu"


def test_an_operator_sets_the_gpu_of_one_mosque_and_nobody_else_can(env, monkeypatch, tmp_path):
    from sada import paths

    monkeypatch.delenv("SADA_GPU_CONFIG", raising=False)
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    c, mid = client(env, "admin"), env["mid"]
    url = f"/platform/mosques/{mid}/gpu"
    assert c.get(f"/api/v1{url}").json()["gpu"]["enabled"] is False  # remote until someone says otherwise

    assert c.ecrire(url, {"url": "ftp://gpu.example.org"}, methode="PUT").status_code in (400, 422)
    r = c.ecrire(url, {"url": "https://gpu.example.org/v1", "model": "large-v3", "key": "sk-gpu"}, methode="PUT")
    assert r.status_code == 200, r.text
    assert r.json()["gpu"]["enabled"] is True and "sk-gpu" not in r.text
    own = paths.DATA / "mosques" / "ma-mosquee" / "gpu.json"
    assert json.loads(own.read_text(encoding="utf-8"))["key"] == "sk-gpu" and oct(own.stat().st_mode)[-3:] == "600"
    assert "sk-gpu" not in json.dumps(audit_rows(env["conn"], "gpu.configure"), default=str)

    assert c.ecrire(url, {"url": ""}, methode="PUT").json()["gpu"]["enabled"] is False  # off: back to remote
    assert client(env, "responsable").ecrire(url, {"url": "https://x.example.org"}, methode="PUT").status_code == 403


def test_the_instance_screen_saves_the_gpu_option_with_the_transcription(env, monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CONFIG", str(tmp_path / "transcription.json"))
    monkeypatch.setenv("SADA_GPU_CONFIG", str(tmp_path / "gpu.json"))
    monkeypatch.delenv("SADA_TRANSCRIPTION_MODE")
    c = client(env, "admin")
    shown = c.get("/api/v1/platform/settings").json()["transcription"]
    assert (shown["mode"], shown["executor"], shown["gpu"]["enabled"]) == ("distant", "remote", False)

    body = {"mode": "distant", "provider": "groq", "key": "gsk-provider", "gpu_url": "https://gpu.example.org/v1"}
    assert c.ecrire("/platform/transcription", {**body, "gpu_url": "gpu.example.org"}, methode="PUT").status_code in (
        400,
        422,
    )
    assert not (tmp_path / "transcription.json").exists()  # an invalid GPU address saves nothing at all
    r = c.ecrire("/platform/transcription", body, methode="PUT")
    assert r.status_code == 200, r.text
    vue = r.json()["transcription"]
    assert vue["executor"] == "gpu" and vue["gpu"]["enabled"] and "gsk-provider" not in r.text
    # the form sends the address back empty: the option is off, and the provider remains
    r = c.ecrire("/platform/transcription", {**body, "gpu_url": ""}, methode="PUT")
    assert r.json()["transcription"]["executor"] == "remote"


# ---------------------------------------------------------------- the worker, started on demand


def test_the_server_runs_the_processing_unless_a_worker_does(monkeypatch):
    from sada.backoffice import traitement

    monkeypatch.delenv("SADA_PROCESSING", raising=False)
    assert traitement.inline()
    monkeypatch.setenv("SADA_PROCESSING", "worker")
    assert not traitement.inline()
    monkeypatch.setenv("SADA_PROCESSING", "inline")
    assert traitement.inline()


def test_a_session_already_running_is_not_taken_twice(tmp_path, monkeypatch, mosque_db):
    from sada import runs
    from sada.backoffice import traitement

    conn, m = mosque_db
    rd = tmp_path / "state" / "20261101_220000"
    rd.mkdir(parents=True)
    runs.write(rd, {"run_id": rd.name, "recordings": ["live.mkv"], "sessions": [{"index": 0, "status": "done"}]})
    launched = []
    monkeypatch.setattr(traitement, "_lancer", lambda *a: launched.append(a) or (0, ""))
    monkeypatch.setattr(traitement.importer, "import_run", lambda *a, **k: None)

    assert traitement._claim(conn, m, rd.name, 0)  # the worker takes it ...
    assert not traitement._claim(conn, m, rd.name, 0)  # ... the server thread cannot
    assert traitement.traiter(conn, m, rd, 0, log=lambda *_: None) is None
    assert launched == []
    assert traitement.lire(conn, m, rd.name)["0"]["etat"] == "en_cours"  # untouched by the refused attempt


def test_the_worker_command_processes_the_waiting_sessions_once_and_exits(env, monkeypatch, capsys):
    from sada.backoffice import __main__ as cli
    from sada.backoffice import traitement

    seen = []
    monkeypatch.setattr(traitement, "tour", lambda conn, mo, log=print: seen.append(("tour", mo["slug"])) or 2)
    monkeypatch.setattr(traitement, "reprendre", lambda conn, mo: seen.append(("reprendre", mo["slug"])))
    monkeypatch.setattr(traitement, "embed_pending", lambda conn, log=print, **k: seen.append(("embed",)))

    assert cli.main(["--db", str(env["path"]), "worker"]) == 0
    assert seen == [("tour", "ma-mosquee")]  # no recovery unless asked: another worker may be running
    assert "2" in capsys.readouterr().out

    seen.clear()
    assert cli.main(["--db", str(env["path"]), "worker", "--mosque", "ma-mosquee", "--recover", "--embed"]) == 0
    assert seen == [("reprendre", "ma-mosquee"), ("tour", "ma-mosquee"), ("embed",)]
