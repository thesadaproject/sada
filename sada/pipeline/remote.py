"""Transcription distante : API compatible OpenAI `/audio/transcriptions`.

C'est le défaut partout : aucune carte graphique n'est présumée. L'audio part chez un fournisseur (Groq,
OpenAI, ou toute adresse compatible), qui rend des segments et des mots horodatés. Le résultat a **la même forme**
que celui de Whisper local (`transcribe.transcribe`) : `model`, `device`, `compute_type`,
`language` (code ISO-639-1, mesuré sur toute la durée), `language_probability`, `duration`,
`elapsed_s`, `hotwords`, `segments` (avec `words`), et les mêmes clés de reprise que le local —
`loops_redone`, `arabic_recovered` — plus `source` quand l'appelant sait d'où vient l'audio.
Tout l'aval le lit sans savoir d'où il vient.

Les passes de reprise sont celles du local (`repair`) : le fournisseur rend souvent l'arabe en
lettres latines (« al-talaq, haytu yaqul Allah ») là où Whisper local écrit l'arabe ; les plages
concernées sont extraites par ffmpeg et renvoyées avec `language=ar`, et les boucles de répétition
sont rejouées à température plus haute. Seul le moteur change, la politique est la même.

Les enregistrements longs sont découpés (ffmpeg -> mp3 mono 16 kHz) en morceaux sous la limite de
taille de l'API, avec un léger chevauchement ; segments et mots sont recollés avec des horodatages
décalés, et le chevauchement est dédoublonné.

Réglage : `data/transcription.json` (ou `SADA_TRANSCRIPTION_CONFIG`), écrit par le back-office,
sur le modèle de `data/llm.json` : `{"mode", "provider", "url", "model", "key"}`. La priorité reste
celle du reste du projet : environnement, puis fichier, puis défaut.

    SADA_TRANSCRIPTION_MODE    distant | local            (défaut : distant ; `local` = Whisper dans ce processus)
    SADA_TRANSCRIPTION_PROVIDER groq | openai | custom     (défaut : groq)
    SADA_TRANSCRIPTION_URL     racine de l'API compatible  (défaut : celle du fournisseur)
    SADA_TRANSCRIPTION_MODEL   nom du modèle               (défaut : celui du fournisseur)
    SADA_TRANSCRIPTION_KEY     clé d'API                   (défaut : vide)
    SADA_TRANSCRIPTION_TIMEOUT délai d'un envoi, en secondes (défaut : 600)
    SADA_TRANSCRIPTION_LANGUAGE langue imposée (code ISO, défaut : détection par morceau)
    SADA_TRANSCRIPTION_CHUNK_S durée visée d'un morceau, en secondes (défaut : 180)
    SADA_REMOTE_CONTEXT_PROMPT off | texte        (défaut : exemple de cours, voir CONTEXT_PROMPT)

Option GPU (facultative, jamais présumée) : `pipeline.executor` — l'adresse d'un exécuteur GPU (PC d'une
mosquée, ou serveur GPU partagé) remplace le fournisseur pour la mosquée ou l'instance qui la configure ; sans
elle, tout reste à distance, chez le fournisseur.

Un cours qui alterne le français et l'arabe par phrases courtes est le cas difficile : sans aide,
Whisper garde la langue d'une citation pour la phrase suivante (français « traduit » en lettres
arabes) et rend l'arabe en lettres latines. Trois mesures : un exemple de contexte en `prompt`, des
morceaux courts coupés dans les pauses de la parole, et une reprise en français forcé
(`repair.recover_french`, clé `french_recovered`) des passages arabes peu vraisemblables.

Quotas du fournisseur. Chaque envoi compte : un morceau de 3 min = une requête (un cours d'une heure
en fait une vingtaine), et les reprises en ajoutent — `recover_french` écoute (une détection) puis
retranscrit chaque plage (jusqu'à `repair.FRENCH_RETRY_MAX` plages, deux requêtes chacune), `recover_arabic`
et `redo_loops` une requête par plage. Sur l'offre gratuite de Groq (de l'ordre de 20 requêtes par
heure) une session longue peut donc atteindre la limite. Un 429 est réessayé en respectant
`Retry-After` (`_post`, plafonné à `MAX_BACKOFF_S`) ; si la limite persiste pendant les reprises,
`RemoteEngine` cesse d'envoyer (`rate_limited`) : les passes de reprise s'arrêtent, la transcription déjà
obtenue est conservée. Pendant le découpage initial, en revanche, l'échec remonte (pas de transcription
partielle silencieuse). `SADA_TRANSCRIPTION_CHUNK_S` plus grand = moins de requêtes ; `arabic_retry`
désactivé = aucune reprise.

Aucun repli silencieux vers le local : une erreur du fournisseur remonte telle quelle dans le
journal du traitement, et la session repart en échec.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import telemetry
from ..i18n import _
from ..text import arabic_ratio, is_arabic_char
from . import binaries, glossary, repair
from . import executor as gpu_executor
from .filesettings import FileSettings
from .language import code_of
from .language import measure as measure_language
from .settings import arabic_retry_enabled

CONFIG_KEYS = ("mode", "provider", "url", "model", "key", "live_key")
#: The remote provider is the default everywhere; `local` (Whisper in this process) is an explicit choice.
DEFAULT_MODE = "distant"
MODES = ("local", "distant")
CUSTOM = "custom"
#: Provider name of the optional GPU executor (see `executor.py`): never read from a file, only derived.
GPU = "gpu"

# Envoi : mp3 mono 16 kHz à 48 kbit/s, morceaux nettement sous les 25 Mo des API (Groq, OpenAI).
BYTES_PER_SECOND = 6000
MAX_UPLOAD_BYTES = 24 * 1024 * 1024
# A short chunk keeps the context prompt "fresh": on one 25 min upload Whisper leans more and more on
# its own text and drifts (French rendered in English or in Arabic letters, invented passages), as
# measured on a 60 min French/Arabic course. `SADA_TRANSCRIPTION_CHUNK_S` sets the length (seconds),
# capped by the upload size limit.
MAX_CHUNK_S = 180.0
OVERLAP_S = 2.0  # slight overlap: no word lost at the cut
SNAP_WINDOW_S = 20.0  # a cut moves back by at most this much to land in a pause
SNAP_LEVEL_DB = -35.0  # a pause in speech, not digital silence (`SILENT_DB`)
SNAP_MIN_S = 0.4
# The glossary is not sent as `prompt` by default: in that 224-token window (Groq as OpenAI) Whisper
# copied the terms where they were not said. Spelling is fixed afterwards (`glossary.correct`), as it
# is locally; `SADA_REMOTE_GLOSSARY_PROMPT=on` sends it again.
#
# What is sent by default is a short sample of an Islamic course in French with Arabic quotations
# (`CONTEXT_PROMPT`). Measured on a 60 min course alternating French and Arabic by short sentences:
# without a prompt Whisper writes French phonetically ("tournée de roulade"), sometimes in Arabic
# letters, and Arabic in Latin letters; with this sample each language comes out in its own script.
# It must be running text (a word list is copied back where it is not said) and nothing specific to
# one course. `SADA_REMOTE_CONTEXT_PROMPT`: `off` removes it, any other text replaces it (for
# instance a title and speaker line in front of it).
CONTEXT_PROMPT = (
    "Le Prophète ﷺ a dit : « إنما الأعمال بالنيات ». Voilà, d'accord ? "
    "Donc l'auteur dit dans le poème : قال الله تعالى. Allah subhanahu wa ta'ala, Inch'Allah."
)
PROMPT_MAX_TOKENS = 224
DETECT_S = 30.0  # language detection hears this much of a range, no more (one short request)
ARABIC_DOMINANT = 0.85  # share of Arabic letters above which a chunk is an Arabic one: no French prompt
PROMPT_MAX = 900  # garde-fou en caractères, quelle que soit l'estimation


RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5
BACKOFF_S = 2.0
MAX_BACKOFF_S = 30.0
EPS = 0.05

DEFAULT_TIMEOUT_S = 600.0


def _no_key() -> str:
    return _(
        "No transcription key: Settings → Transcription (or set a GPU executor, or SADA_TRANSCRIPTION_MODE=local)."
    )


class TranscriptionError(RuntimeError):
    """Échec de la transcription distante : le message est montré tel quel dans le journal."""

    def __init__(self, message: str = "", *, status: int = 0):
        super().__init__(message)
        self.status = status  # last HTTP status when the provider answered (429: quota reached)


@dataclass(frozen=True)
class Provider:
    label: str
    url: str
    model: str
    price_per_hour: float | None


# Tarifs publics indicatifs, par heure d'audio (au moment de l'écriture).
PROVIDERS = {
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "whisper-large-v3", 0.111),
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "whisper-1", 0.36),
}
DEFAULT_PROVIDER = "groq"


# --------------------------------------------------------------------------- réglage


_FILE = FileSettings("SADA_TRANSCRIPTION_CONFIG", "transcription.json", CONFIG_KEYS, private=True)


def config_path() -> Path:
    return _FILE.path()


def config() -> dict:
    """Réglage enregistré depuis le back-office. Fichier absent ou illisible : {}."""
    return _FILE.read()


@dataclass(frozen=True)
class Settings:
    mode: str
    provider: str
    url: str
    model: str
    key: str

    @property
    def distant(self) -> bool:
        return self.mode == "distant"

    @property
    def executor(self) -> str:
        """Who runs the transcription: `remote` (the provider, the default), `gpu` (the configured GPU executor) or `local`."""
        if not self.distant:
            return "local"
        return "gpu" if self.provider == GPU else "remote"

    def label(self) -> str:
        """Nom court de la méthode (journal du pipeline, écran de réglages)."""
        if self.provider == GPU:
            return f"GPU · {self.model}"
        return f"{PROVIDERS[self.provider].label} · {self.model}" if self.provider in PROVIDERS else self.model


def _text(value, default: str = "") -> str:
    return str(value).strip() if value is not None else default


def provider_settings() -> Settings:
    """Le fournisseur distant réglé : environnement, puis fichier, puis le défaut du fournisseur (sans GPU)."""
    cfg = config()
    provider = (
        _text(os.environ.get("SADA_TRANSCRIPTION_PROVIDER")) or _text(cfg.get("provider")) or DEFAULT_PROVIDER
    ).lower()
    if provider not in PROVIDERS and provider != CUSTOM:
        provider = DEFAULT_PROVIDER
    preset = PROVIDERS.get(provider)
    mode = (_text(os.environ.get("SADA_TRANSCRIPTION_MODE")) or _text(cfg.get("mode")) or DEFAULT_MODE).lower()
    url = _text(os.environ.get("SADA_TRANSCRIPTION_URL")) or _text(cfg.get("url")) or (preset.url if preset else "")
    model = (
        _text(os.environ.get("SADA_TRANSCRIPTION_MODEL")) or _text(cfg.get("model")) or (preset.model if preset else "")
    )
    key = _text(os.environ.get("SADA_TRANSCRIPTION_KEY")) or _text(cfg.get("key"))
    return Settings(
        mode=mode if mode in MODES else DEFAULT_MODE, provider=provider, url=url.rstrip("/"), model=model, key=key
    )


def settings() -> Settings:
    """Réglage effectif. Distant par défaut ; l'exécuteur GPU, s'il est configuré, remplace le fournisseur.

    Le mode `local` (explicite) n'est jamais dérouté vers un GPU distant : c'est Whisper dans ce processus.
    """
    base = provider_settings()
    gpu = None if base.mode == "local" else gpu_executor.executor()
    if gpu is None:
        return base
    return Settings(mode=base.mode, provider=GPU, url=gpu.url, model=gpu.model, key=gpu.key)


def enabled() -> bool:
    """Le pipeline transcrit-il à distance ? (`transcribe.transcribe` aiguille sur ce booléen.)"""
    return settings().distant


def save_config(*, mode: str, provider: str, url: str = "", model: str = "", key: str | None = None) -> dict:
    """Écrit le réglage et rend la vue pour l'écran. Les autres clés du fichier sont conservées.

    `key=None` (ou vide) garde la clé déjà enregistrée : le back-office ne la reçoit jamais en
    clair, il renvoie le masque tel quel. Une clé fournie remplace l'ancienne.
    """
    data = {
        **config(),
        "mode": mode if mode in MODES else DEFAULT_MODE,
        "provider": provider,
        "url": url.strip(),
        "model": model.strip(),
    }
    nouvelle = (key or "").strip()
    if nouvelle:
        data["key"] = nouvelle
    elif "key" not in data:
        data["key"] = ""
    _FILE.write({k: data[k] for k in CONFIG_KEYS if k in data})  # la clé y est : fichier en 600
    return view()


def live_key() -> str:
    """Key of the provider that transcribes a live khutba (Gladia): environment first, then the same private file."""
    return _text(os.environ.get("SADA_LIVE_TRANSCRIPTION_KEY")) or _text(config().get("live_key"))


def save_live_key(key: str) -> None:
    """Replaces the key of the live provider; "" removes it."""
    data = {**config(), "live_key": key.strip()}
    _FILE.write({k: data[k] for k in CONFIG_KEYS if k in data})


def view() -> dict:
    """Ce que l'écran Réglages montre : jamais la clé, seulement « définie / non définie »."""
    s = provider_settings()  # the provider fields of the screen: the GPU executor has its own block
    preset = PROVIDERS.get(s.provider)
    return {
        "mode": s.mode,
        "executor": settings().executor,
        "gpu": gpu_executor.view(),
        "provider": s.provider,
        "url": s.url if (s.provider == CUSTOM or s.url != (preset.url if preset else "")) else "",
        "model": s.model,
        "has_key": bool(s.key),
        "has_live_key": bool(live_key()),
        "label": settings().label(),
        "price_per_hour": preset.price_per_hour if preset and settings().executor == "remote" else None,
        "providers": [
            {"key": k, "label": p.label, "url": p.url, "model": p.model, "price_per_hour": p.price_per_hour}
            for k, p in PROVIDERS.items()
        ],
    }


