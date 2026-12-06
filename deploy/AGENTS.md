# Déploiement (`deploy/`, `Dockerfile`)

Infra de la version hébergée : un serveur Hetzner, k3s, chart Helm. À lire d'abord : `deploy/README.md`. Règles générales : `../AGENTS.md`.

## Contenu

- `terraform/` : serveur, pare-feu, clé SSH, volume, DNS. `terraform-monitoring/` : VM de supervision, racine Terraform séparée.
- `ansible/` : montage du volume, k3s, récupération du kubeconfig.
- `helm/sada/` : back-office, récepteur MediaMTX, un orchestrateur par mosquée, PostgreSQL (CloudNativePG). Valeurs d'exemple : `values.example.yaml`. Une modification de gabarit ne part en production qu'en montant `version` dans `Chart.yaml`.
- `up.sh` : enchaîne `plan`, `infra`, `cluster`, `deps`, `image`, `app`, `status`. Chaque étape est idempotente ; `infra` crée des ressources facturées.
- `preprod/` : préproduction locale Docker (`preprod.sh up|down|reset|status|logs`), avec mosquée de test.
- `runbooks/` : procédures (migration des données vers le volume).
- `Dockerfile` (racine) : une image, deux rôles (back-office et orchestrateur) ; Python 3.14 slim, utilisateur non-root 10001, données dans `/app/data`. Il copie `web/dist` et `packages/public/dist` : les construire avant.

## Chaîne de production

Fusion sur `main` → le job de release (release-please) ouvre la PR de version → fusion → la CI construit et publie l'image semver sur ghcr → Flux (dépôt `sada-gitops`) la déploie. La production ne prend que les images semver de release, pas les builds `main-<run>-<sha>`. Les valeurs de production sont dans `sada-gitops`, jamais passées par `helm --set`.

## Règles

- Ne jamais supprimer la HelmRelease : cela détruirait le volume de données et le cluster PostgreSQL.
- Ne jamais construire ni pousser l'image à la main depuis un poste : c'est la CI qui le fait (`up.sh image` est un secours).
- Jetons et identifiants (Hetzner, Cloudflare, kubeconfig) vivent hors dépôt, dans `~/.config/sada-deploy/` ou le coffre de mots de passe ; ne jamais les écrire ici ni dans une PR.
- Avant tout déploiement : vérifier qu'aucun direct ni aucun rendu d'habillage n'est en cours (un redémarrage les tue).
- Vérifier une mise en production par les codes HTTP des routes concernées (404 absente, 401 protégée, 503 déploiement en cours) ; `/health` ne donne pas la version.
- `kubectl` hors de `up.sh` : pointer explicitement le kubeconfig, sinon il vise `localhost:8080`.
- Le chart force `SADA_MODE=hosted` (entrée du direct en push uniquement).
