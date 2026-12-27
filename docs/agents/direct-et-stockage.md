# Direct, relais MediaMTX, stockage S3/R2 et diagnostic de flux

Règles générales : [`../../AGENTS.md`](../../AGENTS.md), [`../../sada/backoffice/AGENTS.md`](../../sada/backoffice/AGENTS.md).
Décision d'architecture direct : [`../decisions/0001-the-studio-composes.md`](../decisions/0001-the-studio-composes.md) (l'orchestrateur relaie et enregistre, il ne compose jamais l'image).

## Entrée vidéo et mise en route

- Deux modes dans `live_input` (`sada/backoffice/live_input.py`, `sada/source.py`) : `camera` (URL RTSP) ou `push` (Sada Studio / OBS publie en RTMP/SRT/WHIP vers MediaMTX, l'orchestrateur relit la copie RTSP interne `rtsp://127.0.0.1:8554/live/<slug>`).
- En mode `push`, l'interface affiche `rtmp://<hôte>:1935/live/<slug>` (hôte issu de `request.url.hostname`).
- `-rtsp_transport tcp` n'est accepté par ffmpeg que sur RTSP (échec sur RTMP : `Option rtsp_transport not found`). Toujours passer par `sada.source.input_options(url)`.
- Page « Mise en route » (`/demarrage`, admin) : quatre étapes (entrée, destinations, rediffusions, récapitulatif), un formulaire par écran (≤ 800 px), sauvegarde au clic sur « Continuer ».
  - L'étape rediffusions est facultative : laissée vide, ne pas créer de ligne `storage`.
  - Le lien de sortie complète se nomme « Passer la mise en route » (pas « cette étape »).
  - Ouverte uniquement au premier login admin (`mosques.onboarded_at`, `PUT /settings/onboarding`), sans entrée de menu ; les mêmes champs existent dans Réglages → Direct.
  - Conserver un drapeau local dans `App.tsx` après sortie pour éviter une boucle de redirection si `needs_onboarding` est encore présent en session.

## Rediffusions S3 / R2

- Configuration : `sada/backoffice/storage.py` (table `storage`, une ligne par mosquée), `PUT /settings/storage`, `POST /settings/storage/test`, `GET /internal/storage`.
- Envoi : `sada/upload.py` (`boto3`, SigV4, endpoint vide pour AWS S3, `region=auto` pour R2), exécuté **après** l'arrêt de l'encodeur dans un thread séparé.
- Index `data/uploads.json` : clé = chemin local, valeur = taille + `mtime`. Un fichier modifié repart ; un redémarrage ne duplique pas un fichier déjà envoyé. Un échec est journalisé sans modifier l'index ni remonter d'exception au moteur.
- Test local réel sans compte cloud : installer provisoirement `moto[server]`, lancer `python -m moto.server -p 5055`, créer un compartiment avec clés `test`/`test` pour exercer SigV4, multipart > 8 Mo et `Content-Type` (désinstaller `moto` ensuite).

## Jetons back-office ↔ orchestrateur

- **Jeton de commande** (`mosques.orchestrator_token`, en-tête `X-Token`, option `--api-token`) : back-office → orchestrateur.
- **Jeton interne** (`data/internal.token`, mode `0600`, en-tête `X-Internal-Token`) ou jeton d'agent par mosquée (`SADA_AGENT_TOKEN`) : orchestrateur → back-office.
- Un statut « orchestrateur injoignable » alors que le processus tourne vient presque toujours d'un `X-Token` différent ou absent d'un côté.

## Vérifier la chaîne locale MediaMTX

- Lancer le relais via `tools/mediamtx.sh` (le binaire est `tools/bin/mediamtx`, non versionné).
- Harnais de test : publier `testsrc` + `sine` en `-f flv rtmp://127.0.0.1:1935/live/<slug>`, résoudre la source via `source.from_backoffice(...)`, lancer `Encoder` vers `rtmp://127.0.0.1:1935/live/sortie`, puis contrôler la sortie avec `ffprobe`, la taille du MKV et `enc.restarts == 0`.

## Diagnostic des pertes et artefacts de flux

- Des blocs ou déchirures visuelles proviennent généralement de paquets jetés par le relais (`reader is too slow, discarding N frames`). Toujours compter ces occurrences sur **≥ 4 à 5 minutes** (une observation de 20 à 60 s donne de faux positifs).
- Isoler l'étage en cause : capturer séparément l'entrée relais et la sortie, extraire une image et contrôler l'enregistrement `live_*.mkv`. Un MKV propre prouve que le défaut est en aval (diffusion/lecteur).
- Ne pas se fier à la charge CPU globale : mesurer le `speed=` de ffmpeg sur le flux réel et vérifier que la cadence de la source correspond à la cadence attendue (une conversion 30 → 25 fps supprime 1 image sur 6 et crée une saccade régulière).
- Maintenir un `-thread_queue_size` suffisant sur l'entrée ffmpeg (la valeur par défaut 8 provoque des pertes côté relais) et privilégier TCP local plutôt qu'UDP pour toute copie locale.
- Vérifier les segments HLS côté lecteur avant d'incriminer le réseau. Dans un appel `sh -c '...'`, éviter `-vf select=eq(n\,N)` (parenthèses fragiles) et préférer `-ss`.