# --------------------------------------------------------------------------- découpage / recollage


def chunk_seconds() -> float:
    """Target chunk length: `SADA_TRANSCRIPTION_CHUNK_S`, else `MAX_CHUNK_S`."""
    try:
        wanted = float(os.environ.get("SADA_TRANSCRIPTION_CHUNK_S") or MAX_CHUNK_S)
    except ValueError:
        wanted = MAX_CHUNK_S
    return wanted if wanted > 0 else MAX_CHUNK_S


def _pause_before(pauses: list[tuple[float, float]], low: float, high: float) -> float | None:
    """Middle of the longest pause within [low, high] (the latest one on a tie), or None."""
    best: tuple[float, float] | None = None
    for a, b in pauses:
        middle = (a + b) / 2
        if low <= middle <= high and (best is None or (b - a) >= best[0]):
            best = (b - a, middle)
    return best[1] if best else None


def chunk_plan(
    duration: float, max_bytes: int = MAX_UPLOAD_BYTES, pauses: list[tuple[float, float]] | None = None
) -> list[tuple[float, float]]:
    """(start, length) of the chunks: under the size limit, overlapping, without gaps.

    A chunk's length is bounded by the upload limit (fixed mp3 bitrate) and by the target length
    (`chunk_seconds`). Given the `pauses` of the speech (silent ranges), each cut slides back to the
    longest nearby pause: the overlap falls in a blank rather than in the middle of a word, and no
    chunk exceeds the target length.
    """
    if duration <= 0:
        return [(0.0, 0.0)]
    piece = min(chunk_seconds(), float(max_bytes) / BYTES_PER_SECOND)
    if piece <= 2 * OVERLAP_S:  # limite ridiculement basse : un seul morceau plutôt qu'aucun
        return [(0.0, duration)]
    plan = []
    start = 0.0
    while True:
        if start + piece >= duration:
            plan.append((round(start, 2), round(duration - start, 2)))
            break
        cut = start + piece - OVERLAP_S / 2  # milieu du chevauchement
        if pauses:
            snapped = _pause_before(pauses, max(start + 2 * OVERLAP_S, cut - SNAP_WINDOW_S), cut)
            cut = snapped if snapped is not None else cut
        plan.append((round(start, 2), round(cut + OVERLAP_S / 2 - start, 2)))
        start = cut - OVERLAP_S / 2
    return plan


