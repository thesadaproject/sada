# Pipeline khutba, habillage, traitement post-direct et import vidéo

Règles générales : [`../../AGENTS.md`](../../AGENTS.md), [`../../sada/backoffice/AGENTS.md`](../../sada/backoffice/AGENTS.md).

## Principes du pipeline (`sada/pipeline/`)

- Cap d'architecture : Sadā doit pouvoir tourner en local sur une machine modeste. Le code réalise l'essentiel du découpage et de la structuration ; le LLM n'intervient que sur des tâches bornées (résumé, notation de candidats en lot). La transcription distante reste une option pour les mosquées sans GPU.
- Exécution CLI : `.venv/bin/python -m sada.pipeline.run --input <video> --start <s> --end <e> --label <nom> --clips <n>`.
- GPU / CUDA : Whisper choisit le GPU selon la VRAM libre et se replie sur CPU (`large-v3-turbo` int8) si la VRAM est insuffisante. Pour Whisper GPU en dehors de l'image Docker, exporter `SADA_CUDA_LIBS` (ou `LD_LIBRARY_PATH` à partir de `sada.pipeline.transcribe.CUDA_LIBS`) ; sinon `libcublas.so.12` manque et la passe de reprise arabe échoue silencieusement.
- Transcription distante (Groq Whisper) : le champ `language` peut revenir en nom complet (et inexact) et les passes locales de reprise arabe ne s'exécutent pas — toujours vérifier le résultat sur un essai réel.

## Règles de rendu des extraits (clips 1080×1920)

- **Cartes de versets disjointes (`build_ass` dans `sada/pipeline/clips.py`)** : deux cartes qui se chevauchent se superposent et deviennent illisibles. La carte précédente cède la place 0,35 s avant la suivante et les sous-titres sont masqués sous la carte affichée. Préserver des intervalles strictement disjoints.
- **Versets trop longs (`_verse_card`)** : quand l'arabe ne tient pas sur une ligne à 74 px, seule la traduction française est affichée (comportement connu du code).
- **Contraste garanti** : tout texte posé sur une vidéo porte un contour sombre (épaisseur 4) et une ombre ; toujours contrôler sur un fond clair.
- **Arabe phonétique dans les sous-titres** : Whisper transcrit parfois des citations arabes en lettres latines avec une confiance élevée. Les garde-fous sont `translit_ratio` (`sada/pipeline/language.py`), `redo_loops` (`transcribe.py` / `repair.py`) et `drop_translit_runs` (`clips.py` via `wordfreq`).
- **Sélection des extraits (`sada/pipeline/select.py`)** : fenêtres candidates construites sur des fins de phrases (jamais de coupure en plein mot), notées en lot par le LLM (`score_candidates`) avec repli heuristique (`heuristic_note`) — ne jamais faire un appel LLM par clip.
- **Vérification avant livraison** : contrôler durée et taille avec `ffprobe`, puis extraire des images aux instants clés des cartes (`ffmpeg -ss <t>`) pour vérifier la lisibilité.

## Réglages partagés pipeline / back-office

- `sada/pipeline/settings.py` lit `data/pipeline.json` (`SADA_PIPELINE_CONFIG` pour les tests), avec la précédence : option CLI > `SADA_CLIPS` > fichier > défaut.
- Onglet Réglages → **Traitement** (`processing` dans `SECTIONS` et `tests/test_settings.py::test_les_sections_sont_annoncees`) : `clips_enabled` + nombre d'extraits (1 à 10). Décoché ⇒ `clip_count()` renvoie `0` (pas de sélection/traduction/montage de clips, tout en conservant le nombre enregistré).

## Habillage vidéo (`sada/pipeline/habillage.py`)

- Le logo n'apparaît que pendant les cartons et le bandeau, pas sur toute la vidéo.
- **Rendu par segments (`rendre(segments=True)`)** : tête et queue réencodées, milieu copié sur images clés sans réencodage, audio réencodé d'un seul tenant. Repli automatique sur rendu complet si la barre inférieure est active, si la cadence est variable (VFR) ou si la découpe échoue.
- **Cache d'empreinte** : pas de nouveau rendu si options et empreinte (`_rendu` dans `video-habillee.json`) sont identiques au dernier rendu `pret`.
- Déclenchement uniquement manuel via l'API (jamais par le traitement automatique). Avant tout redéploiement, vérifier qu'aucune ligne `habillages` n'est à l'état `en_cours`.
- Piège `ffprobe -of csv=p=0` : certaines versions ajoutent une virgule finale ; découper sur `,` avant `float()`.

## Traitement post-direct et import vidéo

- **Traitement automatique (`sada/backoffice/traitement.py`)** : traite toute session `done` (hors Janaza) d'un run de moins de 48 h sans transcription, un sous-processus à la fois, état suivi dans `data/state/<run>/traitement.json`. Un échec n'est jamais relancé automatiquement (`POST /api/v1/traitements/relancer`). `_env()` ajoute le dossier de `ffmpeg` au `PATH` pour les services systemd.
- **Import vidéo hors direct (`sada/backoffice/import_video.py`)** : `POST /api/v1/imports/video?filename=&kind=&title=&speaker=&series=&session_no=&date=` reçoit le fichier binaire **brut** en corps de requête (pas multipart), avec `X-CSRF` et droit `assign`. Crée un run d'une session `done` en `attente` (pris sans limite de 48 h). Erreurs de validation en `422`.
- **Réimport manuel d'une session avec overlay + clean** : ne pas passer par l'import vidéo mono-fichier (qui perdrait l'enregistrement clean ou l'overlay) ; écrire `data/state/<run>/sessions.json` avec `recordings` (overlay) et `recordings_clean` (clips) + `traitement.json` en `attente` pour laisser la boucle d'import traiter et enregistrer la session.
