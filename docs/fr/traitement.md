# Traitement d'après-direct : à distance par défaut, GPU facultatif

Ce document s'adresse à l'administrateur de la mosquée et à qui fait tourner l'instance. Il explique où se
fait le gros calcul après un direct (transcription, notes, clips), et comment le diriger vers une carte
graphique **si, et seulement si, vous en avez une**.

---

## 1. La règle : tout se fait à distance

Après un direct, la transcription de la khutba est envoyée à un service de transcription (Groq par défaut,
ou OpenAI, ou toute adresse compatible). La machine qui fait tourner Sadā s'occupe du découpage, des
sous-titres et de la publication ; elle ne fait pas tourner le modèle de parole. Donc :

- **aucune carte graphique n'est nécessaire**, ni sur le serveur ni à la mosquée ;
- rien n'est à régler pour obtenir ce comportement : c'est le défaut, sur une instance hébergée comme sur la
  machine d'une mosquée ;
- la seule chose à saisir est la clé du fournisseur, dans **Plateforme → Transcription**.

Si la clé manque, le traitement s'arrête avec un message qui le dit. Il ne retombe jamais de lui-même sur un
gros modèle local.

## 2. L'option GPU (facultative)

Une carte graphique n'est **jamais présumée**. C'est un réglage facultatif qui désigne un *exécuteur GPU* : un
serveur qui répond à l'API de transcription OpenAI (`/audio/transcriptions`), par exemple un serveur
faster-whisper. Ce peut être :

| Exécuteur | Qui le fait tourner | Usage typique |
| --- | --- | --- |
| Le PC d'une mosquée | la mosquée | un PC avec GPU à la mosquée, joint sur son réseau local ou par un tunnel |
| Un serveur GPU partagé | un groupe de mosquées, qui s'en partagent le coût | un serveur payant pour plusieurs mosquées |

Le réglage a trois champs : l'**adresse** (la partie qui précède `/audio/transcriptions`), le **modèle**
(`large-v3` si vide) et une **clé** facultative. Une adresse vide veut dire *aucun exécuteur GPU* : tout repart
à distance.

Où le régler :

| Portée | Où | Fichier |
| --- | --- | --- |
| Toute l'instance | **Plateforme → Transcription → Exécuteur GPU** | `data/gpu.json` |
| Une mosquée | `PUT /api/v1/platform/mosques/<id>/gpu` (administrateur de la plateforme) | `data/mosques/<slug>/gpu.json` |
| L'une ou l'autre, par l'environnement | `SADA_GPU_URL`, `SADA_GPU_MODEL`, `SADA_GPU_KEY`, `SADA_GPU_CONFIG` | aucun |

Le fichier propre à une mosquée l'emporte sur celui de l'instance. Une mosquée sans fichier, sur une instance
sans réglage, est à distance. Seul un administrateur de la plateforme peut le régler, car c'est le serveur lui-même
qui appelle cette adresse. La clé est gardée dans un fichier lisible par le seul serveur et n'est jamais
réaffichée.

**Coût.** Un serveur GPU payant est une dépense. Rien dans Sadā n'en active ni n'en commande : l'option reste
vide tant que personne ne saisit d'adresse.

## 3. La troisième voie : Whisper local, sur demande

`SADA_TRANSCRIPTION_MODE=local` fait tourner le modèle de parole dans le processus, sur le processeur ou la carte de
la machine. C'est explicite et jamais choisi à votre place. C'est prévu pour l'application de clips hors ligne et
pour une machine qui a vraiment un GPU et pas de réseau. `SADA_TRANSCRIPTION_MODE=distant` est le défaut.

| Ordre de choix | Résultat |
| --- | --- |
| `SADA_TRANSCRIPTION_MODE=local` | Whisper local |
| Un exécuteur GPU est configuré | l'exécuteur GPU |
| Sinon | le fournisseur distant |

## 4. Lancer le traitement à la demande : le worker

Par défaut le serveur fait lui-même le traitement d'après-direct, une session à la fois. Pour sortir ce gros calcul du
processus qui sert les pages, réglez `SADA_PROCESSING=worker` : le serveur ne fait alors que lister les sessions en
attente, et une commande les traite quand vous le demandez :

```bash
python -m sada.backoffice worker                    # toutes les mosquées, une fois, puis on sort
python -m sada.backoffice worker --mosque mon-slug  # une seule mosquée
python -m sada.backoffice worker --recover          # d'abord remettre en attente les sessions laissées « en cours »
python -m sada.backoffice worker --embed            # calcule aussi les vecteurs de la recherche sémantique
```

Lancée par un cron, un Job Kubernetes, ou à la main sur le PC GPU de la mosquée (avec l'exécuteur GPU réglé pour
cette mosquée), elle traite ce qui attend et s'arrête. Une session est réservée dans la base : le serveur et un worker
ne peuvent jamais traiter deux fois la même.

N'utilisez `--recover` que si aucun autre worker ne tourne : il remet en *attente* toute session encore marquée
*en cours*.

## 5. Questions

**Ma mosquée n'a pas de carte graphique. Que changer ?** Rien. Saisissez la clé du fournisseur et le traitement se
fait à distance.

**J'ai saisi une adresse GPU et rien ne change.** Le traitement lit le réglage à chaque exécution. L'écran
Transcription indique l'exécuteur en vigueur : *distant*, *GPU* ou *local*.

**L'exécuteur GPU est en panne pendant un traitement.** La session échoue avec l'erreur de l'exécuteur ; relancez-la
depuis la liste des traitements. Elle ne bascule pas d'elle-même vers le fournisseur distant, pour que le coût ne
change jamais sans prévenir. Videz l'adresse pour revenir au distant.

**Cela touche-t-il le direct ?** Non. Le direct et le traitement d'après-direct sont séparés ; le traitement ne démarre
qu'après la fin de la session.