def wav_duration(path: str) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 0.0


def cut(src: str, dst: Path, start: float, length: float) -> Path:
    """Extrait [start, start+length] du WAV en mp3 mono 16 kHz (petit et accepté partout)."""
    cmd = [
        binaries.ffmpeg(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{max(0.0, start):.2f}",
        "-t",
        f"{max(0.05, length):.2f}",
        "-i",
        src,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "48k",
        str(dst),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise TranscriptionError(_("Cannot cut the audio: {error}", error=detail.strip()[-200:])) from e
    return dst


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


SILENCE_MIN_S = 1.0  # une plage plus courte est une respiration, pas un silence d'intro
SILENCE_MARGIN_S = 0.25  # les bornes de `silencedetect` et celles du segment ne tombent pas ensemble


def silence_ranges(
    wav: str, *, level_db: float = repair.SILENT_DB, min_s: float = SILENCE_MIN_S
) -> list[tuple[float, float]] | None:
    """Plages muettes du WAV, en un seul passage ffmpeg (`silencedetect`) ; None si ffmpeg échoue.

    L'API n'a pas de détection d'activité : sur une intro sans son, Whisper écrit un générique
    au lieu de ne rien dire. Mesurer la session entière coûte un ffmpeg, contre un par segment.
    """
    cmd = [
        binaries.ffmpeg(),
        "-hide_banner",
        "-nostats",
        "-i",
        wav,
        "-af",
        f"silencedetect=noise={level_db:g}dB:d={min_s:g}",
        "-f",
        "null",
        "-",
    ]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True)
    except OSError:
        return None
    report = run.stderr or ""
    if run.returncode != 0 and "silence_start" not in report:
        return None
    out: list[tuple[float, float]] = []
    opened: float | None = None
    for line in report.splitlines():
        if "silence_start:" in line:
            opened = _num(line.split("silence_start:", 1)[1].split()[0])
        elif "silence_end:" in line and opened is not None:
            out.append((opened, _num(line.split("silence_end:", 1)[1].split()[0])))
            opened = None
    duration = wav_duration(wav)
    if opened is not None:  # le silence tient jusqu'à la fin du fichier
        out.append((opened, duration))
    if len(out) == 1 and duration > 0 and out[0][1] - out[0][0] >= duration - 1.0:
        # Tout le fichier sous le seuil : c'est un réglage de niveau (micro coupé, gain à zéro),
        # pas une intro muette. Écarter tous les segments ne dirait rien de la transcription.
        return []
    return out


def _word(item) -> dict | None:
    """Mot de l'API, ramené à la forme locale `{"w", "s", "e"}`."""
    text = _text(item.get("word") if "word" in item else item.get("w"))
    if not text:
        return None
    return {"w": text, "s": _num(item.get("start", item.get("s"))), "e": _num(item.get("end", item.get("e")))}


def _segment_words(raw: dict, top_words: list, offset: float) -> list[dict]:
    """Mots du segment, décalés au temps de la session.

    Les fournisseurs placent les mots soit dans le segment, soit à la racine de la réponse : on
    prend l'un ou l'autre, sans jamais inventer d'horodatage.
    """
    inside = raw.get("words") or []
    if not inside and top_words:
        a, b = _num(raw.get("start")), _num(raw.get("end"))
        inside = [w for w in top_words if a - EPS <= _num(w.get("start")) < b + EPS]
    out = []
    for item in inside:
        w = _word(item)
        if w is not None:
            w["s"] = round(w["s"] + offset, 2)
            w["e"] = round(w["e"] + offset, 2)
            out.append(w)
    return out


def merge(payloads: list[tuple[float, dict]]) -> list[dict]:
    """Recolle les réponses des morceaux : horodatages décalés, chevauchement dédoublonné.

    Un segment déjà couvert par le morceau précédent est écarté ; un segment à cheval sur la
    coupure est ramené à ses mots non encore transcrits (texte reconstruit sur ces mots), pour
    qu'aucun mot ne soit dit deux fois dans les sous-titres.
    """
    out: list[dict] = []
    prev_end = 0.0
    for offset, payload in payloads:
        top_words = payload.get("words") or []
        raws = payload.get("segments") or []
        for index, raw in enumerate(raws):
            start = offset + _num(raw.get("start"))
            end = offset + _num(raw.get("end"))
            text = _text(raw.get("text"))
            words = _segment_words(raw, top_words, offset)
            if end <= prev_end + EPS:  # entièrement dans le chevauchement déjà transcrit
                continue
            if start < prev_end - EPS:
                kept = [w for w in words if w["e"] > prev_end + EPS]
                if kept and out:
                    # Un mot que le morceau précédent vient de dire n'est pas redit : les deux
                    # transcriptions n'accordent pas leurs horodatages à la coupure.
                    kept = _sans_redite(kept, out[-1].get("words") or [], prev_end + 0.6)
                if words and not kept:
                    continue  # tout ce segment était déjà transcrit par le morceau précédent
                if kept:
                    words = kept
                    text = " ".join(w["w"] for w in words)
                    start = words[0]["s"]
                else:
                    start = prev_end
                    if out and text and _same(text, out[-1]["text"]):
                        continue  # même phrase redite à la coupure, sans mots pour la trancher
            text = _text_from_words(text, words)
            if not text and not words:
                continue
            if end - start <= 0:
                continue
            seg = {
                "start": round(start, 2),
                "end": round(end, 2),
                "text": text,
                "avg_logprob": _logprob_of(raw),
            }
            # Les deux scores du `verbose_json` qui disent « je n'entends rien » et « je me
            # répète » : ils servent à écarter les hallucinations (voir `repair.invented`).
            for key in ("no_speech_prob", "compression_ratio"):
                if raw.get(key) is not None:
                    seg[key] = round(_num(raw.get(key)), 3)
            if words:
                seg["words"] = words
            if index in (0, len(raws) - 1):
                seg["chunk_edge"] = True  # where Whisper recites its prompt (`repair.echoes_prompt`)
            out.append(seg)
            prev_end = max(prev_end, end)
    return out


def _text_from_words(text: str, words: list[dict]) -> str:
    """Segment text, taken from the words when the provider's text is a mutilated remainder of them.

    Groq sometimes returns a segment whose text lost its accented letters, apostrophes and Arabic
    ("est qu te le fait reconna") while the timestamped words are intact: they come from the same
    decoding, and they are what the subtitles show.
    """
    joined = " ".join(w["w"] for w in words)
    return joined if joined and len(text) < 0.8 * len(joined) else text


def _same(a: str, b: str) -> bool:
    return " ".join(a.lower().split()) == " ".join(b.lower().split())


def _sans_redite(words: list[dict], previous: list[dict], limit: float) -> list[dict]:
    """Ôte la tête de `words` qui répète la queue de `previous` (mots déjà dits avant la coupure)."""
    n = 0
    while (
        n < len(words) and n < len(previous) and words[n]["s"] <= limit and _same(words[n]["w"], previous[-1 - n]["w"])
    ):
        n += 1
    return words[n:]


def _logprob_of(raw: dict) -> float | None:
    lp = raw.get("avg_logprob")
    return round(_num(lp), 3) if lp is not None else None


def _payload_text(payload: dict) -> str:
    segments = payload.get("segments") or []
    if segments:
        return " ".join(_text(s.get("text")) for s in segments if _text(s.get("text")))
    return _text(payload.get("text"))


# --------------------------------------------------------------------------- appel HTTP


def _timeout() -> float:
    try:
        return max(10.0, float(os.environ.get("SADA_TRANSCRIPTION_TIMEOUT") or DEFAULT_TIMEOUT_S))
    except ValueError:
        return DEFAULT_TIMEOUT_S


def _detail(response: httpx.Response) -> str:
    try:
        d = response.json()
    except ValueError:
        return (response.text or "")[:200]
    if isinstance(d, dict):
        err = d.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:200]
        if isinstance(err, str):
            return err[:200]
        if d.get("message"):
            return str(d["message"])[:200]
    return json.dumps(d)[:200]


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return min(MAX_BACKOFF_S, max(0.0, float(response.headers.get("retry-after", ""))))
    except (TypeError, ValueError):
        return None


