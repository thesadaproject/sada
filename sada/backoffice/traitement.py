"""Traitement d'après-direct, automatique : session terminée -> pipeline -> import.

Le fil du back-office parcourt les runs récents de chaque mosquée en import automatique. Toute
session terminée qui produit du contenu (tout sauf la Janaza) et n'a pas encore de transcription
part dans le pipeline, une à la fois. Le résultat est importé aussitôt.

Où le calcul tourne ne dépend pas de ce module : le pipeline transcrit à distance par défaut, et ne passe par un
GPU que si un exécuteur GPU est configuré (`pipeline.executor`, voir `tenant_config`). Qui lance `tour` non plus :
le fil du serveur, ou la commande `python -m sada.backoffice worker`, lancée à la demande (cron, Job, PC GPU).

L'état est la table `processing` (une ligne par mosquée, run et session) : {"<index>": {etat, debut, fin, erreur,
step, step_at}} (`step` : étape courante du pipeline, `step_at` : son heure de début).
etat : attente | en_cours | termine | echec. Un échec n'est pas relancé seul : le bouton « Relancer »
du back-office remet la session en attente.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import select, update

from .. import paths, runs
from ..i18n import _
from ..pipeline import binaries
from ..pipeline.output import SessionOutput
from . import db, importer, orm
from .jobs import JobStatus
from .models import Processing

FICHIER = "traitement.json"  # the former state file: read once, then renamed
FENETRE_H = 48  # runs plus anciens : historique, jamais traités d'office

#: Column of the `processing` table for each key the API and the front end read.
_COLONNES = {
    "etat": "status",
    "debut": "started_at",
    "fin": "finished_at",
    "erreur": "error",
    "step": "step",
    "step_at": "step_at",
}


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _adopter(conn, mosque: dict, run_dir: Path) -> None:
    """A state file written before the table existed: its entries are kept, the file is set aside."""
    fichier = run_dir / FICHIER
    try:
        anciens = json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for k, v in (anciens if isinstance(anciens, dict) else {}).items():
        if str(k).isdigit() and isinstance(v, dict) and not _ligne(conn, mosque, run_dir.name, int(k)):
            _maj(conn, mosque, run_dir.name, int(k), **{c: v.get(c) for c in _COLONNES if c in v})
    fichier.replace(run_dir / (FICHIER + ".imported"))


def _ligne(conn, mosque: dict, run_id: str, idx: int) -> dict | None:
    return orm.first(conn, Processing, mosque_id=mosque["id"], run_id=run_id, session_index=idx)


def lire(conn, mosque: dict, run_id: str) -> dict:
    """État de chaque session du run : `{"0": {"etat", "debut", "fin", "erreur", "step", "step_at"}}`."""
    state = db.mosque_dirs(mosque)["state"] / run_id
    if (state / FICHIER).exists():
        _adopter(conn, mosque, state)
    lignes = orm.rows(conn, select(Processing).filter_by(mosque_id=mosque["id"], run_id=run_id))
    return {str(r["session_index"]): {k: r[c] for k, c in _COLONNES.items()} for r in lignes}


def _maj(conn, mosque: dict, run_id: str, idx: int, **champs) -> None:
    """Create the session's row (waiting) or change the given fields of the existing one."""
    valeurs = {_COLONNES[k]: v for k, v in champs.items() if k != "etat" or v is not None}
    keys = ("mosque_id", "run_id", "session_index")
    orm.upsert(conn, Processing, keys, mosque_id=mosque["id"], run_id=run_id, session_index=idx, **valeurs)


def _recent(run_id: str, now: dt.datetime) -> bool:
    try:
        return now - dt.datetime.strptime(run_id, "%Y%m%d_%H%M%S") < dt.timedelta(hours=FENETRE_H)
    except ValueError:
        return False


def _runs(mosque: dict):
    state = db.mosque_dirs(mosque)["state"]
    if not state.is_dir():
        return []
    return sorted(
        (d for d in state.iterdir() if runs.RUN_RE.match(d.name) and (d / runs.SESSIONS).exists()),
        key=lambda d: d.name,
        reverse=True,
    )


def a_traiter(conn, mosque: dict, now: dt.datetime | None = None) -> list[tuple[Path, int]]:
    """(dossier du run, index) des sessions à passer dans le pipeline, la plus ancienne d'abord."""
    now = now or dt.datetime.now()
    out = db.mosque_dirs(mosque)["output"]
    todo = []
    for rd in _runs(mosque):
        etat = lire(conn, mosque, rd.name)
        try:
            data = runs.load(rd / runs.SESSIONS)
        except (OSError, ValueError):
            continue
        for s in data.get("sessions", []):
            idx = s.get("index")
            if idx is None or not runs.is_done(s) or not runs.produces_content(s):
                continue
            e = etat.get(str(idx), {}).get("etat")
            if e == JobStatus.PENDING:
                todo.append((rd, idx))
            elif (
                e is None
                and _recent(rd.name, now)
                and not SessionOutput(out / rd.name / runs.session_dir(idx)).is_transcribed()
            ):
                todo.append((rd, idx))
    return sorted(todo, key=lambda t: (t[0].name, t[1]))


