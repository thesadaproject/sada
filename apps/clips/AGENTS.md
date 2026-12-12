# Sadā Clips (`apps/clips/`, `sada/clips_app/`)

Application autonome « Clips & Habillage » : API FastAPI (`sada/clips_app/`), front React (`apps/clips/web/`), enveloppe Electron (`apps/clips/desktop/`). Elle fonctionne hors ligne, sans serveur Sadā, et réutilise le moteur `sada/pipeline` : il n'y en a qu'une copie, celle du serveur (`clips.py`, `habillage.py`, `binaries.py`). Règles générales : `../../AGENTS.md`.

## Commandes

```bash
npm ci                                       # racine (workspace apps/clips/web)
npm -w apps/clips/web run build              # tsc --noEmit + vite build
python apps/clips/scripts/build-backend.py   # backend figé PyInstaller dans desktop/build/backend
cd apps/clips/desktop && npm run start       # Electron en développement
cd apps/clips/desktop && npm run dist:win    # ou dist:mac:arm64, dist:mac:x64
```

Les binaires ffmpeg se récupèrent par `npm run fetch:ffmpeg:win` ou `fetch:ffmpeg:mac` (dans `desktop/`).

## Pièges

- Un seul moteur : `sada/clips_app/` ne copie rien du moteur et ne lance aucun processus lui-même (ffmpeg, ffprobe, couleurs de la mosquée via `clips.brand_of`, polices via `sada.paths`). Un besoin de plus se règle dans `sada/pipeline`, pour le serveur et l'application à la fois ; `tests/test_clip_engine_shared.py` le vérifie.
- Les binaires ffmpeg sont cherchés par `sada/pipeline/binaries.py` : `SADA_CLIPS_FFMPEG` (posé par Electron avec la copie livrée), puis le PATH. Aucune commande du moteur n'appelle `ffmpeg` par son nom nu.
- Le workflow `clips-desktop.yml` se déclenche sur `sada/clips_app/**`, `sada/pipeline/binaries.py`, `sada/pipeline/clips.py`, `sada/pipeline/habillage.py`, `sada/paths.py`, `apps/clips/**` et `packages/ui/**` : changer l'un d'eux construit les installeurs.
- Une publication d'installeurs se fait sur un tag `clips-v*`.
- Ne pas committer `desktop/build/backend`, `desktop/build/ffmpeg`, `desktop/dist`, `web/dist` (ignorés).
- Les tests de l'API vivent dans `tests/` (`test_clips_app_e2e.py`, `test_clips_manuels.py`, `test_clips_sada_upload.py`) et tournent avec la suite principale.
