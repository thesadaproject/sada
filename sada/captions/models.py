"""The files of the local captions, fetched once at a pinned revision into the models folder.

    <models>/<owner>__<repository>/…     one folder per model
    <models>/llama/…/llama-server        the program that runs the translation model

`python -m sada.captions.models` fetches everything, so that the first live does not wait. A download goes to a
folder beside and is renamed at the end: an interrupted one is never mistaken for a model.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .settings import FRENCH_MODEL, LANGUAGE_MODEL, Settings

ASR_FILES = ["model.int8.onnx", "vocab.txt", "config.json", "model.bin", "tokenizer.json", "vocabulary.*",
             "preprocessor_config.json", "README.md"]  # fmt: skip
#: What sherpa-onnx wants to read in a NeMo CTC export and that this one does not say. The weights are untouched.
NEMO_CTC = {
    "vocab_size": "1024",
    "normalize_type": "per_feature",
    "subsampling_factor": "8",
    "model_type": "EncDecHybridRNNTCTCBPEModel",
    "version": "1",
    "model_author": "NeMo",
}
ONNX = "sherpa.model.int8.onnx"


class ModelError(RuntimeError):
    """A model could not be fetched, or is not the one that was asked for."""


def folder(s: Settings, name: str) -> Path:
    """Where a model lives: the folder itself when the setting is one."""
    return Path(name) if Path(name).is_absolute() else s.models / name.replace("/", "__")


def asr_folder(s: Settings) -> Path:
    return folder(s, s.asr_model)


def mt_path(s: Settings) -> Path:
    return folder(s, s.mt_model) / s.mt_file


def is_whisper(where: Path) -> bool:
    return (where / "model.bin").is_file()


def asr_ready(s: Settings) -> bool:
    where = asr_folder(s)
    return is_whisper(where) or ((where / "vocab.txt").is_file() and (where / "model.int8.onnx").is_file())


def french_ready(s: Settings) -> bool:
    """The models that recognise French speech beside an Arabic-only one (Whisper needs none)."""
    return is_whisper(asr_folder(s)) or all(
        is_whisper(folder(s, name)) for name, _rev in (LANGUAGE_MODEL, FRENCH_MODEL)
    )


def llama_server(s: Settings) -> str | None:
    """llama.cpp's server: the configured one, the one beside the models, or the system's."""
    if s.llama:
        return s.llama if Path(s.llama).is_file() else None
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    return next((str(p) for p in sorted((s.models / "llama").glob(f"**/{name}"))), None) or shutil.which(name)


def files_ready(s: Settings, machine: bool = True) -> bool:
    """Everything that is downloaded is here."""
    return asr_ready(s) and (mt_path(s).is_file() or not machine) and french_ready(s)


def mt_ready(s: Settings) -> bool:
    return mt_path(s).is_file() and llama_server(s) is not None


def _fetch(s: Settings, name: str, revision: str, files: list[str]) -> None:
    from huggingface_hub import snapshot_download

    target = folder(s, name)
    if Path(name).is_absolute():
        raise ModelError("no model in the configured folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    # always the same folder: a download stopped by the start of a live goes on from there, and leaves nothing else
    work = target.with_name(f".part-{target.name}-{revision[:12] or 'main'}")
    snapshot_download(name, revision=revision or None, local_dir=work, allow_patterns=files)
    shutil.rmtree(target, ignore_errors=True)
    work.replace(target)


def fetch(s: Settings, machine: bool = True) -> None:
    """`machine`: with the translation model, which the sure texts do not need."""
    if not asr_ready(s):
        _fetch(s, s.asr_model, s.asr_revision, ASR_FILES)
    if machine and not mt_path(s).is_file():
        _fetch(s, s.mt_model, s.mt_revision, [s.mt_file, "LICENSE*", "README.md"])
    if not french_ready(s):
        for name, revision in (LANGUAGE_MODEL, FRENCH_MODEL):
            if not is_whisper(folder(s, name)):
                _fetch(s, name, revision, ASR_FILES)
    if not files_ready(s, machine):  # a repository or a file name that is not the right one
        raise ModelError("a file is still missing after the download")


def _field(number: int, data: bytes) -> bytes:
    """One length-delimited protobuf field."""
    size, out = len(data), bytearray([number << 3 | 2])
    while size > 0x7F:
        out.append(size & 0x7F | 0x80)
        size >>= 7
    return bytes(out) + bytes([size]) + data


def nemo_ctc(where: Path) -> Path:
    """The model file with the metadata sherpa-onnx reads, written once beside the original.

    An ONNX file is a protobuf message, and a repeated field may be appended at its end: `metadata_props` is
    field 14 of ModelProto, each entry holding a key (1) and a value (2)."""
    ready = where / ONNX
    if not ready.is_file():
        part = where / (ONNX + ".part")
        shutil.copyfile(where / "model.int8.onnx", part)
        with part.open("ab") as out:
            for key, value in NEMO_CTC.items():
                out.write(_field(14, _field(1, key.encode()) + _field(2, value.encode())))
        part.replace(ready)
    return ready


if __name__ == "__main__":
    from ..pipeline.quran import load_verses
    from .settings import load

    chosen = load()
    fetch(chosen)
    if not is_whisper(asr_folder(chosen)):
        nemo_ctc(asr_folder(chosen))
    print("recognition:", asr_folder(chosen))
    print("translation:", mt_path(chosen))
    print("llama-server:", llama_server(chosen) or "MISSING (see docs/live-captions.md)")
    print("verses:", len(load_verses()))
