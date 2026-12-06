# Déploiement (`deploy/`, `Dockerfile`)

Outils pour héberger Sadā soi-même. À lire d'abord : `deploy/README.md`. Règles générales : `../AGENTS.md`.

## Contenu

- `terraform/`, `ansible/`, `helm/sada/` : exemples d'infrastructure et chart Helm. Valeurs d'exemple : `values.example.yaml`. Une modification de gabarit exige de monter `version` dans `Chart.yaml`.
- `preprod/` : préproduction locale Docker (`preprod.sh up|down|reset|status|logs`), avec mosquée de test. C'est l'outil à utiliser pour vérifier un changement.
- `Dockerfile` (racine) : une image, deux rôles (back-office et orchestrateur), utilisateur non-root. Il copie `web/dist` et `packages/public/dist` : les construire avant.

## Règles

- La version hébergée par le projet n'est pas décrite ici et ne se déploie pas depuis ce dépôt : ne rien y documenter de l'infrastructure réelle (fournisseurs, serveurs, chemins, jetons).
- Ne jamais construire ni pousser l'image à la main : c'est la CI qui publie les images de release.
- Aucun secret, identifiant ni chemin de machine dans ce dossier ou dans une PR.
- Le chart force `SADA_MODE=hosted` (entrée du direct en push uniquement).
