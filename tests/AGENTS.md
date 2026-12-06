# Tests (`tests/`)

Suite pytest (`testpaths = ["tests"]` dans `pyproject.toml`), Python 3.14. Règles générales : `../AGENTS.md`.

```bash
npm ci && npm run build            # prérequis : web/dist (test_routes)
.venv/bin/python -m pytest -q      # tout (plusieurs minutes)
.venv/bin/python -m pytest -q tests/test_settings.py   # un fichier, pour itérer
```

Avant de pousser, relancer la suite complète.

## Conventions

- Les fixtures partagées sont dans `conftest.py` (`env_base` construit une fois par session, `env` en donne une copie isolée à chaque test ; helpers `rows`, `one`, `count`, `update`, `set_user`…). Ne pas les réimporter, ne pas écrire de SQL en texte dans un test.
- Jamais le vrai modèle d'embeddings ni de réseau externe : `SADA_SEMANTIC_SEARCH=0` et `SADA_STUDIO_WATCH_S=0` sont posés par défaut.
- Les erreurs de validation de l'API renvoient 422.
- `state_trace_golden.json` et `state_trace_custom_golden.json` figent la trace d'états du direct ; ne les régénérer que si le changement de comportement est voulu.
- Un changement de `models.py` exige sa migration ; `test_migrations.py` compare les deux.
- `test_i18n_front.py` lit `web/src/i18n.ts` : parité fr/en obligatoire.
- Données fictives uniquement : « Mosquée Exemple », jamais un nom réel.
