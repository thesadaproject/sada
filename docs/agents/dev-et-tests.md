# Développement, tests HTTP et vérification visuelle

Règles générales : [`../../AGENTS.md`](../../AGENTS.md).

## Boucle de qualité et CI

- La CI (`.github/workflows/ci.yml`) échoue sur :
  - `uvx ruff@0.17.5 check .` et `uvx ruff@0.17.5 format --check .` (règles `E4, E7, E9, F, I, B, UP`, 120 colonnes) ;
  - `npm run lint` (`oxlint --deny-warnings`) et `npm run build` ;
  - `.venv/bin/python -m pytest -q` (suite complète, Python 3.14 seul).
- Épingler `astral-sh/setup-uv` sur une version exacte dans les workflows (pas de tag majeur flottant).
- Python 3.15 reste bloqué tant que `onnxruntime` (dépendance de `faster-whisper`) ne publie pas de roue `cp315`. Pour migrer un jour : mettre à jour `FROM` du `Dockerfile` et la matrice `ci.yml`, construire l'image, vérifier l'import des dépendances compilées et passer toute la suite.
- `web/dist` n'est pas versionné : le reconstruire avant `pytest` (`npm run build`), jamais en parallèle (Vite vide `web/dist` pendant le build et fait échouer `test_routes`).
- Fusion : ne jamais fusionner une PR sans CI verte, **y compris une PR `release-please`** (« no checks reported » n'est pas vert). Le job `release` de `ci.yml` approuve automatiquement les runs `action_required` créés par `github-actions[bot]` ; si un run reste bloqué en `action_required`, l'approuver via `POST /actions/runs/{id}/approve` avant toute fusion.
- Ne pas réécrire l'historique de `main` pour corriger un message de commit.

## Vérification HTTP contre une instance locale

- Instance d'essai : `.venv/bin/python -m sada.backoffice --db /tmp/essai.db serve --port 8774` (`--db` précède toujours la sous-commande).
- Connexion :
  1. `GET /api/v1/login-challenge` → lire le champ `pre` ;
  2. `POST /api/v1/login` **en formulaire** (`application/x-www-form-urlencoded`, pas en JSON) avec `username`, `password`, `pre` ;
  3. Lire le champ `csrf` du corps JSON de réponse et le transmettre dans l'en-tête **`X-CSRF`** (pas `X-CSRF-Token`) sur toute requête d'écriture.
- Un serveur lancé avant l'ajout d'une route répond `404` : tuer l'ancien processus **par PID** (`kill <pid>`, jamais `pkill -f`, qui peut tuer le shell courant) avant de relancer.

## Réinitialiser un mot de passe administrateur

Les mots de passe sont hachés avec Argon2 (`sada.backoffice.auth.hash_password`) et illisibles. Pour réinitialiser sans couper le service :

```python
import secrets
import sqlalchemy as sa
from sada.backoffice import auth, models, orm

password = "-".join(
    "".join(secrets.choice("abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
    for _ in range(4)
)
with orm.engine().begin() as conn:
    uid = conn.execute(sa.select(models.users.c.id).where(models.users.c.username == "admin")).scalar_one()
    conn.execute(
        models.users.update().where(models.users.c.id == uid).values(password_hash=auth.hash_password(password))
    )
    conn.execute(models.auth_sessions.delete().where(models.auth_sessions.c.user_id == uid))
print(password)
```

Vérifier ensuite par une vraie connexion sur `POST /api/v1/login` et ne jamais écrire le mot de passe sur disque.

## Captures d'écran et vérifications mobile

- Une session est liée à l'empreinte du navigateur (`auth.ua_tag`) : réutiliser exactement le même `User-Agent` entre le login HTTP et le navigateur headless.
- Méthode CDP (Chromium `--remote-debugging-port` + `websockets`) : `Emulation.setUserAgentOverride` (même UA) → `Network.setCookie` → `Emulation.setDeviceMetricsOverride` (`1440×900`, `deviceScaleFactor=2`) avant `Page.navigate` → attendre que `document.body.innerText` dépasse ~40 caractères, puis ~1 s supplémentaire → `Page.captureScreenshot`.
- Pour déclencher un clic dans un script CDP, `element.click()` en JS est plus fiable que `Input.dispatchMouseEvent` (les éléments peuvent être hors viewport).
- Repli Playwright si aucun navigateur Playwright n'est installé : `launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])`.
- Mobile : vérifier chaque page à **390 px** et **768 px** sur **Chromium et WebKit** (copie de la base + compte de test). Contrôler `scrollWidth <= innerWidth` **et** `innerWidth == largeur demandée` (WebKit/iOS élargit le viewport au lieu de faire défiler). Causes typiques de débordement : rangée `flex-nowrap`/`shrink-0`, piste de grille `auto` élargie par un tableau ou des onglets (corriger avec `min-w-0` et un conteneur `overflow-x-auto`).
- Onglets Réglages : mesurer la hauteur réelle du formulaire (`[role=tabpanel]` → `<form>` le plus proche, `bottom + scrollY`), pas `documentElement.scrollHeight` qui est borné par le viewport.
