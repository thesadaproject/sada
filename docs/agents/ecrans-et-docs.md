# Écrans, gabarits HTML et documentation servie

Règles générales : [`../../AGENTS.md`](../../AGENTS.md), [`../../sada/backoffice/AGENTS.md`](../../sada/backoffice/AGENTS.md).

## Personnalisation sans assistant IA intégré

- Ne jamais réintroduire d'assistant IA intégré dans l'interface (ni route d'assistance ni génération automatique en back-office).
- La personnalisation passe par un guide autonome (`docs/fr/agent-gabarit-ecrans.md` / `docs/en/screen-template-prompt.md`) que la mosquée fournit à son propre outil pour produire un fichier `ecrans.html` autonome (contrat JSON `#sada-screens`, aucune ressource `http://`).

## Textes des écrans

- `sada/screens.py` détient les `DEFAULTS` par écran et par champ, partagés entre le moteur et le back-office (table `screen_texts`, clé primaire mosquée/écran/champ ; un champ vide revient au défaut). Ne jamais dupliquer ces textes dans le back-office.
- L'aperçu (`POST /settings/screens/preview`) appelle `scenes.SceneRenderer` avec un instant factice pour afficher le rendu réel.
- Pour les corps JSON imbriqués (`{"screens": {...}}`), utiliser `await ctx.raw_body()` et jamais `Ctx.body()` (qui aplatit tout non-`str` en `""`).
- Un aperçu servi en `blob:` exige `img-src 'self' data: blob:` dans la CSP (`sada/backoffice/app.py`), sinon l'image reste vide (`naturalWidth = 0`) sans erreur JS.
- L'onglet Écrans tient en ~800 px grâce à une grille `sm:grid-cols-2` (`Field` accepte `className` pour placer `foot`/`foot_cours` en pleine largeur).
- Les textes ne sont relus par le moteur qu'au lancement du direct (`GET /internal/screens`) : l'indiquer après enregistrement.

## Gabarit HTML importé

- `POST /settings/screens/import` (multipart, admin, `.html`, ≤ 512 Ko) exige le bloc `#sada-screens` et les six écrans, enregistre le fichier (`data/screens/<slug>/ecrans.html`) et applique les textes via `screens.save`.
- L'aperçu passe par `/screens/<slug>/ecrans.html` (même origine, admin, en-tête `SAMEORIGIN` limité à cette route).
- `?ecran=<slot>` et `sada.backoffice.gabarit.pour_ecran()` déplacent `data-actif` sur la **copie servie** sans jamais modifier le fichier stocké. Si le slot est absent du fichier, retomber sur celui déjà actif.

## Documentation servie aux utilisateurs (`/docs`)

- Ne jamais servir un `.md` brut à un humain : toute page passe par `sada/backoffice/docpage.py` (rendu Markdown sans dépendance : titres, listes, tableaux, citations, blocs de code triples accents graves échappés, liens avec refus de `javascript:`), servie en HTML sur `/docs/<slug>` avec copie brute sur `/docs/<slug>.md`.
- `docpage.page(..., lang=...)` traduit aussi le bandeau de navigation.
- Une seule table des matières dans `sada/backoffice/app.py` (`DOCUMENTS`) génère `/docs`, `/docs/<slug>`, `/docs/en/<slug>` et leurs `.md` : ne pas créer de routes manuelles. Un document sans traduction anglaise retombe sur le français avec un avertissement explicite.
- Distinguer le mode d'emploi humain (`docs/fr/ecrans-mode-emploi.md`) du guide pour assistant (`docs/fr/agent-gabarit-ecrans.md`), et exposer dans l'API l'**URL complète** (`ctx.request.base_url`), jamais un simple nom de fichier.
