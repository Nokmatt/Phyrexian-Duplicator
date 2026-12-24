# Phyrexian Duplicator

Prépare des cartes Magic: The Gathering à imprimer à partir d’une liste de deck ou d’un lien public Moxfield, Archidekt ou EDHREC. L’application recherche les éditions françaises et anglaises dans Gatherer et Scryfall, avec prévisualisation et choix d’édition avant l’export.

## Télécharger l’application (Windows)

Sur la page [Releases](https://github.com/Nokmatt/Phyrexian-Duplicator/releases), télécharge `Phyrexian-Duplicator-<version>-windows.exe`, puis double-clique dessus. Aucune installation n’est nécessaire : ni Python, ni dépendances, ni code source. Au premier lancement, Windows SmartScreen peut afficher un avertissement, car l’exécutable n’est pas signé : clique sur **Informations complémentaires**, puis sur **Exécuter quand même**.

Les emplacements des fichiers sont détaillés dans [Dossiers et fichiers sur Windows](#dossiers-et-fichiers-sur-windows).

## Lancer depuis les sources

Installe Python 3.13 ou une version ultérieure avec Tkinter, et `uv`. Depuis le dossier des sources, lance les commandes suivantes dans PowerShell.

```powershell
uv sync --locked
uv run python gui.py
```

Après `uv sync --locked`, le double-clic sur `gui.py` utilise automatiquement le Python de `.venv`, même si Windows associe les fichiers `.py` à un autre Python. Après une mise à jour des sources, relance `uv sync --locked` pour synchroniser les dépendances. Aucun paquet n’est installé automatiquement au démarrage.

Colle une decklist ou un lien de deck public (Moxfield, Archidekt, ou EDHREC en vue *Deck Preview*, *Average Deck* ou *Precon*), choisis les langues souhaitées, puis clique sur **Préparer les visuels**. Tu peux modifier les quantités, sélectionner les éditions et les faces, ajouter des cartes au deck préparé et vérifier les visuels signalés. La liste des éditions est translucide pour laisser voir les cartes derrière, et survoler une édition affiche son aperçu à côté de la liste. L’application peut rechercher les jetons associés et démarre en thème sombre.

Pour laisser le plus de place possible aux cartes, les paramètres se replient après **Préparer les visuels** en une ligne de résumé (source, langues, tokens) ; le chevron les rouvre. Au-dessus de l’aperçu, une seule barre réunit **Ajouter des cartes**, la recherche, **Filtres**, l’affichage et le nombre de cartes par ligne. **Filtres** ouvre les types de carte, Full art, Foil, 200 DPI ou plus, les langues des éditions et l’extension ; le bouton indique le nombre de filtres actifs et, replié, les rappelle à côté de lui. Échap referme le panneau quand le focus s’y trouve. Le titre de l’aperçu résume le deck et commence par les impressions introuvables ; si la fenêtre est trop étroite pour l’afficher en entier, survole-le pour lire le texte complet.

Dans l’aperçu, **Affichage → Liste** présente les miniatures et les contrôles d’édition, de faces et de quantité sur une ligne compacte. Active **Agrandir au survol** pour voir la carte et ses deux faces à côté du pointeur. Le bouton d’information donne accès aux avertissements et à la résolution. **Grille** est l’affichage par défaut. Les deux vues conservent les sections, la recherche et les filtres. La molette fait défiler l’aperçu au-dessus d’un sélecteur fermé et fait défiler ses options lorsqu’il est ouvert.

Clique sur le visuel d’une carte, dans la grille ou la liste, pour ouvrir **Choisir l’édition**. La fenêtre a deux panneaux séparés par une barre que tu peux déplacer : à gauche, la carte en grand ; à droite, les éditions. Sa taille et la position de la barre sont conservées jusqu’à la fermeture de l’application.

- **Panneau de la carte** : l’édition choisie s’affiche en grand, sans être agrandie au-delà de la définition de son image. Une carte recto verso montre ses deux faces côte à côte, ou l’une au-dessus de l’autre si le panneau est étroit. Sous l’image se trouvent **Édition précédente** et **Édition suivante**, le choix **Les deux faces / Face 1 uniquement / Face 2 uniquement**, **Chercher sur Scryfall** quand c’est utile et les remarques sur l’impression. Avec plusieurs exemplaires, les onglets **Exemplaire 1, 2…** en haut indiquent l’extension retenue pour chacun : la liste modifie l’exemplaire sélectionné.
- **Panneau des éditions** : les filtres Full art, Foil, 200 DPI ou plus, langues et extension, le nombre d’éditions affichées et **Visuel aléatoire** (ou **Visuels aléatoires**). Chaque édition présente sa miniature, son extension et son code, son numéro, sa langue, sa source (Gatherer ou Scryfall, avec un fond distinct) et sa capsule DPI. L’édition choisie est encadrée et cochée. Survoler une édition l’affiche temporairement en grand à gauche ; quitter la liste revient au choix. La molette au-dessus de ce panneau fait défiler la liste.
- **Clavier** : les flèches, Page précédente, Page suivante, Début et Fin parcourent les éditions. **Entrée** applique (ou active le bouton qui a le focus), **Échap** annule et **Ctrl+Entrée** applique puis ouvre la prochaine carte visible qui possède une édition et une quantité positive, comme **Appliquer et passer à la carte suivante**.

Les cartes de clan sont rangées dans la section de leur autre type. Les types
spéciaux, comme les machinations et les plans, gardent leurs propres sections.
Les tokens saisis dans la liste sont inclus même si la recherche de tokens
associés est désactivée.

### Jetons en français et en anglais

Dans **Choisir l’édition**, utilise les filtres **FR** et **EN**. Les images
officielles de Wizards s’ajoutent aux résultats Gatherer et Scryfall grâce à un
catalogue local. Les decks rouverts conservent leurs choix par exemplaire.
L’application privilégie le français, mais laisse les miniatures Wizards sous
200 DPI en option lorsqu’une autre version exploitable est disponible.

Le menu **Sources de jetons** permet d’importer un visuel FR ou EN en PNG,
JPEG ou WebP fixe. Il propose aussi des liens externes pour identifier ou
créer un jeton. L’application ne transmet pas le deck à ces sites.
Les correspondances s’appuient sur les identifiants Oracle. Pour certains
jetons et aides standardisés, un nom exact suffit. Le catalogue ne couvre
pas toutes les extensions.

La capsule DPI indique la résolution du visuel le moins défini parmi les faces
et exemplaires retenus. Dans la fenêtre d'édition, **Carte précédente** applique
les choix avant de revenir à la carte précédente. La poubelle retire des
exemplaires de l'impression. Sur la dernière carte éditable affichée,
**Passer à l'impression** applique les choix et ouvre l'onglet PDF.

## Analyser un deck Commander

L'onglet **3. Analyser** examine le deck préparé (commandant et 99 cartes) dès qu'on l'ouvre. Il interroge Scryfall pour les données Oracle, EDHREC pour les statistiques du commandant et Commander Spellbook pour les combos. Les réponses restent en cache dans le dossier de travail : une semaine pour Scryfall et EDHREC, un jour pour Commander Spellbook. Si une source ne répond pas, l'analyse continue sans elle et le signale.

Pendant le chargement, une barre suit les cinq étapes réelles de l’analyse : cartes du deck (Scryfall), statistiques EDHREC, combos Commander Spellbook, cartes suggérées, puis calcul du rapport. Le détail de l’étape et le temps écoulé restent visibles ; la barre compte les étapes terminées, sans prétendre estimer la durée des requêtes réseau. Le calcul du rapport s’effectue en arrière-plan pour garder l’interface réactive.

- **Bandeau** : légalité, bracket estimé et bracket visé, puissance sur 10, MV moyenne, nombre de terrains (avec la recommandation de la formule de Frank Karsten), combos et prix estimé.
- **Légalité** : règles 903 et 702.124 des Comprehensive Rules du 7 août 2026. Sont vérifiés : 100 cartes, singleton (sauf terrains de base et cartes « any number »), identité couleur, types de terrain de base, commandant valide, paires Partner, Friends forever, Background et Doctor's companion, liste de bannissement.
- **Graphiques** : courbe de mana par type, avec la courbe moyenne EDHREC ; symboles demandés et sources de chaque couleur ; rôles et cibles (terrains, rampe, pioche, interaction ciblée et de masse, contresorts, tuteurs, protection, récursion, conditions de victoire) ; contributions au score de puissance ; probabilités de tirage ; terrains en main de départ. Survoler un graphique affiche ses valeurs, et cliquer une colonne ou un rôle filtre la liste des cartes.
- **Bracket** : les règles de la mise à jour officielle du 14 décembre 2026 (Game Changers et leur catégorie, combos à deux cartes, tours supplémentaires, destruction massive de terrains) donnent un bracket minimum. Ces règles ne voient pas la vitesse d'un deck : une **allure** sur 7 points (courbe basse, sorts à 0 ou 1 mana, créatures à 2 mana ou moins, tuteurs, protection, base de mana resserrée) le relève en 3 à partir de 4 points. Ces critères viennent de 450 decks Moxfield notés par leurs auteurs. Ils ne départagent un 2 d'un 3 qu'environ 6 fois sur 10 : c'est une indication, détaillée dans la section Puissance et au survol de la tuile « Bracket estimé ». Le bracket visé, choisi en haut de l'onglet, part du plus haut des deux.
- **Améliorations** : un tableau d'échanges (retrait et ajout du même rôle), les cartes à retirer et les cartes à ajouter, avec leurs motifs (inclusion et synergie EDHREC, rôle comblé, MV). Les cartes illégales ou hors du bracket visé sont proposées au retrait en premier. Cocher un échange (colonne « Simuler » ou Espace) simule son effet sur toutes les mesures ; **Simuler la sélection** ne simule que les lignes sélectionnées (Ctrl ou Maj). **Copier les échanges** copie la liste, **Appliquer au deck préparé** l'applique. Un prix maximal par carte écarte les suggestions trop chères.
- **Combos** : la colonne Bracket indique si un combo limite le bracket. Seuls les combos à deux cartes sans prérequis sont interdits en brackets 1 à 3 ; les combos plus longs sont autorisés partout.
- **Liste des cartes finale après modifications** : le deck avec les échanges simulés, filtrable et triable. **Copier la liste finale** la copie au format `// Commander` / `// Deck`, prête à être collée dans l'onglet de préparation.
- **Aperçu** : survoler une carte d'un tableau affiche son image ; survoler un combo affiche toutes ses cartes côte à côte, réduites si elles ne tiennent pas à l'écran. La première impression trouvée en haute résolution (environ 270 DPI) est choisie, en français si possible ; les images restent en cache.

Les cibles par rôle (10 rampes, 10 à 14 pioches, etc.) sont des repères issus des gabarits courants, pas des règles.

## Export PDF

L’export place neuf cartes sur chaque page A4. Les cartes mesurent 63,5 × 88,9 mm, avec 0,508 mm entre les cartes et des repères de découpe. Imprime à **100 %** ou en **taille réelle**. L’aperçu signale les cartes introuvables avec une image 404. Pour exporter, chaque carte sélectionnée doit disposer d’un visuel exploitable.

Le journal de génération affiche les dernières lignes par défaut.
Clique sur **Agrandir le journal** pour voir davantage de lignes.
Il se déploie automatiquement si la génération échoue.

Pour utiliser la ligne de commande avec la decklist d’exemple incluse dans les sources, lance cette commande.

```powershell
uv run python prototype.py deck.txt --out output
```

La commande écrit par défaut le PDF et les fichiers de travail dans `output`. Dans l’interface, le PDF est enregistré par défaut dans le dossier Téléchargements de Windows et sa destination est modifiable.

Les icônes de l’en-tête (corbeille, disquette, dossier) correspondent à **Supprimer le cache**, **Enregistrer le deck** et **Ouvrir un deck** ; leur libellé s’affiche au survol et au focus clavier. Le bouton **Enregistrer le deck** sauvegarde le deck préparé dans un fichier JSON, et **Ouvrir un deck** le recharge avec les quantités, les tokens, les éditions, les faces et les choix propres à chaque exemplaire. À la fermeture, l’application sauvegarde aussi le travail en cours. Au lancement suivant, une fenêtre propose de **reprendre le dernier deck**, y compris une préparation interrompue avec les éditions déjà choisies, ou de commencer un **nouveau deck**. Une sauvegarde illisible est mise de côté sous le nom `last-deck.illisible-<date>.json` au lieu d’être écrasée. Le bouton **Arrêter**, à côté de la barre de progression, interrompt le traitement en cours, générateur de PDF compris. **Supprimer le cache** efface le cache des visuels de cartes et les images téléchargées pour libérer de la place ; les visuels sont retéléchargés quand ils redeviennent nécessaires.

La préparation d’un nouveau deck nécessite un accès à la source du deck, à Gatherer et Scryfall selon les données demandées.

## Dossiers et fichiers sur Windows

Sur chaque onglet, ouvre **⚙** en haut à droite pour choisir tes dossiers. Chaque sélection est enregistrée immédiatement dans `%LOCALAPPDATA%\Phyrexian Duplicator\folders.json` (sous `PHYREXIAN_DATA_DIR` si défini). **Redémarre l’application** pour utiliser les nouveaux chemins. **Par défaut** annule la personnalisation de la ligne. Les dossiers non personnalisés suivent leur parent, par exemple les aperçus suivent le cache.

Tu peux régler séparément la reprise automatique, les decks, le PDF, le travail et ses rapports, les visuels personnalisés, le cache commun, les aperçus, les images d’impression et les deux caches de métadonnées Gatherer et Scryfall. Choisis des dossiers dédiés, distincts de tes documents. Les fichiers existants restent en place. Pour retrouver tes anciens decks après un changement, copie les JSON et leurs dossiers `_assets` ensemble, application fermée.

Les dossiers techniques de Python et de décompression Windows restent gérés par le système. Les chemins ci-dessous sont les valeurs par défaut.

| Dossier de référence | Application `.exe` | Lancement depuis les sources |
| --- | --- | --- |
| **Données** | `%LOCALAPPDATA%\Phyrexian Duplicator` | `%LOCALAPPDATA%\Phyrexian Duplicator` |
| **Travail** | `%LOCALAPPDATA%\Phyrexian Duplicator\output` | `<dossier des sources>\output` |
| **Decks** | `<dossier de l’exécutable>\decks` | `<dossier des sources>\decks` |
| **Export** | Dossier Téléchargements de Windows, modifiable dans l’onglet PDF | Même emplacement par défaut |

Si le dossier `decks` ne peut pas être créé à l’endroit prévu, l’application essaie dans `%LOCALAPPDATA%\Phyrexian Duplicator\decks`. **Enregistrer le deck** et **Ouvrir un deck** permettent aussi de choisir un autre dossier. L’onglet **Gestion des decks** liste les sauvegardes du dossier **Decks** par défaut.

| Catégorie | Emplacement | Contenu |
| --- | --- | --- |
| 🟩 **Decks enregistrés** | **Decks**, ou dossier choisi | Un fichier `.json` par sauvegarde manuelle avec les cartes, quantités, tokens, éditions, faces, choix par exemplaire et couverture. |
| 🟩 **Images d’un deck enregistré** | `<dossier du JSON>\<nom du deck>_assets\` | Copies des visuels et du dos personnalisés utilisés par cette sauvegarde. Garde ce dossier avec le JSON si tu déplaces le deck. |
| 🟩 **Reprise automatique** | **Données** | `last-deck.json` contient le travail en cours. Les sauvegardes illisibles sont mises de côté sous `last-deck.illisible-<date>.json` si le renommage réussit. |
| 🟩 **Images de la reprise** | **Données** → `last-deck_assets\` | Visuels et dos personnalisés copiés pour la reprise automatique. |
| 🟪 **Images personnalisées importées** | **Travail** → `custom-assets\` | Originaux PNG et JPEG copiés lors de l’import d’un visuel, d’une carte ou d’un dos personnalisé. |
| 🟦 **Aperçus et couvertures** | **Travail** → `cache\previews\` | Images mises en cache pour les aperçus, les choix d’édition, les couvertures et la mesure des DPI. Certains originaux sont réutilisés pour l’impression. |
| 🟦 **Images d’impression** | **Travail** → `images\` | Images récupérées ou copiées pour fabriquer le PDF. Les téléchargements interrompus peuvent laisser un fichier `.part` dans le même dossier que l’image visée. |
| 🟦 **Métadonnées Gatherer** | **Travail** → `cache\gatherer\` | Réponses JSON des recherches et des fiches de cartes. |
| 🟦 **Métadonnées Scryfall** | **Travail** → `cache\scryfall\` | Réponses JSON pour les cartes, éditions, tokens et noms alternatifs. |
| 🟦 **Index des decks enregistrés** | **Travail** → `cache\saved-decks-index.json` | Résumés des sauvegardes pour accélérer l’ouverture de Gestion des decks. L’index est recréé au besoin à partir des JSON des decks. |
| 🟦 **Dos Magic, journal et export en cours** | **Travail** → `cache\` | `magic-card-back.png` pour le dos classique, `api.log` pour les requêtes, `gui_prepared_deck.json` et `gui_selections.json` pour transmettre le deck et les choix au générateur PDF. |
| 🟨 **Rapports d’export** | **Travail** | `tokens.json`, `report.csv`, `report.json` et `summary.json`. |
| 🟨 **PDF final** | **Export** | PDF prêt à imprimer. Le fichier temporaire de composition est créé dans le même dossier que le PDF final. |
| ⬜ **Exécution du `.exe`** | `%TEMP%\_MEI…` en général | Bibliothèques et ressources embarquées, extraites le temps de l’exécution. Le dossier est normalement retiré à la fermeture. |

Le bouton **Supprimer le cache** vide seulement `cache\previews\` et `images\` sous **Travail**. Les métadonnées, le dos Magic, les sauvegardes, les visuels personnalisés et les PDF restent disponibles. Les écritures de sauvegarde et certaines écritures de cache utilisent des fichiers temporaires dans le dossier de destination.

- **Dossier de données personnalisé.** Si `PHYREXIAN_DATA_DIR` est défini, **Données** devient le dossier indiqué et les dossiers **Travail**, **Decks** et **Export** par défaut deviennent respectivement `output\`, `decks\` et `downloads\` sous ce dossier. La destination du PDF reste modifiable dans l’interface.
- **Export en ligne de commande.** `--out` fixe le dossier de travail, `--cache-dir` peut placer le cache ailleurs et `--pdf-path` peut placer le PDF ailleurs. Sans `--pdf-path`, le PDF est écrit sous `--out`.
- **Lancement depuis les sources.** Python peut créer des dossiers `__pycache__` près des modules importés. `uv sync` crée l’environnement de développement `.venv` dans le projet par défaut.

## Développement

```powershell
uv sync --locked --all-groups
uv run ruff check .
uv run pyright
uv run pytest
```

Les instructions du projet figurent dans `AGENTS.md`.
Le banc de performance (`uv run python -m benchmarks`) est décrit dans `docs/performance.md`.

## Construire l’exécutable et publier une release

```powershell
uv sync --locked --group build
uv run --group build pyinstaller --noconfirm --clean packaging/phyrexian-duplicator.spec
```

L’exécutable est créé dans `dist/Phyrexian-Duplicator.exe`. Pour publier une release, pousse un tag de version (par exemple `git tag v1.1.0`, puis `git push origin v1.1.0`). Le workflow `.github/workflows/release.yml` valide le code, construit l’exécutable sous Windows et le joint à la release du tag, à côté des archives du code source ajoutées par GitHub.
