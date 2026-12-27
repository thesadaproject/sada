# Back-office (`sada/backoffice/`) et pipeline (`sada/pipeline/`)

Règles générales : `../../AGENTS.md`. Références détaillées : `../../docs/agents/architecture-et-ui.md`, `direct-et-stockage.md`, `ecrans-et-docs.md`, `pipeline-et-medias.md`.

## Base de données et migrations

- Après un changement de `models.py` : `uv run python -m sada.backoffice.migrations revision "ce qui change"`, relire et committer. `db.init()` migre à `head` et refuse une base plus récente que le code.
- Khutbas et dars partagent `khutbas` (colonne `kind`, vide = khutba) : toute liste filtre sur `kind`.

## Règles d'API

- Droits : `Ctx.require("...")` côté serveur ; le front lit `session.user.permissions` (pas de seconde matrice).
- `Ctx.body()` aplatit tout non-`str` en `""` : utiliser `await ctx.raw_body()` pour un corps imbriqué.
- Listes : `limit` défaut 20, max 200, renvoyer `total` en plus de `count` ; compteurs pris sur le périmètre de l'utilisateur.
- Toute lecture réseau pendant le rendu est bornée ou en cache (`live.status_cached`).
- États visibles : objet `state` (`states.py`) à clés stables ; libellés côté front.
- Nouvel onglet Réglages : déclarer dans `SECTIONS` **et** `tests/test_settings.py::test_les_sections_sont_annoncees`.
- Docs humaines : jamais un `.md` brut ; passer par `docpage.py` et `DOCUMENTS`.

## Jetons et pipeline

- Deux jetons distincts : `X-Token` (back-office → orchestrateur) et `X-Internal-Token` (`data/internal.token`, orchestrateur → back-office). « Orchestrateur injoignable » = presque toujours un `X-Token` différent. Ne jamais journaliser `SADA_DATABASE_URL` ni un jeton.
- `python -m sada.pipeline.run` lit `data/pipeline.json` (`SADA_PIPELINE_CONFIG`), précédence : option > `SADA_CLIPS` > fichier > défaut.
- `traitement.py` : directs < 48 h, un sous-processus à la fois ; échec relancé à la main (`POST /api/v1/traitements/relancer`).
- Service systemd : `_env()` ajoute le dossier de ffmpeg (PATH non hérité).
- `SADA_CUDA_LIBS` pour Whisper GPU (absent de l'image Docker).
- Habillage vidéo : jamais automatique ; vérifier qu'aucun rendu n'est `en_cours` avant redéploiement.
- `ffprobe -of csv=p=0` peut finir par une virgule : découper sur `,` avant `float()`.
- Config LLM hors dépôt dans `data/llm.json`.