def _post(s: Settings, audio: Path, fields: dict, log) -> dict:
    """Un envoi, avec réessais sur 429/5xx et sur incident réseau (jamais de repli local)."""
    url = f"{s.url}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {s.key}"} if s.key else {}
    wait = BACKOFF_S
    last = ""
    status = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with audio.open("rb") as fh:
                response = httpx.post(
                    url,
                    data=fields,
                    files={"file": (audio.name, fh, "audio/mpeg")},
                    headers=headers,
                    timeout=_timeout(),
                )
        except httpx.HTTPError as e:
            last = str(e)
            status = 0
            pause = wait
        else:
            if response.status_code < 400:
                try:
                    payload = response.json()
                except ValueError as e:
                    raise TranscriptionError(
                        _("Distant transcription: unreadable answer from {provider}", provider=s.label())
                    ) from e
                return payload if isinstance(payload, dict) else {"text": str(payload)}
            last = _detail(response)
            if response.status_code not in RETRY_STATUS:
                raise TranscriptionError(
                    _(
                        "Distant transcription refused by {provider} (HTTP {status}): {detail}",
                        provider=s.label(),
                        status=response.status_code,
                        detail=last,
                    )
                )
            status = response.status_code
            pause = _retry_after(response) or wait
        if attempt == MAX_ATTEMPTS:
            break
        log(
            _(
                "  distant transcription: HTTP {status}, attempt {attempt}/{attempts} failed — retrying in {seconds:.0f} s",
                status=status or "—",
                attempt=attempt,
                attempts=MAX_ATTEMPTS,
                seconds=pause,
            )
        )
        time.sleep(pause)
        wait = min(MAX_BACKOFF_S, wait * 2)
    raise TranscriptionError(
        _(
            "Distant transcription failed after {attempts} attempts ({provider}, HTTP {status}): {detail}",
            attempts=MAX_ATTEMPTS,
            provider=s.label(),
            status=status or "—",
            detail=last,
        ),
        status=status,
    )


