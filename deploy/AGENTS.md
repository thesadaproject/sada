# Déploiement (`deploy/`, `Dockerfile`)

Outils d'auto-hébergement (`deploy/README.md`). Règles générales : `../AGENTS.md`.

- Préproduction locale pour vérifier un changement : `deploy/preprod/preprod.sh up|down|reset|status|logs`.
- Toute modification de gabarit dans `helm/sada/` exige de monter `version` dans `Chart.yaml`. Le chart force `SADA_MODE=hosted`.
- `Dockerfile` copie `web/dist` et `packages/public/dist` : les construire avant. Ne jamais pousser l'image à la main (CI de release uniquement).
- Ne rien documenter ici de l'infrastructure hébergée par le projet.
