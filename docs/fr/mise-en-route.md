# Mettre le direct en route

Ce document s'adresse à l'administrateur de la mosquée. Il décrit l'installation de l'application,
la première connexion au back-office, la visite de mise en route en quatre écrans, le branchement de la caméra ou d'OBS, les
destinations du direct, et ce qui se passe au premier direct.

---

## 1. Installer l'application sur la machine du direct

L'application s'installe en une commande, puis elle vérifie elle-même ce qui manque.

```
pip install -e .
python -m sada.installer
```

La seconde commande est la seule à retenir. Elle examine la machine, fait ce qui peut l'être seule,
et s'arrête au premier point qui demande une main humaine en disant exactement quoi faire. Elle ne
touche ni à la base, ni aux comptes, ni aux réglages : elle prépare la machine, pas la mosquée.

| Ce qu'elle vérifie | Ce qu'elle fait toute seule | Ce qu'elle ne peut pas faire |
| --- | --- | --- |
| Python 3.11 ou plus récent | — | installer Python : le message renvoie vers python.org, case « Add to PATH » |
| Les dépendances Python | les réinstalle avec `pip` | — |
| Le navigateur de rendu des écrans | le télécharge (environ 280 Mo), une fois | — |
| Le relais vidéo `mediamtx` | — | le poser : c'est un binaire à placer dans `tools/bin`, pour un poste de direct |
| `ffmpeg` | — | le poser dans `tools/bin` ou l'installer, pour un poste de direct |

Le relais et ffmpeg sont cherchés d'abord dans `tools/bin` du projet, avant le PATH : déposer les
deux exécutables là suffit, sans toucher aux réglages du système. Configuration éprouvée sur un
poste Windows : `mediamtx` 1.21.3 et `ffmpeg` 9.0.2, poussée RTMP reçue, enregistrée et relue en
RTSP sans perte.

Un point sans conséquence sur cette machine (le relais vidéo et ffmpeg ne servent qu'à un poste de
direct) est signalé sans interrompre la mise en route. Un point qui empêcherait l'application de
tourner arrête tout, et rien n'est annoncé comme fait avant d'avoir été vérifié, en dernier
ressort par un nouvel examen complet.

Pour savoir où en est une machine, sans rien modifier :

```
python -m sada.installer --verifier
```

Le bilan se lit ligne par ligne : `ok`, `à faire` (avec la commande qui le fait), ou `bloqué`. La
commande sort en succès si tout est en place, en échec sinon : elle peut servir telle quelle dans
un script.

Rien n'est gravé : supprimer le dossier `vendor/chromium` revient à ne pas avoir téléchargé le
navigateur, et la commande le retéléchargera au besoin. Sur un réseau lent ou filtré, le
téléchargement est la seule étape qui prend du temps ; elle n'est faite qu'une fois.

---

## 2. Avant de commencer : le compte, la mosquée, le fuseau

L'installation a déjà créé la mosquée et votre compte administrateur. Vous devez avoir reçu :

| Ce qu'il vous faut | À quoi cela sert |
| --- | --- |
| L'adresse du back-office | ouvrir l'interface dans un navigateur, depuis un ordinateur ou un téléphone du réseau |
| Votre identifiant et votre mot de passe | vous connecter ; le rôle administrateur ouvre tous les réglages |
| Le nom exact de la mosquée | il apparaît sur les écrans et dans les légendes publiées |
| Le nom officiel du fuseau horaire | par exemple `Europe/Paris` ; il règle l'heure des écrans et du programme |
| L'adresse RTSP de la caméra, ou un ordinateur avec OBS | alimenter l'image du direct |
| Les adresses RTMP des réseaux | une par destination : page Facebook, chaîne YouTube, autre service |

Deux programmes tournent sur la machine : le back-office, qui affiche cette interface, et
l'orchestrateur, qui fait le direct. Le back-office peut rester ouvert sans direct ; l'orchestrateur,
lui, n'a pas d'écran. La mise en route ne concerne que les réglages lus par l'orchestrateur à son
démarrage.

La visite de mise en route ne demande pas le nom de la mosquée : il a été saisi à l'installation.
Vérifiez-le avant tout, dans **Réglages → Mosquée**.

