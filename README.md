# Phyrexian Duplicator

Prépare des cartes Magic: The Gathering à imprimer à partir d’une liste de deck ou d’un lien public Moxfield, Archidekt ou EDHREC. L’application recherche les éditions françaises et anglaises dans Gatherer et Scryfall, avec prévisualisation et choix d’édition avant l’export.

## Télécharger l’application (Windows)

Sur la page [Releases](https://github.com/Nokmatt/Phyrexian-Duplicator/releases), télécharge `Phyrexian-Duplicator-<version>-windows.exe`, puis double-clique dessus. Aucune installation n’est nécessaire : ni Python, ni dépendances, ni code source. Au premier lancement, Windows SmartScreen peut afficher un avertissement, car l’exécutable n’est pas signé : clique sur **Informations complémentaires**, puis sur **Exécuter quand même**.

La version autonome enregistre son cache et ses images dans `%LOCALAPPDATA%\Phyrexian Duplicator\output`.

## Lancer depuis les sources

Installe Python 3.13 ou une version ultérieure avec Tkinter, et `uv`. Depuis le dossier des sources, lance les commandes suivantes dans PowerShell.

```powershell
uv sync --locked
uv run python gui.py
```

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

La capsule DPI indique la résolution du visuel le moins défini parmi les faces
et exemplaires retenus. Dans la fenêtre d'édition, **Carte précédente** applique
les choix avant de revenir à la carte précédente. La poubelle retire des
exemplaires de l'impression. Sur la dernière carte éditable affichée,
**Passer à l'impression** applique les choix et ouvre l'onglet PDF.

## Export PDF

L’export place neuf cartes sur chaque page A4. Les cartes mesurent 63,5 × 88,9 mm, avec 0,508 mm entre les cartes et des repères de découpe. Imprime à **100 %** ou en **taille réelle**. L’aperçu signale les cartes introuvables avec une image 404. Pour exporter, chaque carte sélectionnée doit disposer d’un visuel exploitable.

Le journal de génération affiche les dernières lignes par défaut.
Clique sur **Agrandir le journal** pour voir davantage de lignes.
Il se déploie automatiquement si la génération échoue.

Pour utiliser la ligne de commande avec la decklist d’exemple incluse dans les sources, lance cette commande.

```powershell
uv run python prototype.py deck.txt --out output
```

Les images, le cache et le journal créés localement se trouvent dans `output/`. Dans l’interface, le PDF est enregistré par défaut dans le dossier Téléchargements ; tu peux choisir un autre dossier de destination.

Les icônes de l’en-tête (corbeille, disquette, dossier) correspondent à **Supprimer le cache**, **Enregistrer le deck** et **Ouvrir un deck** ; leur libellé s’affiche au survol et au focus clavier. Le bouton **Enregistrer le deck** sauvegarde le deck préparé dans un fichier JSON, et **Ouvrir un deck** le recharge avec les quantités, les tokens, les éditions, les faces et les choix propres à chaque exemplaire. À la fermeture, l’application sauvegarde aussi le travail en cours. Au lancement suivant, une fenêtre propose de **reprendre le dernier deck**, y compris une préparation interrompue avec les éditions déjà choisies, ou de commencer un **nouveau deck**. Une sauvegarde illisible est mise de côté sous le nom `last-deck.illisible-<date>.json` au lieu d’être écrasée. Le bouton **Arrêter**, à côté de la barre de progression, interrompt le traitement en cours, générateur de PDF compris. **Supprimer le cache** efface le cache des visuels de cartes et les images téléchargées pour libérer de la place ; les visuels sont retéléchargés quand ils redeviennent nécessaires.

La préparation d’un nouveau deck nécessite un accès à la source du deck, à Gatherer et Scryfall selon les données demandées.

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