def _transcribe_file(
    s: Settings, audio: Path, prompt: str, language: str | None, log, *, temperature: float = 0.0
) -> dict:
    """Un morceau : `verbose_json`, segments ET mots horodatés, langue si elle est connue."""
    fields: dict = {
        "model": s.model,
        "response_format": "verbose_json",
        # liste : httpx répète le champ, comme l'exige `timestamp_granularities` (tableau)
        "timestamp_granularities[]": ["segment", "word"],
        "temperature": f"{temperature:g}",
    }
    if language:
        fields["language"] = language
    if prompt:
        fields["prompt"] = prompt
    return _post(s, audio, fields, log)


def estimate_tokens(text: str) -> int:
    """Estimation prudente des tokens Whisper d'un texte latin ou arabe (aucun tokenizer embarqué).

    L'arabe se découpe plus fin que le latin (~2 caractères par token contre ~4) : compter les deux
    scripts séparément évite de croire qu'un glossaire arabe tient dans la fenêtre de 224 tokens.
    """
    total = 0
    for word in text.split():
        arabic = sum(1 for char in word if is_arabic_char(char))
        total += 1 + (len(word) - arabic) // 4 + arabic // 2
    return total


def glossary_prompt_enabled() -> bool:
    """Le glossaire part-il en `prompt` quand l'appelant n'en donne pas ? Non, sauf demande explicite."""
    return (os.environ.get("SADA_REMOTE_GLOSSARY_PROMPT") or "").strip().lower() in {"1", "on", "true", "yes", "oui"}