def inline() -> bool:
    """Does the server itself run the post-live processing? (`SADA_PROCESSING`: `inline` by default, or `worker`.)

    With `worker`, the server only queues the sessions and `python -m sada.backoffice worker` runs them when asked
    (a cron, a Kubernetes Job, the mosque's GPU PC): the heavy work leaves the process that serves the pages.
    """
    return os.environ.get("SADA_PROCESSING", "inline").strip().lower() != "worker"


def _claim(conn, mosque: dict, run_id: str, idx: int) -> bool:
    """Take the session for this process; False when another one (server thread or worker) already runs it."""
    if _ligne(conn, mosque, run_id, idx) is None:
        _maj(conn, mosque, run_id, idx)  # creates the row, waiting
    res = conn.execute(
        update(Processing)
        .where(
            Processing.mosque_id == mosque["id"],
            Processing.run_id == run_id,
            Processing.session_index == idx,
            Processing.status != JobStatus.RUNNING.value,
        )
        .values(
            status=JobStatus.RUNNING.value,
            started_at=_now(),
            finished_at=None,
            error=None,
            step=None,
            step_at=None,
        )
    )
    orm.done(conn)
    return res.rowcount == 1


def traiter(conn, mosque: dict, run_dir: Path, idx: int, log=print) -> bool | None:
    """Run the pipeline on one session: True when its clips are ready, False when it failed, None when another
    process (the server's thread or a worker) already runs it."""
    out = db.mosque_dirs(mosque)["output"]
    if not _claim(conn, mosque, run_dir.name, idx):
        return None
    log(_("{run} session {session}: processing started", run=run_dir.name, session=runs.session_number(idx)))
    cmd = [
        sys.executable,
        "-m",
        "sada.pipeline.run",
        str(run_dir / runs.SESSIONS),
        "--only-session",
        str(idx),
        "--out",
        str(out),
    ]
    # Identité de la mosquée dans les clips : logo et couleurs, quand ils sont configurés.
    if (mosque.get("logo_path") or "").strip():
        from . import branding

        logo = branding.path_for(mosque)
        # les clips n'incrustent que les images matricielles : un SVG (sans convertisseur) est ignoré
        if logo.exists() and logo.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            cmd += ["--logo", str(logo)]
    for key, option in (("brand_green", "--brand-green"), ("brand_gold", "--brand-gold")):
        value = (mosque.get(key) or "").strip()
        if value:
            cmd += [option, value]
    try:
        code, sortie = _lancer(conn, mosque, cmd, run_dir, idx)
        ok = code == 0 and SessionOutput(out / run_dir.name / runs.session_dir(idx)).is_transcribed()
        if not ok:
            raise RuntimeError(_resume_erreur(sortie, code))
        importer.import_run(conn, mosque, run_dir.name, log=log)
    except Exception as e:  # noqa: BLE001 — l'échec est montré dans le back-office
        conn.rollback()
        _maj(conn, mosque, run_dir.name, idx, etat=JobStatus.FAILED.value, fin=_now(), erreur=str(e)[:300])
        log(_("{run} session {session}: failed: {error}", run=run_dir.name, session=runs.session_number(idx), error=e))
        return False
    _maj(conn, mosque, run_dir.name, idx, etat=JobStatus.DONE.value, fin=_now(), erreur=None, step=None, step_at=None)
    log(_("{run} session {session}: clips ready", run=run_dir.name, session=runs.session_number(idx)))
    return True


def _lancer(conn, mosque: dict, cmd: list[str], run_dir: Path, idx: int) -> tuple[int, str]:
    """Run the pipeline; every stage marker it prints is recorded as the session's current step."""
    from ..pipeline.run import STEP_MARKER

    env = {**_env(mosque), "SADA_REPORT_STEPS": "1"}
    tail: list[str] = []
    with subprocess.Popen(
        cmd, cwd=paths.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
    ) as p:
        for line in p.stdout or ():
            line = line.rstrip("\n")
            if line.startswith(STEP_MARKER):
                _maj(conn, mosque, run_dir.name, idx, step=line[len(STEP_MARKER) :].strip(), step_at=_now())
                continue
            tail = (tail + [line])[-40:]
    return p.returncode, "\n".join(tail)


def _env(mosque: dict | None = None) -> dict:
    """Le pipeline appelle ffmpeg par son nom : son dossier rejoint le PATH du service.

    Les réglages lus par le pipeline (extraits, modèle) sont ceux de la mosquée traitée.
    """
    env = dict(os.environ)
    if mosque:
        from . import tenant_config

        env.update(tenant_config.pipeline_env(mosque))
        # labels the pipeline's telemetry (LLM and transcription calls) with the mosque
        env["SADA_MOSQUE_SLUG"] = mosque.get("slug") or ""
    exe = binaries.find_ffmpeg()
    if exe:
        env["PATH"] = str(Path(exe).parent) + os.pathsep + env.get("PATH", "")
    return env


