"""Settings of the machine that computes the captions: which models, where, how many threads, how late is too late.

These belong to the installation, not to a mosque (the mosque only chooses whether captions run, and who recognises
the speech): environment, then `data/captions.json` (or `SADA_CAPTIONS_CONFIG`), then the defaults below.

    SADA_CAPTIONS_MODELS         folder of the models (default: data/models/captions)
    SADA_CAPTIONS_ASR_MODEL      Hugging Face repository of the recognition model, or an absolute folder: a NeMo CTC
                                 export (`model.int8.onnx` + `vocab.txt`) or a CTranslate2 Whisper model
    SADA_CAPTIONS_ASR_REVISION   commit of that repository (pinned: a moved branch must not change what a mosque runs)
    SADA_CAPTIONS_MT_MODEL       repository, or folder, of a translation model in GGUF
    SADA_CAPTIONS_MT_REVISION    commit of that repository
    SADA_CAPTIONS_MT_FILE        name of the GGUF file
    SADA_CAPTIONS_LLAMA          path of llama.cpp's `llama-server` (default: in the models folder, then the PATH)
    SADA_CAPTIONS_THREADS        CPU threads of the inference
    SADA_CAPTIONS_MAX_LAG_S      speech waiting longer than this is dropped rather than shown late
    SADA_CAPTIONS_REMOTE_MAX_S   hard limit of one remote session
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..pipeline.filesettings import FileSettings

#: NVIDIA's Arabic FastConformer (CC BY 4.0), exported to ONNX: 7 % of words wrong where Whisper small has 25 %, for
#: a hundredth of real time.
ASR_MODEL = "OpenVoiceOS-Model-Exports/stt_ar_fastconformer_hybrid_large_pc_v1.0_onnx"
ASR_REVISION = "41ddc50c387c4b0f94cdc3c781f33f177fdf19ff"
#: French said during the khutba. The Arabic model writes Arabic letters whatever it hears, so a tiny Whisper (MIT)
#: first tells which language it is (0.05 s), and a small one, loaded at the first French sentence, writes the French.
LANGUAGE_MODEL = ("Systran/faster-whisper-tiny", "d90ca5fe260221311c53c58e660288d3deb8d356")
FRENCH_MODEL = ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120")
#: Tencent Hy-MT2 1.8B (Apache-2.0), 4 bits: about 1 s a sentence, 2.4 GB.
MT_MODEL = "tencent/Hy-MT2-1.8B-GGUF"
MT_REVISION = "6c541cd9ceb0f6ae60efb2c29fb597a498203db1"
MT_FILE = "Hy-MT2-1.8B-Q4_K_M.gguf"

THREADS = 4
MAX_LAG_S = 12.0
#: A khutba lasts an hour at most (`KHUTBA_TIMING.max_s`); the margin covers one that was extended by hand.
REMOTE_MAX_S = 75 * 60.0

CONFIG_KEYS = (
    "models",
    "asr_model",
    "asr_revision",
    "mt_model",
    "mt_revision",
    "mt_file",
    "llama",
    "threads",
    "max_lag_s",
    "remote_max_s",
)
_FILE = FileSettings("SADA_CAPTIONS_CONFIG", "captions.json", CONFIG_KEYS)


@dataclass(frozen=True)
class Settings:
    models: Path = Path()
    asr_model: str = ASR_MODEL
    asr_revision: str = ASR_REVISION
    mt_model: str = MT_MODEL
    mt_revision: str = MT_REVISION
    mt_file: str = MT_FILE
    llama: str = ""
    threads: int = THREADS
    max_lag_s: float = MAX_LAG_S
    remote_max_s: float = REMOTE_MAX_S


def _number(name: str, cfg: dict, default: float, low: float, high: float) -> float:
    try:
        value = float(FileSettings.value(env=f"SADA_CAPTIONS_{name.upper()}", cfg=cfg.get(name), default=default))
    except (TypeError, ValueError):
        return default
    return min(high, max(low, value)) if value == value else default


def load() -> Settings:
    cfg = _FILE.read()

    def text(name: str, default: str) -> str:
        return str(FileSettings.value(env=f"SADA_CAPTIONS_{name.upper()}", cfg=cfg.get(name), default=default)).strip()

    # a pinned revision only goes with its own model
    asr, mt = text("asr_model", ASR_MODEL), text("mt_model", MT_MODEL)
    cores = os.cpu_count() or 2
    return Settings(
        models=Path(text("models", str(paths.DATA / "models" / "captions"))).expanduser(),
        asr_model=asr,
        asr_revision=text("asr_revision", ASR_REVISION if asr == ASR_MODEL else ""),
        mt_model=mt,
        mt_revision=text("mt_revision", MT_REVISION if mt == MT_MODEL else ""),
        mt_file=text("mt_file", MT_FILE),
        llama=text("llama", ""),
        # never every core: the encoder of the live runs beside
        threads=int(_number("threads", cfg, min(THREADS, max(1, cores - 2)), 1, cores)),
        max_lag_s=_number("max_lag_s", cfg, MAX_LAG_S, 2.0, 60.0),
        remote_max_s=_number("remote_max_s", cfg, REMOTE_MAX_S, 60.0, 3 * 3600.0 - 60.0),
    )
