# Phyrexian Duplicator

Prépare des cartes Magic: The Gathering à imprimer à partir d’une liste de deck ou d’un lien Moxfield public. L’application recherche les éditions françaises et anglaises dans Gatherer et Scryfall, avec prévisualisation et choix d’édition avant l’export.

## Lancer l’application

Installe Python 3.13 ou une version ultérieure avec Tkinter, et `uv`. Depuis le dossier des sources, lance les commandes suivantes dans PowerShell.

```powershell
uv sync --locked
uv run python gui.py
```

Colle une decklist ou un lien Moxfield, choisis les langues souhaitées, puis clique sur **Préparer les visuels**. Tu peux modifier les quantités, sélectionner les éditions et les faces, ajouter des cartes au deck préparé et vérifier les visuels signalés. La liste des éditions est translucide pour laisser voir les cartes derrière, et survoler une édition affiche son aperçu à côté de la liste. L’application peut rechercher les jetons associés et démarre en thème sombre.

## Export PDF

L’export place neuf cartes sur chaque page A4. Les cartes mesurent 63,5 × 88,9 mm, avec 0,508 mm entre les cartes et des repères de découpe. Imprime à **100 %** ou en **taille réelle**. L’aperçu signale les cartes introuvables avec une image 404. Pour exporter, chaque carte sélectionnée doit disposer d’un visuel exploitable.

Pour utiliser la ligne de commande avec la decklist d’exemple incluse dans les sources, lance cette commande.

```powershell
uv run python prototype.py deck.txt --out output
```

Les images, le cache et le journal créés localement se trouvent dans `output/`. La préparation d’un nouveau deck nécessite un accès à Moxfield, Gatherer et Scryfall selon les données demandées.

## Développement

```powershell
uv sync --locked --all-groups
uv run ruff check .
uv run pyright
uv run pytest
```

Les instructions du projet figurent dans `AGENTS.md`.

