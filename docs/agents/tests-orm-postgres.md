# Tests, ORM SQLAlchemy et PostgreSQL

Règles générales : [`../../AGENTS.md`](../../AGENTS.md), [`../../tests/AGENTS.md`](../../tests/AGENTS.md).

## SQLAlchemy Core et fixtures

- Aucun SQL texte dans l'application ni dans les tests : passer exclusivement par les `Table` de `sada/backoffice/models.py` et les helpers ORM de `tests/conftest.py` (`rows`, `one`, `count`, `update`, `set_user`, `audit_rows`...).
- Réutiliser `env_base` (portée session : schéma, mosquée, comptes Argon2, run de référence) et `env` (copie isolée par test) au lieu de reconstruire un environnement complet dans chaque test.
- Tout changement de `models.py` exige sa migration Alembic (`uv run python -m sada.backoffice.migrations revision "description"`), contrôlée par `tests/test_migrations.py`. `db.init()` migre vers `head` et refuse une base plus récente que le code.
- `conftest.py` force `SADA_SEMANTIC_SEARCH=0`, `SADA_STUDIO_WATCH_S=0` et `SADA_TILAWA=0` par défaut (`tests/test_search.py` utilise `FakeModel`).

## Lancer la suite sur PostgreSQL

- Image recommandée pour les tests locaux : `pgvector/pgvector:pg17` lancée avec `-c max_locks_per_transaction=256` (l'image CloudNativePG ne démarre pas seule sans son opérateur ; les deux fournissent `vector` et `unaccent`).
- Chaque test crée son propre schéma `t_*`, supprimé en fin de session dans une transaction par schéma (une transaction unique dépasse `max_locks_per_transaction`).
- Les extensions `vector` et `unaccent` vivent dans le schéma `public`, hors du `search_path` du tenant : qualifier le type et l'opérateur (`"public".vector(384)`, `OPERATOR("public".<=>)`) en récupérant le schéma via `models.pg_extension(conn, name)`.
- Toujours confirmer que le run tourne réellement sur PostgreSQL (création de schémas `t_*`, durée nettement plus longue que sur SQLite) plutôt qu'un repli silencieux sur SQLite.
- Ne pas laisser `export SADA_DATABASE_URL=...` dans un shell persistant (les commandes CLI suivantes viseraient la base de test) : préfixer la commande unique ou nettoyer avec `env -u SADA_DATABASE_URL`.