def context_prompt() -> str:
    """Context sample sent as `prompt` (see `CONTEXT_PROMPT`); empty when `SADA_REMOTE_CONTEXT_PROMPT=off`."""
    raw = (os.environ.get("SADA_REMOTE_CONTEXT_PROMPT") or "").strip()
    if raw.lower() in {"0", "off", "false", "no", "non"}:
        return ""
    return (raw or CONTEXT_PROMPT)[:PROMPT_MAX]


def default_prompt() -> str:
    """Prompt when the caller gives none: the glossary if asked for, else the context sample."""
    return prompt_text(glossary.hotwords()) if glossary_prompt_enabled() else context_prompt()


def corrected(segments: list[dict]) -> list[dict]:
    """Orthographe du glossaire appliquée au texte ET aux mots, comme le fait le transcripteur local."""
    for seg in segments:
        seg["text"] = glossary.correct(seg.get("text") or "")
        for word in seg.get("words") or ():
            word["w"] = glossary.correct(word["w"])
    return segments


def prompt_text(text: str, *, max_tokens: int = PROMPT_MAX_TOKENS) -> str:
    """Le glossaire tel qu'il part en `prompt` : coupé par termes dans la fenêtre de 224 tokens.

    Un terme n'est jamais coupé en deux (il perdrait son sens) et la liste s'arrête au dernier
    terme qui tient : la fin du glossaire est sacrifiée plutôt que l'envoi refusé.
    """
    text = _text(text)
    if not text:
        return ""
    terms = [term.strip() for term in text.split(",")] if "," in text else text.split()
    kept: list[str] = []
    used = 0
    for term in terms:
        if not term:
            continue
        cost = estimate_tokens(term) + 1  # +1 pour le séparateur
        if used + cost > max_tokens:
            break
        kept.append(term)
        used += cost
    return ", ".join(kept)[:PROMPT_MAX]


# --------------------------------------------------------------------------- reprise des passages arabes


def _warn_environment(log) -> None:
    """Warns about a language or a chunk length that will be ignored (they fall back silently)."""
    raw = (os.environ.get("SADA_TRANSCRIPTION_LANGUAGE") or "").strip()
    if raw and not code_of(raw):
        log(_("Distant transcription: SADA_TRANSCRIPTION_LANGUAGE={value} is not a known language, ignored", value=raw))
    raw = (os.environ.get("SADA_TRANSCRIPTION_CHUNK_S") or "").strip()
    if raw:
        try:
            valid = float(raw) > 0
        except ValueError:
            valid = False
        if not valid:
            log(
                _(
                    "Distant transcription: SADA_TRANSCRIPTION_CHUNK_S={value} is not a positive number, using {default:.0f} s",
                    value=raw,
                    default=MAX_CHUNK_S,
                )
            )


def _arabic_payload(payload: dict) -> bool:
    """The chunk's text is Arabic through and through (a sermon in Arabic, or an Arabic recitation)."""
    text = " ".join(_text(seg.get("text")) for seg in payload.get("segments") or []) or _text(payload.get("text"))
    return bool(text) and arabic_ratio(text) >= ARABIC_DOMINANT


def _transcribe_gated(s: Settings, piece: Path, sample: str, after_arabic: bool, log) -> tuple[dict, bool]:
    """One chunk, with the French sample unless the course is speaking Arabic.

    The sample goes with the chunk, except right after an Arabic one. Its answer corrects the
    guess: an Arabic chunk sent with the sample is sent again without it, a French one sent
    without it is sent again with it. An Arabic sermon pays one extra request, then none.
    """
    first = "" if after_arabic else sample
    payload = _transcribe_file(s, piece, first, None, log)
    if not (_text(payload.get("text")) or any(_text(seg.get("text")) for seg in payload.get("segments") or [])):
        return payload, after_arabic  # nothing said: no evidence about the language
    arabic = _arabic_payload(payload)
    if arabic and first:
        payload = _transcribe_file(s, piece, "", None, log)
    elif not arabic and not first:
        payload = _transcribe_file(s, piece, sample, None, log)
    return payload, arabic


