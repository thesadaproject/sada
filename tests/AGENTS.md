# Tests (`tests/`)

Suite pytest (Python 3.14). Règles générales : `../AGENTS.md`. Détails ORM/Postgres et vérifications HTTP/visuelles : `../docs/agents/tests-orm-postgres.md`, `../docs/agents/dev-et-tests.md`.

```bash
npm ci && npm run build            # prérequis : web/dist
.venv/bin/python -m pytest -q
```

- Fixtures dans `conftest.py` (`env_base`, `env`, `rows`, `one`, `count`, `update`, `set_user`…) : ne pas les réimporter, pas de SQL en texte.
- `SADA_SEMANTIC_SEARCH=0` et `SADA_STUDIO_WATCH_S=0` par défaut (pas d'embeddings ni de réseau externe).
- Ne régénérer `state_trace*_golden.json` que si le changement d'états est voulu.
- Données fictives uniquement (« Mosquée Exemple »).
