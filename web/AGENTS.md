# Front (`web/`, `packages/ui/`, `packages/public/`)

Monorepo npm (lancer à la racine ou avec `npm -w`). Règles générales : `../AGENTS.md`. Détails UI, états, captures et mobile : `../docs/agents/architecture-et-ui.md`, `../docs/agents/dev-et-tests.md`.

## Commandes

```bash
npm run lint
npm run build
npm -w web run dev    # 127.0.0.1:5173 -> back-office 8774
npm -w web run test
npm -w @sada/ui run typecheck && npm -w @sada/ui run test
```

## Pièges et règles

- `BrowserRouter` sans `basename` et `base: '/'` dans Vite (un `basename` oublié donne une page blanche sur URL directe).
- Jetons `@theme` (`src/styles.css`) uniquement, jamais de couleur en dur. Storybook reste hors image.
- Nouvel écran : page dans `web/src/pages/`, route dans `App.tsx`, et `<Link>` depuis la liste.
- Hauteur <= ~800 px par `[role=tabpanel]` (aussi à 390 px) : onglets, un formulaire visible à la fois, aide en `role="tooltip"`. Mesurer par script (`scrollHeight`, `scrollWidth <= innerWidth`).
- `<button>` dans `<form>` : poser `type="button"` (`Btn`, `Tabs`, `Segmented` le font). Bouton inactif neutre et plat.
- Tout `.map` sur donnée serveur passe par `liste()`/`libelles()` de `format.ts`.
- Parité i18n fr/en vérifiée par `tests/test_i18n_front.py` (lit `src/locales/*.ts` comme texte). Valeur ouverte : `t(cle, { defaultValue })`.
- Image `blob:` : exige `img-src 'self' data: blob:` dans la CSP (`sada/backoffice/app.py`).
- Mobile : vérifier à 390 et 768 px (Chromium + WebKit). Un écran React arrive avec son API d'écriture complète.