def _resume_erreur(sortie: str, code: int) -> str:
    lignes = [ligne.strip() for ligne in (sortie or "").splitlines() if ligne.strip()]
    return lignes[-1] if lignes else _("processing stopped (code {code})", code=code)


def reprendre(conn, mosque: dict) -> None:
    """Au démarrage : un traitement resté « en cours » a été interrompu, il repart en attente."""
    for rd in _runs(mosque):
        lire(conn, mosque, rd.name)  # adopts a state file written before the table
    conn.execute(
        update(Processing)
        .where(Processing.mosque_id == mosque["id"], Processing.status == JobStatus.RUNNING.value)
        .values(status=JobStatus.PENDING.value)
    )
    orm.done(conn)


def tour(conn, mosque: dict, log=print) -> int:
    """Traite toutes les sessions en attente de la mosquée. Renvoie le nombre traité."""
    n = 0
    for rd, idx in a_traiter(conn, mosque):
        if traiter(conn, mosque, rd, idx, log) is not None:  # None: another process took it
            n += 1
    return n


# --- Semantic index: embeddings of the transcripts, after the live
#
# Computing embeddings takes a CPU core for seconds per sermon: never while an orchestrator is on
# the air (the encoder and the VAD need the machine). The step waits: it does nothing while any
# mosque is live, and stops between two batches as soon as one starts.
LIVE_STATES = {
    "ARMED",
    "BEFORE",
    "KHUTBA",
    "PRAYER",
    "INTERMISSION",
    "ENDED",
    "JANAZA",
    "DARS",
    "DARS_END",
    "TARAWIH",
}
_download_failed_at = 0.0


def any_live(conn) -> bool:
    from sqlalchemy import select

    from . import live, orm
    from .models import Mosque

    for m in orm.rows(conn, select(Mosque).where(Mosque.orchestrator_url != "")):
        st = live.status_cached(dict(m))
        if st.get("ok") and (st.get("state") in LIVE_STATES or st.get("stream_on")):
            return True
    return False


def embed_pending(conn, log=print, is_live=None, budget_s: float = 600.0) -> int:
    """Embeds the transcript segments still without a vector. Returns how many were embedded."""
    import time

    from . import embeddings, search

    global _download_failed_at
    is_live = is_live or (lambda: any_live(conn))
    if not embeddings.enabled() or not search.pending_embeddings(conn):
        return 0
    if is_live():
        return 0
    if not embeddings.installed():
        if time.monotonic() - _download_failed_at < 3600 and _download_failed_at:
            return 0
        if not embeddings.download(log=log):
            _download_failed_at = time.monotonic()
            return 0
    model = embeddings.get()
    if model is None:
        return 0
    search.ensure_vectors(conn)
    n, t0 = 0, time.monotonic()
    while time.monotonic() - t0 < budget_s:
        if is_live():
            log(_("semantic index: paused, a live is on"))
            break
        done = search.embed_batch(conn, model)
        if not done:
            break
        n += done
    if n:
        log(_("semantic index: {n} segment(s) embedded in {s} s", n=n, s=f"{time.monotonic() - t0:.1f}"))
    return n


def mettre_en_file(conn, mosque: dict, run_id: str, idx: int = 0) -> None:
    _maj(conn, mosque, run_id, idx, etat=JobStatus.PENDING.value, erreur=None, fin=None)


def relancer(conn, mosque: dict, run_id: str, idx: int) -> None:
    rd = db.mosque_dirs(mosque)["state"] / run_id
    if not runs.RUN_RE.match(run_id) or not (rd / runs.SESSIONS).exists():
        raise FileNotFoundError(_("live not found"))
    data = runs.load(rd / runs.SESSIONS)
    s = next((s for s in data.get("sessions", []) if s.get("index") == idx), None)
    if s is None or not runs.is_done(s) or not runs.produces_content(s):
        raise ValueError(_("this session is not processed"))
    if lire(conn, mosque, run_id).get(str(idx), {}).get("etat") == JobStatus.RUNNING:
        raise ValueError(_("processing already in progress"))
    mettre_en_file(conn, mosque, run_id, idx)


def liste(conn, mosque: dict, limite: int = 10) -> list[dict]:
    items = []
    for rd in _runs(mosque):
        try:
            data = runs.load(rd / runs.SESSIONS)
        except (OSError, ValueError):
            continue
        sess = {s.get("index"): s for s in data.get("sessions", [])}
        for k, v in sorted(lire(conn, mosque, rd.name).items(), key=lambda kv: int(kv[0]), reverse=True):
            s = sess.get(int(k), {})
            items.append(
                {
                    "run": rd.name,
                    "session": int(k),
                    "label": importer.khutba_label(dict(s, index=int(k))),
                    "date": runs.run_date(rd.name),
                    "etat": v.get("etat"),
                    "debut": v.get("debut"),
                    "fin": v.get("fin"),
                    "erreur": v.get("erreur"),
                    "step": v.get("step"),
                    "step_at": v.get("step_at"),
                }
            )
            if len(items) >= limite:
                return items
    return items