| Champ | Ce qu'il change |
| --- | --- |
| **Nom de la mosquée** | les écrans pleins, les légendes, les titres envoyés aux réseaux |
| **Fuseau horaire** | l'heure affichée sur les écrans, les horaires du programme et les dates du journal |
| **Adresse Mawaqit** | facultative ; elle donne les horaires de prière de la mosquée |
| **Adresse publique** | l'adresse par laquelle la mosquée ouvre ce back-office, utilisée dans les liens de documentation ; réglée par l'opérateur de la plateforme en mode hébergé |

Le fuseau doit être le **nom officiel** de la zone, pas un décalage. `Europe/Paris` est proposé par
défaut ; un nom inconnu est refusé à l'enregistrement. Un mauvais fuseau ne coupe pas le direct, mais
il décale les écrans et le programme d'une heure ou plus.

Cliquez sur **Enregistrer les réglages** en bas de la page. La page signale les modifications non
enregistrées ; tant qu'elles ne sont pas enregistrées, l'orchestrateur ne les verra pas.

## 3. La visite en quatre écrans

À la première connexion d'un administrateur, le back-office ouvre la mise en route. Elle ne réapparaît
plus une fois terminée ou passée. Quatre écrans, dont un facultatif :

| Écran | Ce que vous faites | Ce qui est enregistré en quittant l'écran |
| --- | --- | --- |
| **1. Entrée vidéo** | vous choisissez la caméra de la mosquée ou la poussée depuis un ordinateur | le mode et l'adresse lue par l'orchestrateur |
| **2. Destinations** | vous ajoutez les adresses RTMP des réseaux | la liste complète, avec les cases actives |
| **3. Rediffusions** | facultatif : vous branchez un compartiment de stockage | le compartiment, seulement si vous l'avez rempli |
| **4. Terminé** | vous relisez le résumé | rien : la mise en route est marquée comme faite |

Le bouton **Continuer** enregistre l'écran courant avant de passer au suivant. Si une valeur est
refusée, le message s'affiche en rouge et vous restez sur l'écran : rien n'est perdu, corrigez le
champ fautif.

Le lien **Passer la mise en route** termine la visite immédiatement, sans enregistrer l'écran
courant. Les mêmes réglages restent accessibles ensuite dans **Réglages → Direct** et **Réglages →
Rediffusions** ; la visite n'est pas le seul chemin.

## 4. Brancher la caméra

Choisissez **Caméra de la mosquée** si la caméra diffuse déjà son image sur le réseau. Le champ
attend une adresse qui commence par `rtsp://` ou `rtsps://`, sans espace, avec un serveur nommé.

Une adresse est proposée par défaut : remplacez-la par celle de votre caméra. Le bouton **Tester**
interroge le flux pendant quelques secondes et affiche ce qu'il reçoit :

| Ce que le test affiche | Ce que cela veut dire |
| --- | --- |
| `1920×1080 · 25 i/s · son présent` | l'image et le son arrivent : l'entrée est bonne |
| `… · sans son` | l'image arrive, mais la voix n'est pas dans le flux : vérifiez la caméra et son micro |
| `Flux injoignable : …` | l'adresse ne répond pas depuis le serveur du back-office, ou le flux est déjà pris |
| `Aucune image reçue dans le délai imparti` | le serveur ne répond pas assez vite, ou la caméra limite les connexions |
| `Le flux répond mais ne contient pas d'image` | le flux existe, mais il ne porte que du son ou des données |

Le test ne modifie rien. Il part du serveur qui héberge le back-office : une caméra sur un autre
réseau peut donc être injoignable pour le test alors qu'elle fonctionne pour l'orchestrateur, ou
l'inverse. En cas de doute, recommencez le test avant de conclure.

Une fois le test satisfaisant, cliquez sur **Continuer** : l'adresse est enregistrée et sera lue au
prochain démarrage du direct.

## 5. Brancher OBS (poussée depuis un ordinateur)

Choisissez **Poussée depuis un ordinateur** si l'image est fabriquée dans OBS. L'écran affiche une
adresse à recopier, avec un bouton **Copier** ; elle ressemble à
`rtmp://<adresse-du-serveur>:1935/live/<nom-de-la-mosquee>`. Ne la modifiez pas à la main.

