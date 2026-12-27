# Sadā : guide pour agents et contributeurs

Sadā (صدى) diffuse et traite la khutba du vendredi (AGPL-3.0, `thesadaproject/sada`, branche `main`). Guides dédiés : `sada/backoffice/AGENTS.md`, `web/AGENTS.md`, `apps/clips/AGENTS.md`, `deploy/AGENTS.md`, `tests/AGENTS.md`. Références détaillées : `docs/agents/` (`dev-et-tests.md`, `architecture-et-ui.md`, `direct-et-stockage.md`, `ecrans-et-docs.md`, `pipeline-et-medias.md`, `tests-orm-postgres.md`, `windows-et-installation.md`).

Sada Studio vit dans `sada-studio` (seul son côté serveur est ici). L'infrastructure hébergée n'est pas documentée dans ce dépôt public.

## Décision définitive : le Studio compose l'image, jamais l'orchestrateur

Scènes, gabarit, transitions, logo, QR, bandeau, verset, coupure du micro : tout est composé **une seule fois, dans Sada Studio**. Le back-office tient l'état, l'orchestrateur suit le programme, relaie et enregistre. **Ne jamais remettre de composition dans l'orchestrateur** (calque, incrustation, filtre, coupure du son), même « pour une mosquée sans Studio » : ce choix a déjà été défait plusieurs fois. `tests/test_relay_only.py` le vérifie. Une source sans Studio (OBS) est relayée telle quelle, prière comprise. Si une tâche semble l'exiger, s'arrêter et demander au mainteneur. Raisons et historique : [`docs/decisions/0001-the-studio-composes.md`](docs/decisions/0001-the-studio-composes.md).

## Mise en route et vérifications

```bash
make setup
npm ci && npm run build
uvx ruff@0.17.5 check . && uvx ruff@0.17.5 format --check .   # 120 colonnes
npm run lint                                                    # oxlint --deny-warnings
.venv/bin/python -m pytest -q                                   # suite complète avant push
npm -w @sada/ui run typecheck && npm -w @sada/ui run test      # si packages/ui change
```

- Imposer `--python 3.14` avec `uv` (`onnxruntime` n'a pas de roue 3.15 ; la CI n'éprouve que 3.14).
- `--db` précède la sous-commande (`python -m sada.backoffice --db /tmp/essai.db serve --port 8774`).
- `web/dist` doit être construit **avant** `pytest`, jamais en parallèle (`npm run build` vide `web/dist` et casse `test_routes`).

## Conventions et pièges

- Titre de PR et commits en Conventional Commits anglais (`release-please` génère version et `CHANGELOG.md` — ne pas éditer `CHANGELOG.md` ni `version.txt` à la main). Jamais de fusion sans CI verte (PR `release-please` comprise ; « no checks reported » ≠ vert). Corps de PR court.
- Code, identifiants et commentaires en anglais. Textes visibles via i18n (`sada/locales/` : fr, ar ; `web/src/locales/` : fr, en).
- Ne jamais nommer une variable `_` : masque la fonction de traduction `_()`.
- Requêtes base : SQLAlchemy Core sur les `Table` de `models.py`, jamais de SQL texte. Tout changement de `models.py` exige sa migration Alembic (vérifié par `test_migrations.py`).
- `Invalid` renvoie 422, pas 400. Multi-mosquées : tout est cloisonné par mosquée.
- Valeurs reprises par Sada Studio (variables de gabarit, transitions, décompte, sourates, slug) : `python -m sada.studio_contract` régénère `contract/studio.json`, à recopier dans `sada-studio` (`npm run contract:update`).
- Données fictives uniquement (« Mosquée Exemple », slug `exemple`) ; aucun chemin de machine ni nom réel.
- Pas d'assistant IA intégré à l'interface (`docs/fr/agent-gabarit-ecrans.md`).
- Relancer le serveur après ajout de route (tuer par PID, pas `pkill -f`). Compatibilité Windows pour le poste du direct (cp1252, pas de symlink de dossier sans droits admin).