class RemoteEngine(repair.Engine):
    """Moteur distant des passes de reprise : ffmpeg pour la plage, API pour le texte.

    Même contrat que `transcribe.LocalEngine` : la politique de reprise (`repair`) ne sait pas
    d'où vient le texte, seul l'envoi change.
    """

    # Detection only hears a short head of a range and answers by name: `recover_arabic` keeps to
    # the likelihood margin, which was its only criterion before detection existed here.
    arabic_probe = False

    def __init__(self, s: Settings, wav: str, prompt: str, log, work: Path):
        self.settings, self.wav, self.prompt, self.log, self.work = s, wav, prompt, log, work
        self.sent = 0
        self.rate_limited = False
        self.silences: list[tuple[float, float]] | None = None
        self.measured = False

    def silent(self, start: float, end: float) -> bool | None:
        """La plage est-elle entièrement muette ? Mesuré une fois, puis relu par intervalle.

        `silencedetect` ne descend pas sous le bruit de fond d'une salle : une plage marquée
        muette est un vrai silence (intro sans son, coupure de l'enregistrement), pas une pause.
        """
        if not self.measured:
            self.silences, self.measured = silence_ranges(self.wav), True
        if self.silences is None:
            return None
        return any(a - SILENCE_MARGIN_S <= start and end <= b + SILENCE_MARGIN_S for a, b in self.silences)

    def _send(self, chunk, prompt: str, language: str | None, **options) -> dict:
        """One request; after a persistent 429 nothing more is sent (the quota is gone, waiting is vain)."""
        if self.rate_limited:
            raise TranscriptionError(_("Distant transcription: rate limit reached, retries skipped"), status=429)
        try:
            return _transcribe_file(self.settings, chunk, prompt, language, self.log, **options)
        except TranscriptionError as e:
            if e.status == 429:
                self.rate_limited = True
            raise

    def chunk(self, start: float, end: float) -> Path | None:
        if end - start < 0.5:
            return None
        self.sent += 1
        return cut(self.wav, self.work / f"pass{self.sent:03d}.mp3", start, end - start)

    @telemetry.tracked("transcription", engine="remote", stage="pass")
    def transcribe(
        self,
        chunk,
        *,
        language: str | None = None,
        temperatures: tuple[float, ...] = (0.0,),
        compression_ratio_threshold: float | None = None,
    ) -> list[dict]:
        """Un envoi, au dernier cran de température : l'API ne rejoue pas la série du local.

        `compression_ratio_threshold` does not exist on the provider side and is ignored. The prompt
        is not sent with Arabic forced: a Latin prompt would push the output towards
        transliteration, which is exactly what the retry fixes. It is sent with French forced
        (`recover_french`).
        """
        payload = self._send(chunk, "" if language == "ar" else self.prompt, language, temperature=max(temperatures))
        top = payload.get("words") or []
        pieces = []
        for raw in payload.get("segments") or []:
            logprob = _logprob_of(raw)
            piece = {
                "text": _text(raw.get("text")),
                "avg_logprob": -9.0 if logprob is None else logprob,
                "start": _num(raw.get("start")),
                "end": _num(raw.get("end")),
                "words": _segment_words(raw, top, 0.0),
            }
            for key in ("no_speech_prob", "compression_ratio"):
                if raw.get(key) is not None:
                    piece[key] = _num(raw.get(key))
            pieces.append(piece)
        return corrected(pieces)

    def detect_language(self, chunk) -> tuple[str, float] | None:
        """Language the provider hears on a short chunk (`language` of the answer), no prompt.

        The answer carries a name, not a probability: the confidence is fixed. Only the first
        `DETECT_S` seconds are sent: the provider does a real transcription of what it receives,
        and a range can be 180 s long.
        """
        self.sent += 1
        head = cut(str(chunk), self.work / f"detect{self.sent:03d}.mp3", 0.0, DETECT_S)
        payload = self._send(head, "", None)
        code = code_of(payload.get("language"))
        return (code, 1.0) if code else None


def _api_language(payloads: list[tuple[float, dict]]) -> str:
    """Code ISO de la langue rendue par l'API, prise sur le morceau le plus long (le plus représentatif)."""
    best, longest = "", -1.0
    for _offset, payload in payloads:
        code = code_of(payload.get("language"))
        if not code:
            continue
        length = (
            _num(payload.get("duration"))
            or _num(payload.get("end"))
            or max((_num(seg.get("end")) for seg in payload.get("segments") or []), default=0.0)
        )
        if length > longest:
            best, longest = code, length
    return best


# --------------------------------------------------------------------------- entrée du pipeline