| Dans OBS | Valeur |
| --- | --- |
| Service | **Personnalisé** |
| Serveur | l'adresse affichée par le back-office |
| Clé de diffusion | vide |

Le relais qui reçoit la poussée doit tourner avant le direct ; c'est lui qui récupère l'image d'OBS et
la remet à l'orchestrateur. Sans lui, OBS se connecte dans le vide et le direct n'a pas d'image.

L'adresse proposée reprend le nom par lequel vous avez ouvert le back-office. Si vous l'avez ouvert
depuis la machine elle-même, l'adresse ne sera utilisable que par OBS sur cette machine. Pour envoyer
depuis un autre ordinateur, ouvrez le back-office par son adresse réseau avant de copier l'adresse.

En mode poussée, le bouton **Tester** lit la copie du relais, pas l'adresse donnée à OBS. Il ne peut
donc rien montrer tant qu'OBS ne pousse pas : le test échoue avec `Flux injoignable`. Lancez OBS,
puis recommencez le test pour voir la résolution et le son. Le vrai contrôle reste le premier direct.

## 6. Les destinations du direct

L'écran 2 liste les adresses auxquelles le flux est envoyé. Le même flux part vers toutes les
destinations actives, dans l'ordre de la liste.

| Destination | Où prendre l'adresse RTMP |
| --- | --- |
| Page Facebook | dans l'outil de direct de la page, la clé de flux et l'adresse du serveur |
| Chaîne YouTube | dans l'outil de direct de la chaîne, l'adresse du serveur et la clé |
| Autre service | chez le fournisseur : une adresse RTMP et sa clé |

Règles de l'écran :

- **Six destinations au maximum.** Au-delà, l'enregistrement refuse la liste.
- **Un nom court** par destination, 60 caractères au plus ; sans nom, le nom du serveur est repris.
- L'adresse doit commencer par `rtmp://` ou `rtmps://`, sans espace, et contenir une clé : le dernier
  segment de l'adresse.
- La clé n'est **jamais réaffichée** après l'enregistrement. L'écran montre des points à sa place ;
  renvoyez les points tels quels pour la conserver.
- La même adresse deux fois est refusée. Une adresse vide est refusée.
- Sans destination active, le direct est simplement diffusé nulle part.

Dans la visite, les destinations sont enregistrées en une fois, au clic sur **Continuer**. Elles sont
lues au prochain démarrage du direct ; rien ne change pendant un direct en cours.

## 7. Les rediffusions, en option

Le troisième écran propose d'envoyer les enregistrements du direct vers un compartiment de stockage.
La case est **décochée par défaut** : sans elle, tout reste sur la machine de la mosquée. C'est le
choix le plus simple et il n'empêche rien.

Si vous le souhaitez, remplissez le service, le compartiment, la région, la clé d'accès et la clé
secrète, puis cochez la case. Le bouton **Tester l'écriture** dépose un petit fichier puis le retire :
il dit si le compartiment accepte vraiment les envois. Vous pouvez aussi laisser l'écran vide et
cliquer sur **Continuer** ; tout se règle plus tard dans **Réglages → Rediffusions**.

Le détail des champs et des erreurs est dans le document **Les rediffusions et leur envoi**.

## 8. Vérifier que tout est prêt, puis le premier direct

Avant de quitter la mise en route, contrôlez ces quatre points :

| Point | Ce que vous devez voir |
| --- | --- |
| Entrée vidéo | un mode choisi, une adresse enregistrée, un test qui montre une image et du son |
| Destinations | au moins une destination active, avec une adresse complète |
| Fuseau | le nom officiel de la zone de la mosquée, enregistré dans Réglages → Mosquée |
| Compartiment (facultatif) | la case cochée et le test « Écriture acceptée » |

L'écran 4 reprend ces informations en deux lignes : l'entrée et le nombre de destinations actives,
puis le compartiment s'il est réglé. **Aller au tableau de bord** termine la visite.

Au premier direct :

1. L'orchestrateur démarre et demande ses réglages au back-office : entrée vidéo, destinations,
   textes des écrans, gabarit d'écrans, compartiment.
