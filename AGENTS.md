# Sadā : guide pour agents et contributeurs

Sadā (صدى) diffuse automatiquement la khutba du vendredi d'une mosquée, puis la traite (transcription, versets, traductions, extraits). Licence AGPL-3.0, mainteneur : Nabil (@Bilnaa). Dépôt : `thesadaproject/sada`, branche `main`.

Ce fichier est court. Le détail est dans les `AGENTS.md` des sous-dossiers et dans `docs/`.

## Carte du dépôt

| Dossier | Contenu | Guide |
|---|---|---|
| `sada/` | moteur du direct : orchestrateur, encodeur, scènes, sources, horaires de prière | ce fichier |
| `sada/backoffice/` | back-office FastAPI : API JSON `/api/v1`, base de données, auth, traitement | `sada/backoffice/AGENTS.md` |
| `sada/pipeline/` | traitement après direct (Whisper, versets, LLM, extraits, habillage) | `sada/backoffice/AGENTS.md` |
| `sada/clips_app/` | API de l'application autonome Sadā Clips | `apps/clips/AGENTS.md` |
| `web/` | front React de la console, servi à la racine par le back-office | `web/AGENTS.md` |
| `packages/ui/`, `packages/public/` | design system `@sada/ui` ; pages publiques d'horaires | `web/AGENTS.md` |
| `apps/clips/` | Sadā Clips : front et application Electron | `apps/clips/AGENTS.md` |
| `deploy/` | exemples d'auto-hébergement (Helm, Docker), préproduction locale | `deploy/AGENTS.md` |
| `tests/` | suite pytest (une centaine de fichiers) | `tests/AGENTS.md` |
| `docs/` | guides pour les mosquées (`fr/`, `en/`) et notes techniques Studio | `docs/README.md` |

Sada Studio (application de poste qui publie en WHIP) vit dans un autre dépôt, `sada-studio`. Ici ne se trouve que son côté serveur (`sada/backoffice/studio_*.py`, `docs/studio-*.md`). L'infrastructure de la version hébergée n'est pas documentée dans ce dépôt public.

## Architecture en une minute

- Deux programmes issus de la même image : le back-office (`python -m sada.backoffice serve`, port 8090) et un orchestrateur par mosquée (`python -m sada.orchestrator`, port 8088) qui pilote l'encodeur ffmpeg.
- Le relais MediaMTX reçoit l'entrée (RTMP, SRT ou WHIP) ; l'orchestrateur lit en RTSP et diffuse vers les destinations. Voir `docs/en/orchestrator.md`.
- Le back-office ne rend aucune page : API JSON `/api/v1` (CSRF dans l'en-tête `X-CSRF`), médias, puis le SPA React à la racine.
- Base : SQLite en local, PostgreSQL en production (`SADA_DATABASE_URL`). Schéma décrit par SQLAlchemy (`models.py`) et migré par Alembic.
- Multi-mosquées : tout est cloisonné par mosquée (tests `test_tenant_isolation.py`, `test_multi_tenant.py`).

## Mise en route locale

```bash
make setup                      # uv venv .venv + installation éditable
npm ci && npm run build         # front dans web/dist (obligatoire avant pytest)
.venv/bin/python -m sada.backoffice create-admin --username admin
.venv/bin/python -m sada.backoffice --db /tmp/essai.db serve --port 8774
```

- Avec `uv`, imposer `--python 3.14` : sans cela uv peut choisir 3.15, pour lequel `onnxruntime` (via faster-whisper) n'a pas de roue, et l'installation échoue. `requires-python` vaut `>=3.10`, mais la CI et l'image n'éprouvent que 3.14.
- `--db` est une option globale : elle précède la sous-commande.
- `tools/mediamtx.sh` lance le relais (binaire `tools/bin/mediamtx`, non versionné).
- ffmpeg est requis pour toute vérification réelle du direct ou du pipeline.

## Vérifier avant de pousser

La CI (`.github/workflows/ci.yml`) échoue sur chacune de ces commandes ; les lancer toutes :

```bash
uvx ruff@0.17.5 check . && uvx ruff@0.17.5 format --check .   # version épinglée, 120 colonnes
npm run lint                                                    # oxlint --deny-warnings (front)
npm run build                                                   # avant pytest, jamais pendant
.venv/bin/python -m pytest -q                                   # suite complète, plusieurs minutes
npm -w @sada/ui run typecheck && npm -w @sada/ui run test      # si packages/ui change
```

Avant un push sur `main`, lancer la suite complète, jamais un `-k` filtré. Tests Python sur 3.14 seul.

## Conventions

- Branche + pull request, jamais de push direct sur `main`. Une PR par sujet. Fusion en squash.
- Titre de PR et commits en Conventional Commits anglais (`feat:`, `fix:`, `chore:`) : release-please en tire le numéro de version et `CHANGELOG.md`. Ne pas éditer `CHANGELOG.md` ni `version.txt` à la main.
- Corps de PR en anglais, court : quoi, pourquoi, comment c'est vérifié. Contributions externes : phrase du CLA dans la description (voir `CONTRIBUTING.md`).
- Code, identifiants, clés JSON et commentaires en anglais. Textes visibles via i18n (`sada/locales/`, `web/src/i18n.ts`) : français par défaut, anglais, arabe en RTL.
- Aucun chemin de machine ni nom de mosquée réelle dans l'interface, les tests, les exemples ou les commits (l'exemple est « Mosquée Exemple », slug `exemple`).
- Ne jamais nommer une variable `_` : elle masque la fonction de traduction `_()`.
- Préférer une bibliothèque standard à du code maison. Une requête de base = SQLAlchemy Core sur les `Table` de `models.py`, jamais de SQL en texte.
- Pas d'assistant IA intégré à l'interface : la personnalisation des écrans passe par un document que la mosquée donne à son propre assistant (`docs/fr/agent-gabarit-ecrans.md`).

## Pièges connus

- Pytest exige `web/dist` construit (`test_routes`) ; `npm run build` en parallèle vide `web/dist` et fait échouer les tests SPA (« index.html does not exist »). `web/dist` est ignoré par git (le `web/README.md` le dit encore versionné : c'est périmé).
- Un nouveau champ ou une nouvelle table dans `models.py` exige sa migration Alembic (`sada/backoffice/AGENTS.md`) ; un test compare modèles et migrations.
- `Invalid` renvoie 422, pas 400.
- Un serveur lancé avant l'ajout d'une route répond 404 : le relancer. Tuer l'ancien processus par PID, pas par `pkill -f` (le motif peut viser le shell lui-même).
- Windows : le poste du direct peut tourner sous Windows ; console cp1252, pas de symlink de dossier sans droits administrateur (voir `sada/installer.py`).
- Dépôt public : ne jamais committer de secret, jeton, clé de flux ni IP ; renvoyer au nom de l'entrée du coffre de mots de passe.

## Modifier ce fichier

Les `AGENTS.md` sont versionnés comme le code et modifiables par PR, par toute personne ou tout agent qui change une commande ou une règle citée ici. `CLAUDE.md` n'importe que ce fichier. Garder la racine sous 150 lignes ; le détail va dans le sous-dossier concerné.
