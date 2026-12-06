# Front (`web/`, `packages/ui/`, `packages/public/`)

Monorepo npm (workspaces du `package.json` racine : `web`, `packages/ui`, `packages/public`, `apps/clips/web`). Lancer `npm ci` et les scripts à la racine ou avec `npm -w`. Règles générales : `../AGENTS.md`.

## Projets

- `web/` : console React 19 + TypeScript + React Router 7 + Redux Toolkit + `react-i18next` + Tailwind CSS 4, bâtie par Vite. Écrit `web/dist`, servi à la racine par le back-office.
- `packages/ui/` (`@sada/ui`) : design system (charte nuit/or/ivoire, composants de console, composants d'horaires). Composants de base dans `src/base.tsx`. Storybook sert au développement seulement, jamais dans l'image.
- `packages/public/` (`@sada/public`) : pages publiques (horaires de prière), construites vers `packages/public/dist`, copiées dans l'image.

## Commandes

```bash
npm ci                                  # racine
npm run lint                            # oxlint --deny-warnings (web)
npm run build                           # web (tsc -b + vite) puis @sada/public
npm -w web run dev                      # http://127.0.0.1:5173, relais vers le back-office sur 8774
npm -w web run test                     # vitest
npm -w @sada/ui run typecheck && npm -w @sada/ui run test
npm -w @sada/ui run storybook           # port 6006
```

Pour `dev`, un back-office tourne en parallèle : `python -m sada.backoffice --db <base> serve --port 8774`.

## Règles

- `BrowserRouter` sans `basename`, `base: '/'` dans Vite : un `basename` oublié donne une page blanche sur toute adresse directe.
- Couleurs et polices viennent des jetons (`@theme` dans `src/styles.css` : `bg-paper`, `border-line`…), jamais d'une couleur en dur. Charte « Manuscrit de nuit » : encre et or, titres EB Garamond.
- Ajouter un écran : page dans `web/src/pages/`, route dans `App.tsx`, ligne de liste en `<Link>` (des écrans ont déjà été livrés sans lien).
- Un écran ne dépasse pas ~800 px de haut (chaque `[role=tabpanel]`, aussi à 390 px de large) : onglets ou sous-onglets, un formulaire visible à la fois, aide en bulle (`role="tooltip"`) plutôt qu'en bloc ouvert. Mesurer par script (`scrollHeight`, `scrollWidth <= innerWidth`), pas à l'œil.
- Un `<button>` sans `type` dans un `<form>` le soumet : `Btn`, `Tabs` et `Segmented` posent `type="button"`. Un bouton inactif est neutre et plat, pas une couleur délavée.
- Tout `.map` sur une valeur venue du serveur passe par `liste()`/`libelles()` de `format.ts` (la forme d'une liste peut changer entre deux versions).
- Aucune clé i18n ne doit s'afficher : parité fr/en vérifiée par `tests/test_i18n_front.py` (qui lit `i18n.ts` comme du texte). Pour une valeur ouverte, `t(cle, { defaultValue })`.
- Un écran React n'arrive qu'avec son API d'écriture complète ; pas de travail jetable.
- Mobile : vérifier à 390 et 768 px, Chromium et WebKit (Playwright).
- Une image `blob:` exige `img-src 'self' data: blob:` dans la CSP (`sada/backoffice/app.py`).
