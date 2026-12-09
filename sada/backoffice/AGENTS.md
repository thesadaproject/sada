# Back-office (`sada/backoffice/`) et pipeline (`sada/pipeline/`)

Code Python du serveur FastAPI et du traitement après direct. Règles générales : `../../AGENTS.md`.

## Points d'entrée

- `python -m sada.backoffice <commande>` (`__main__.py`) : `create-admin`, `create-user`, `mosque`, `import`, `replays`, `search-index`, `fetch-engine`, `serve`. Mot de passe demandé au clavier, ou `--password-stdin`.
- `asgi.py` expose `app` (entrée `[tool.fastapi]`) ; `app.py` assemble l'application (`create_app`) et la constante `DOCUMENTS` dont dérivent les routes `/docs/...`.
- `api/` : un module par domaine (`session`, `sermons`, `clips`, `settings`, `regie`, `studio`, `prayer`, `public`, `platform`…) sous `/api/v1`. Routes internes pour le moteur : `/internal/*` (`internal.py`).
- Pipeline lancé à la main : `python -m sada.pipeline.run`. Ses réglages d'interface passent par un fichier (`data/pipeline.json`, `SADA_PIPELINE_CONFIG`), pas par la base : précédence option > `SADA_CLIPS` > fichier > défaut.

## Base de données

- Schéma : `models.py` (SQLAlchemy `MetaData` + `Table`). Accès : `orm.py` ; toute requête en SQLAlchemy Core. Le SQL texte hérité est migré module par module.
- Migrations : Alembic, dans `schema/versions/NNNN_*.py`. Après un changement de `models.py` : `uv run python -m sada.backoffice.migrations revision "ce qui change"`, relire le fichier généré, le committer. `db.init()` met toute base au niveau `head` au démarrage et refuse une base plus récente que le code.
- Un test reconstruit une base par les migrations et la compare aux modèles : une migration oubliée fait échouer la CI.
- Khutbas et dars partagent la table `khutbas` (colonne `kind`, vide = khutba) : toute liste doit filtrer sur `kind`.

## Règles d'API

- Droits : `Ctx.require("...")` côté serveur ; le front lit `session.user.permissions` (pas de seconde matrice).
- `Ctx.body()` aplatit tout non-`str` en `""` : pour un corps imbriqué, utiliser `await ctx.raw_body()`.
- Listes : `limit` par défaut 20, plafonné à 200, `total` renvoyé en plus de `count`. Filtrer côté serveur ; compteurs d'onglets pris sur le périmètre de l'utilisateur.
- Toute lecture réseau faite pendant le rendu d'une page est bornée ou servie depuis un cache (`live.status_cached`).
- États visibles : un état (traitement, échec, régénération) est renvoyé par la requête de l'entité sous forme d'objet `state` (`states.py`), avec des clés stables ; les libellés sont dans le front.
- Nouvel onglet de Réglages : à déclarer dans `SECTIONS` (serveur) **et** dans `tests/test_settings.py::test_les_sections_sont_annoncees`.
- Documentation servie aux humains : jamais un `.md` brut ; passer par `docpage.py` (HTML) et ajouter une entrée à `DOCUMENTS`, pas une route.

## Jetons

Deux jetons distincts : jeton de commande (en-tête `X-Token`, back-office vers orchestrateur) et jeton interne (`data/internal.token`, en-tête `X-Internal-Token`, orchestrateur vers back-office). « Orchestrateur injoignable » alors qu'il tourne signifie presque toujours un jeton de commande différent d'un côté. Ne jamais afficher ni journaliser `SADA_DATABASE_URL` ni un jeton.

## Studio (côté serveur)

Jetons courts WHIP, appairage et horaires des postes, incidents : `studio_*.py`, décrits dans `docs/studio-whip.md` et `docs/studio-devices.md`. L'application Sada Studio est dans le dépôt `sada-studio`.

Écrans récepteurs (Sada Screen, lecture seule, identifiant `sscr_`) : `screen_devices.py` et `api/screen.py`, décrits dans `docs/screen-receiver.md`. L'appairage réutilise la machine d'états de `studio_devices` (`PairingKind`).

## Pipeline : pièges

- `traitement.py` traite les directs de moins de 48 h, un sous-processus à la fois ; un échec n'est relancé qu'à la main (`POST /api/v1/traitements/relancer`).
- Un service utilisateur systemd n'hérite pas du PATH de connexion : `_env()` y ajoute le dossier de ffmpeg.
- GPU (Whisper) : `SADA_CUDA_LIBS` indique les bibliothèques CUDA ; l'image Docker n'en embarque pas, la transcription y tourne sur CPU ou à distance.
- Habillage vidéo : rendu par segments, jamais lancé automatiquement par le traitement ; vérifier qu'aucun rendu n'est `en_cours` avant de redéployer.
- `ffprobe -of csv=p=0` peut finir par une virgule : découper sur `,` avant `float()`.
- Modèle de langue (traduction, résumé) : réglé hors dépôt, dans `data/llm.json` de chaque instance ; ne jamais committer de clé.