1 bis. Si la mosquée a importé un gabarit, les écrans affichés sont **ce fichier**, rendu par le
   navigateur fourni avec l'application. Une commande l'installe sur la machine du direct :
   `python -m sada.backoffice fetch-engine` (environ 280 Mo, aucun droit administrateur). Sans
   lui, le moteur dessine ses propres écrans : rien ne s'arrête, le rendu est simplement moins
   fidèle au fichier.
2. Si le back-office est fermé, il continue avec sa propre configuration et les notifications restent
   à blanc. Un back-office fermé ne casse jamais un direct.
3. Les écrans pleins s'affichent avant la khutba, puis l'image part vers toutes les destinations
   actives en même temps.
3 bis. La caméra passe à l'antenne quand l'imam est au minbar **et** commence à parler, à partir de
   2 minutes avant l'heure : le même visage, de face, au même endroit pendant 4 secondes, et quelques
   secondes de parole (environ 7). Ni un visage silencieux ni quelques mots sans visage ne suffisent. Tant
   que la caméra ne montre personne au minbar, une voix seule (l'adhan, une annonce) ne lance rien avant
   3 minutes de parole continue. Sans caméra utilisable, 20 secondes de parole suffisent, comme avant. Si c'était un essai de micro et que la personne repart, l'écran d'attente revient et la khutba
   reste à venir.
4. Le direct est enregistré sur la machine.
5. À l'arrêt, les enregistrements partent en tâche de fond vers le compartiment, si vous l'avez activé.
   Le traitement d'après-direct produit ensuite la transcription et les clips ; le back-office les
   importe automatiquement, en général dans la minute.

Les clips arrivent avec le statut **À valider**. Rien n'est publié sur les réseaux sans un geste
humain : la publication se fait depuis la fiche du clip, après validation.

## 9. Questions fréquentes

**J'ai quitté la mise en route au milieu, que se passe-t-il ?**
Les écrans déjà quittés sont enregistrés. La visite revient à la prochaine connexion tant qu'elle
n'a pas été terminée ou passée. Vous pouvez aussi tout reprendre dans Réglages → Direct.

**L'arrivée de l'imam n'est pas vue, ou quelqu'un d'autre lance la khutba.**
Le visage doit être de face et assez grand : au moins 6 % de la largeur de l'image (`SADA_FACE_MIN_SIZE`),
pour ne pas compter les visages de la salle. Pour ne regarder que
le minbar, donnez sa zone à l'orchestrateur, en fractions de l'image (gauche, haut, droite, bas) :
`SADA_FACE_ROI=0.3,0.1,0.7,0.8`. La zone est agrandie avant l'analyse, donc un visage plus petit y est vu.
`SADA_FACE_VOICE_S` (3 par défaut) règle la parole demandée en plus du visage. `SADA_FACE_START_S=0`
désactive ce départ : seule la voix compte.
Si l'imam est assis face à la caméra pendant l'adhan, Sada ne sait pas que la voix n'est pas la sienne : après
une vingtaine de secondes, la caméra passe à l'antenne pendant l'adhan. Choisissez une zone où l'imam n'est vu que debout.

**Sada reconnaît-il l'imam ?**
Non. Il voit qu'un visage est là, jamais à qui il est : aucune image n'est gardée, aucune empreinte de
visage n'est calculée, rien ne quitte la machine. Tout tourne sur le processeur, sans carte graphique.

**Puis-je changer de caméra après le premier direct ?**
Oui. Enregistrez la nouvelle adresse dans Réglages → Direct ; elle sera lue au prochain démarrage du
direct. On ne change pas d'entrée pendant un direct en cours.

**Le test de la caméra échoue alors que l'image arrive dans OBS.**
Le test lit le flux quelques secondes seulement, depuis le serveur du back-office. Vérifiez l'adresse,
le réseau et le nombre de connexions déjà ouvertes sur la caméra, puis recommencez. Le test ne modifie
aucun réglage.

**Faut-il refaire la visite si le nom de la mosquée change ?**
Non. Le nom et le fuseau se modifient dans Réglages → Mosquée ; la visite ne sert qu'à l'entrée, aux
destinations et au compartiment.

**Les points dans l'adresse d'une destination, c'est normal ?**
Oui. La clé de diffusion est un secret : elle n'est jamais réaffichée. Renvoyez les points pour la
conserver, ou saisissez une adresse complète pour la remplacer.