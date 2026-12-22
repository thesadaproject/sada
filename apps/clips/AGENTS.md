# Sadā Clips (`apps/clips/`, `sada/clips_app/`)

Application hors ligne réutilisant le moteur `sada/pipeline`. Règles générales : `../../AGENTS.md`.

## Commandes

```bash
npm -w apps/clips/web run build
python apps/clips/scripts/build-backend.py
cd apps/clips/desktop && npm run start       # ou dist:win, dist:mac:arm64, dist:mac:x64
```

Binaires ffmpeg : `npm run fetch:ffmpeg:win|mac` dans `desktop/`.

## Pièges

- Un seul moteur : `sada/clips_app/` ne duplique rien et ne lance aucun processus lui-même (`tests/test_clip_engine_shared.py`).
- Binaires ffmpeg résolus par `sada/pipeline/binaries.py` (`SADA_CLIPS_FFMPEG`, puis PATH) : jamais d'appel `ffmpeg` nu.
- `clips-desktop.yml` reconstruit les installeurs sur tout changement de `sada/clips_app/**`, `sada/pipeline/{binaries,clips,habillage}.py`, `sada/paths.py`, `apps/clips/**`, `packages/ui/**`. Release sur tag `clips-v*`.
