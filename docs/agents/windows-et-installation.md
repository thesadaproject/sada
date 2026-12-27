# Poste Windows du direct et installateur

Règles générales : [`../../AGENTS.md`](../../AGENTS.md).

## Compatibilité Windows

Le poste du direct d'une mosquée peut tourner sous Windows ; toute fonctionnalité qui s'y exécute doit tenir compte de ces contraintes :

- **Console cp1252** : un `print` contenant des accents ou des flèches lève `UnicodeEncodeError`. Tout script de sortie Windows doit configurer UTF-8 au chargement (`SetConsoleOutputCP(65001)` + `reconfigure(encoding="utf-8", errors="replace")`, comme `sada/installer.py`).
- **Pas de lien symbolique de dossier sans droits administrateur** : `sada/backoffice/template_render.py` (`_stage_fonts`) recopie les polices dans le répertoire temporaire au lieu de créer un symlink vers `assets/`.
- **`chrome-headless-shell`** : ouvrir directement `file://<chemin>` (via `Path.as_uri()`) au lieu de `about:blank` pour éviter une latence importante au premier `Page.navigate`.
- **Binaires plateforme** : vérifier l'exécutable Windows (`mediamtx.exe`), pas un binaire Linux présent dans `tools/bin`.
- **Arrêt d'un serveur local** : un processus Windows enfant survit à l'arrêt du shell. Retrouver le PID par `netstat -ano` sur le port et arrêter avec `taskkill /F /PID <pid>`. Ne jamais lancer `taskkill /IM python.exe`.

## Installateur (`sada/installer.py`)

- `python -m sada.installer` écrit l'état et répare ce qui est réparable ; `--verifier` contrôle sans modifier et échoue si l'installation est incomplète.
- Réexécuter le contrôle après **chaque** étape de réparation (installer une dépendance débloque le contrôle suivant) ; ne jamais annoncer « ok » sans revérification.
- Les outils propres au poste de direct (`mediamtx`, `ffmpeg`) sont signalés à part sans bloquer la mise en route.
- Vérifier avec `--help` que toutes les sous-commandes affichées en fin d'installation (`python -m sada.backoffice create-admin|serve`) existent réellement.
