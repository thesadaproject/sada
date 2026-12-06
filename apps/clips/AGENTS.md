# Sadā Clips (`apps/clips/`, `sada/clips_app/`)

Application autonome « Clips & Habillage » : API FastAPI (`sada/clips_app/`), front React (`apps/clips/web/`), enveloppe Electron (`apps/clips/desktop/`). Elle réutilise `sada/pipeline/clips.py` et `habillage.py`. Règles générales : `../../AGENTS.md`.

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

- Le workflow `clips-desktop.yml` se déclenche sur `sada/clips_app/**`, `sada/pipeline/clips.py`, `sada/pipeline/habillage.py`, `sada/paths.py`, `apps/clips/**` et `packages/ui/**` : changer l'un d'eux construit les installeurs.
- Une publication d'installeurs se fait sur un tag `clips-v*`.
- Ne pas committer `desktop/build/backend`, `desktop/build/ffmpeg`, `desktop/dist`, `web/dist` (ignorés).
- Les tests de l'API vivent dans `tests/` (`test_clips_app_e2e.py`, `test_clips_manuels.py`, `test_clips_sada_upload.py`) et tournent avec la suite principale.