def transcribe(
    wav: str,
    out_json: str,
    log=print,
    arabic_retry: bool | None = None,
    hotwords: str | None = None,
    language: str | None = None,
    source: dict | None = None,
) -> dict:
    """Transcrit `wav` à distance et écrit `out_json`, dans la forme exacte du transcripteur local.

    `source` reste absent quand l'appelant ne le donne pas, comme en local : `run.py` le passe
    toujours et réaffirme la clé après coup (`res["source"] = key`), un appel direct n'a rien à
    déclarer. Un transcript sans `source` est relu sur la seule durée de l'audio (`transcript_matches`).
    """
    s = settings()
    if not s.url:
        raise TranscriptionError(_("No distant transcription address: Settings → Transcription."))
    if not s.model:
        raise TranscriptionError(_("No distant transcription model: Settings → Transcription."))
    if s.provider in PROVIDERS and not s.key:
        raise TranscriptionError(_no_key())
    # A forced language (argument, else environment) is sent with every chunk and skips the
    # per-chunk guess that turns French into Arabic letters after an Arabic quotation.
    _warn_environment(log)
    language = language or code_of(os.environ.get("SADA_TRANSCRIPTION_LANGUAGE")) or None
    duration = wav_duration(wav)
    if duration <= 0:
        raise TranscriptionError(_("Unreadable audio: {name}", name=Path(wav).name))
    # Explicit `hotwords`: sent as given (bounded); otherwise the context sample (see above).
    prompt = prompt_text(hotwords) if hotwords is not None else default_prompt()
    # The French sample is only for a course that has French: with Arabic forced, or heard on the
    # chunks below, it is not sent (it would pull Arabic speech towards French).
    sample = prompt if prompt and prompt == context_prompt() else ""
    if sample and language == "ar":
        prompt = ""
    pauses = None
    if duration > chunk_seconds():  # a single chunk has no cut to place
        pauses = silence_ranges(wav, level_db=SNAP_LEVEL_DB, min_s=SNAP_MIN_S)
        if pauses is None:
            log(_("Distant transcription: pauses not measured (ffmpeg), chunks cut at the nominal length"))
    plan = chunk_plan(duration, pauses=pauses)
    log(_("Distant transcription: {provider}", provider=s.label()))
    log(
        _(
            "Distant transcription: {count} chunk(s), {seconds:.0f} s at most, {overlap:.0f} s overlap",
            count=len(plan),
            seconds=max(length for _start, length in plan),
            overlap=OVERLAP_S,
        )
    )
    t0 = time.time()
    payloads: list[tuple[float, dict]] = []
    arabic_chunk = False  # the previous chunk was Arabic: the next one is sent without the French sample
    with tempfile.TemporaryDirectory(prefix="sada-remote-") as work:
        for i, (start, length) in enumerate(plan, 1):
            piece = cut(wav, Path(work) / f"chunk{i:03d}.mp3", start, length)
            if len(plan) > 1:
                log(
                    _(
                        "  chunk {index}/{count}: {start:.0f} s → {end:.0f} s",
                        index=i,
                        count=len(plan),
                        start=start,
                        end=start + length,
                    )
                )
            # La langue n'est transmise que si l'appelant la connaît : imposer la langue détectée du
            # premier morceau rendrait inaudible une citation arabe du second.
            if sample and language is None:
                payload, arabic_chunk = _transcribe_gated(s, piece, sample, arabic_chunk, log)
            else:
                payload = _transcribe_file(s, piece, prompt, language, log)
            payloads.append((start, payload))
        if sample and language is None and arabic_chunk and all(_arabic_payload(p) for _o, p in payloads):
            prompt = ""  # a fully Arabic session: the sample was never part of what was kept
        segs = corrected(merge(payloads))
        retry = arabic_retry_enabled() if arabic_retry is None else bool(arabic_retry)
        engine = RemoteEngine(s, wav, prompt, log, Path(work))
        # Une intro sans son fait écrire à Whisper des génériques de sous-titres (« ترجمة نانسي
        # قنقر ») : ce n'est pas la khutba. L'API n'a pas de détection d'activité, d'où la mesure
        # sur l'audio, recoupée avec les scores du fournisseur. Écartés avant la mesure de langue
        # (un générique ne pèse pas sur la langue du discours) et avant les reprises (on ne renvoie
        # pas un silence en arabe forcé).
        segs = repair.without_hallucinations(segs, engine=engine, log=log, prompt=prompt)
        # Groq rend le NOM de la langue (« English ») et se trompe sur une khutba mêlée : la langue
        # stockée est celle que mesure `language.measure` sur toute la durée, en code ISO.
        lang, prob = measure_language(segs, language or _api_language(payloads))
        res = {
            "model": s.model,
            "device": "distant",
            "compute_type": s.provider,
            "language": lang,
            "language_probability": prob,
            "duration": round(duration, 2),
            "elapsed_s": round(time.time() - t0, 1),
            "hotwords": bool(prompt) and prompt != context_prompt(),
            "segments": segs,
        }
        if source:
            res["source"] = source
        # Les mêmes passes de reprise qu'en local, avec l'API comme moteur : les plages concernées
        # sont extraites par ffmpeg et renvoyées (`language=ar` pour l'arabe, température plus
        # haute pour les boucles).
        if retry:
            res["loops_redone"] = repair.redo_loops(
                engine, segs, log=log, max_segments=repair.LOOP_RETRY_MAX, prompt=prompt
            )
            # With a context prompt Arabic already comes out in Arabic letters: only ranges in Latin
            # letters are retried (`strict`). The broad criteria (low likelihood, few words) would
            # only turn French into forced Arabic.
            res["arabic_recovered"] = repair.recover_arabic(
                engine,
                segs,
                log=log,
                max_ranges=repair.RETRY_MAX,
                language=lang,
                strict=bool(prompt) and prompt == context_prompt() and lang != "ar",
                prompt=prompt,
            )
            # Converse: after an Arabic quotation Whisper keeps the language and "translates" the
            # neighbouring French into Arabic letters. That French is retried with French forced;
            # the candidates are chosen segment by segment (`repair.recover_french`: Arabic letters
            # near French speech), not from the language of the whole course.
            res["french_recovered"] = repair.recover_french(engine, segs, log=log, prompt=prompt)
    Path(out_json).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    log(_("Transcription: {count} segments in {seconds} s", count=len(segs), seconds=res["elapsed_s"]))
    return res


def probe(timeout: float = 90.0) -> tuple[bool, str]:
    """Le fournisseur répond-il ? Envoie un court extrait généré : c'est le bouton « Tester »."""
    s = settings()
    if not s.url:
        return False, _("No distant transcription address: Settings → Transcription.")
    if not s.model:
        return False, _("No distant transcription model: Settings → Transcription.")
    if s.provider in PROVIDERS and not s.key:
        return False, _no_key()
    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="sada-remote-test-") as work:
            piece = Path(work) / "test.mp3"
            subprocess.run(
                [
                    binaries.ffmpeg(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=2",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "48k",
                    str(piece),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            payload = _transcribe_file(s, piece, "", None, lambda m: None)
    except TranscriptionError as e:
        return False, str(e)
    except (OSError, subprocess.CalledProcessError) as e:
        return False, _("Cannot build the test audio: {error}", error=str(e)[:200])
    seconds = time.time() - t0
    heard = _payload_text(payload).strip()
    if heard:
        return True, _(
            "Distant transcription answers ({model}, {seconds:.1f} s): “{heard}”",
            model=s.label(),
            seconds=seconds,
            heard=heard[:160],
        )
    return True, _(
        "Distant transcription answers ({model}, {seconds:.1f} s): no speech recognised in the generated excerpt",
        model=s.label(),
        seconds=seconds,
    )
