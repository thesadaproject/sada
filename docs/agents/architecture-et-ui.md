# Architecture console, états visibles, UI et multi-mosquée

Règles générales : [`../../AGENTS.md`](../../AGENTS.md), [`../../web/AGENTS.md`](../../web/AGENTS.md), [`../../sada/backoffice/AGENTS.md`](../../sada/backoffice/AGENTS.md).

## Identité et architecture front/API

- Produit renommé **Sadā (صدى)** : module `sada`, variables `SADA_*`, base par défaut `sada.db`, gabarits `#sada-screens`, DA « Manuscrit de nuit » (encre et or, titres EB Garamond, `assets/logo/sada-*.svg`, lecteur vidéo `web/src/Player.tsx`). Ne jamais afficher le mot « back-office » dans les textes visibles de l'interface.
- Le serveur ne rend aucune page HTML (Jinja2 retiré) : API JSON `/api/v1` (CSRF en en-tête `X-CSRF`), médias (`/media/clip/<id>.mp4`, `/media/sermon/<id>.mp4`), puis le SPA React servi à la racine.
- `BrowserRouter` sans `basename` et `base: '/'` dans Vite (un `basename` oublié donne une page blanche sur URL directe).
- Droits : `Ctx.require("...")` côté serveur, `session.user.permissions` côté front pour masquer les actions non autorisées (aucune seconde matrice de droits côté client).
- Ajout d'écran : page dans `web/src/pages/`, route dans `App.tsx`, et lien `<Link>` depuis la liste correspondante.
- Aucun chemin de machine dans l'interface.

## États visibles par entité

- Un état (régénération, traitement, échec de publication, habillage) ne reste jamais caché dans un onglet secondaire : la réponse API de chaque entité porte un objet `state` construit par `sada/backoffice/states.py` (`level`: `ok` / `running` / `attention` / `failed`, `code`, `since`, `stuck`, `detail`, `actions`, `children`), sans route d'agrégation globale.
- Le serveur renvoie uniquement des clés stables ; les libellés FR/EN vivent dans `states.*` (`web/src/locales/fr.ts` et `en.ts`).
- Côté front : `web/src/State.tsx` (`<State>` au-dessus des onglets, `<StateTag>` dans les listes).

## Écrans courts, formulaires et boutons

- Chaque onglet `[role=tabpanel]` doit rester court : **≤ 800 px** sur bureau (`1440×900`) et **≤ ~900 px** sur mobile (`390×844`, `getBoundingClientRect().height`, `scrollWidth == innerWidth`). Mesurer aux deux tailles (une grille `sm:grid-cols-3` de 700 px sur bureau peut atteindre 1500 px empilée à 390 px).
- Un seul formulaire visible à la fois : découper par onglets et sous-onglets (`<Tabs>` + `role="tabpanel"`, enregistrement unique). Un champ `required` caché dans un sous-onglet inactif n'est plus validé par le navigateur : valider dans le gestionnaire d'enregistrement et ramener l'utilisateur sur le bon sous-onglet avec un message.
- Un champ = une ligne : `aria-label` et bouton d'action sur la même ligne (`sm:grid-cols-[1fr_auto]`). Une grille `sm:grid-cols-2` ne fonctionne que si les champs sont enfants directs du **même** conteneur `.grid`.
- Les aides ne doivent jamais allonger une page : utiliser une bulle au survol et au focus (`group-hover` + `group-focus-within`, `role="tooltip"`), jamais un `<details>` ni un panneau ouvert.
- Journal d'audit : 8 lignes par page.
- Tout `<button>` dans un `<form>` qui ne soumet pas doit porter `type="button"` (`Btn`, `Tabs`, `Segmented` le posent par défaut).
- Bouton inactif : style **neutre et plat** (`border-line bg-paper-2 text-muted`), calculé dans le composant depuis `disabled` (pas de `disabled:opacity-45` sur une couleur d'action), accompagné d'un texte d'état à côté.

## Listes, filtres et cache réseau

- Pagination systématique (`clips`, `sermons`, `audit`) : `limit` par défaut à **20**, plafonné à **200**, avec `total` renvoyé séparément du `count` de page et compteurs d'onglets calculés sur le périmètre utilisateur.
- Toute lecture réseau pendant le rendu d'une page est bornée ou en cache (`live.status_cached(mosque, ttl, forcer)` — instantané + rafraîchissement en arrière-plan, `forcer=True` après une commande).
- Filtre de période : sélecteur alimenté par `GET /api/v1/sermons/mois` et paramètre `mois=AAAA-MM` sur `/sermons`. Ne pas réintroduire de reconnaissance de date à la frappe.
- Défense contre les changements de format d'API : tout `.map` sur une donnée serveur passe par `liste()` / `libelles()` (`web/src/format.ts`). Reproduire une ancienne forme de réponse avec `page.route(...)` dans Playwright.
- Cours hebdomadaire : `_agenda_item` bascule sur la semaine suivante si le jour est aujourd'hui et que l'heure fixe est déjà passée.

## i18n : aucune clé brute visible

- `parseMissingKeyHandler` (`web/src/i18n.ts`) masque la clé pointée en repli, mais toute clé manquante est un défaut à corriger.
- `tests/test_i18n_front.py` vérifie la parité FR/EN dans `web/src/locales/*.ts`, la présence de chaque genre de clip produit par le pipeline et les clés littérales utilisées.
- Valeur ouverte venant du serveur : utiliser `t(cle, { defaultValue: valeur })` pour éviter l'affichage d'une clé brute.
- **Pluriel français** : `Intl.PluralRules('fr')` classe `0` en `_one`. Ne jamais écrire « 1 » en dur dans une clé `_one`, toujours utiliser `{{count}}`.
- Lors d'une vérification visuelle, contrôler `document.body.innerText` pour vérifier qu'aucune clé `a.b.c` n'apparaît.

## Multi-mosquée

- Cloisonnement strict par mosquée (API, médias, réglages), vérifié par `tests/test_tenant_isolation.py`.
- Réglages LLM et transcription au niveau **plateforme**, réservés à `users.platform_admin` (attribué uniquement en CLI via `create-admin` / `--platform`, jamais par formulaire).
- Préférences de traitement par mosquée gérées par `sada/backoffice/tenant_config.py` (`data/mosques/<slug>/pipeline.json`, repli sur le fichier commun).
- Authentification des orchestrateurs : `mosques.agent_token_hash` (`python -m sada.backoffice mosque --slug X --agent-token` / `--revoke-agent-token`), transmis via `SADA_AGENT_TOKEN`. Le jeton interne local commun est refusé dès qu'il y a 2 mosquées ou plus.
