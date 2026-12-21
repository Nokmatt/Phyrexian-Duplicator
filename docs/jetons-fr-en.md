# Voir et imprimer les jetons en français et en anglais

Étude du client Python Phyrexian Duplicator 1.5.12 · [Ouvrir la galerie comparative](jetons-fr-en.html)

## Mise à jour du client Python

Le [catalogue embarqué](../assets/wizards-tokens.json) comprend 146 paires pour 121 identités Oracle. Le client exclut la carte de substitution vierge de cette étude et ajoute [Gobelin et Shamane FR](https://media.wizards.com/2021/neo/fr_JIwEySqt7l.png) et [EN](https://media.wizards.com/2021/neo/en_JIwEySqt7l.png), en 106 DPI. Les noms de trois images d’Eldraine ont été corrigés d’après leurs numéros imprimés. Le client accepte désormais le WebP fixe et permet de préciser la langue via « Sources de jetons ». Les observations ci-dessous concernent la version initiale 1.5.12.

Chaque entrée de la liste `cards` contient dans l’ordre le numéro, l’identifiant Oracle, le nom anglais, le nom français, le chemin commun aux fichiers vérifiés, la disposition et la ligne de type. Pour élargir le catalogue, contrôler les deux images et les numéros imprimés avant d’enregistrer le chemin commun. Le client n’interroge aucune galerie distante pendant la recherche des éditions.

## Résultat

Wizards publie des images françaises de nombreux jetons, emblèmes et aides de jeu dans ses articles et ses galeries d’extensions. Un résultat vide sur Scryfall en français ne suffit donc pas à conclure qu’un visuel français est introuvable. La meilleure piste est de compléter la recherche de l’application avec ces galeries. Elles fournissent de véritables images localisées, parfois pour des aides de jeu difficiles à retrouver.

L’index local contient **146 paires FR/EN**, soit **292 URL distinctes**. Chaque paire correspond à un visuel de galerie. Plusieurs peuvent représenter le même jeton, une aide ou une illustration alternative. Ce nombre ne mesure ni les types de jetons uniques ni la couverture de tout Magic. Les images restent hébergées par Wizards et nécessitent Internet.

### Utilisation immédiate

1. Ouvrir le fichier HTML dans un navigateur. Rechercher un nom dans une des deux langues, avec ou sans accents. Les flèches permettent de comparer plusieurs illustrations.
2. Contrôler le texte, la couleur, les capacités et la force/endurance. Ouvrir le lien du fichier original dans la langue souhaitée et l’enregistrer. Éviter les captures d’écran.
3. Dans le client Python, sélectionner le jeton, puis « + Visuel personnalisé ». Pour Expérience et Prédiction, exporter au préalable le WebP en PNG à taille inchangée, par exemple dans Paint. Renommer simplement l’extension ne suffit pas.
4. Si le jeton manque complètement, utiliser « + Carte personnalisée » pour l’ajouter manuellement. Vérifier la quantité et le rendu avant impression à 100 %.

Le sélecteur manuel de la version examinée n’accepte que PNG et JPEG. Il reprend la langue de la variante active, ce qui peut laisser une étiquette EN sur un fichier FR ajouté à la main. Le fichier lui-même reste dans sa langue d’origine.

## Exemples directement consultables

| Visuel | Français | Anglais | DPI à taille réelle |
|---|---|---|---:|
| Trésor | [FR](https://media.wizards.com/2023/lci/fr_af990cd7f5.png) | [Treasure](https://media.wizards.com/2023/lci/en_af990cd7f5.png) | 297 |
| Le Monarque (aide) | [FR](https://media.wizards.com/2023/lci/fr_600ed624fa.png) | [The Monarch (Helper)](https://media.wizards.com/2023/lci/en_600ed624fa.png) | 297 |
| Agrément de la cité (aide) | [FR](https://media.wizards.com/2023/lci/fr_228b28765d.png) | [City's Blessing (Helper)](https://media.wizards.com/2023/lci/en_228b28765d.png) | 297 |
| Jeton Orque et Armée (Sauron) | [FR](https://media.wizards.com/2023/ltr/fr_ee62d1444d.png) | [Orc Army (Sauron) token](https://media.wizards.com/2023/ltr/en_ee62d1444d.png) | 258 |
| Jeton Orque et Armée (Uruk-hai) | [FR](https://media.wizards.com/2023/ltr/fr_c7646be192.png) | [Orc Army (Uruk-hai) token](https://media.wizards.com/2023/ltr/en_c7646be192.png) | 258 |
| À l'aventure | [FR](https://media.wizards.com/2023/woe/fr_9f6c000786.png) | [On an Adventure](https://media.wizards.com/2023/woe/en_9f6c000786.png) | 297 |
| Réserve d’énergie | [FR](https://media.wizards.com/2024/mh3/fr_157207e5ce.png) | [Energy Reserve (Play Aid)](https://media.wizards.com/2024/mh3/en_157207e5ce.png) | 297 |
| Manifestation | [FR](https://media.wizards.com/2024/dsk/7XfDXdOLQz5JTd87/fr_f789df9e48.png) | [Manifest](https://media.wizards.com/2024/dsk/7XfDXdOLQz5JTd87/en_f789df9e48.png) | 297 |
| Expérience | [FR](https://media.wizards.com/2025/tdm/fr_75263e0716.webp) | [Experience](https://media.wizards.com/2025/tdm/en_75263e0716.webp) | 258 |
| Prédiction | [FR](https://media.wizards.com/2025/fin/d7HaGQos5Ezg/fr_72686647b6.webp) | [Foretell](https://media.wizards.com/2025/fin/d7HaGQos5Ezg/en_72686647b6.webp) | 297 |

Expérience et Prédiction apparaissent dans la catégorie des aides de jeu. Le titre de galerie peut annoncer un jeton Trésor au verso. La face française a été contrôlée visuellement pour ces deux cartes. Une mention de verso dans ce titre ne doit pas faire imprimer une deuxième carte automatiquement.

## Sources et couverture observée

| Galerie Wizards | Paires retenues | Format et dimensions | Accès |
|---|---:|---|---|
| [Les cavernes oubliées d’Ixalan](https://magic.wizards.com/fr/news/card-preview/the-tokens-of-the-lost-caverns-of-ixalan) | 39 | PNG 744 × 1 039 | Article, dont aides et Commander |
| [Le Seigneur des Anneaux](https://magic.wizards.com/fr/news/card-preview/the-tokens-of-the-lord-of-the-rings-tales-of-middle-earth) | 27 | PNG 646 × 902 | Article, dont deux Orque et Armée |
| [Les friches d’Eldraine](https://magic.wizards.com/fr/news/card-preview/the-tokens-of-wilds-of-eldraine) | 28 | PNG 744 × 1 039 | Article, dont Rôles et À l’aventure |
| [Horizons du Modern 3](https://magic.wizards.com/fr/news/card-preview/the-tokens-of-modern-horizons-3) | 49 | PNG 744 × 1 039 | [Jetons](https://magic.wizards.com/fr/products/modern-horizons-3/card-image-gallery?cigfreshness=all-cards&cigrarity=token) et [aides](https://magic.wizards.com/fr/products/modern-horizons-3/card-image-gallery?cigfreshness=all-cards&cigrarity=helper) |
| [Mornebrune](https://magic.wizards.com/fr/products/duskmourn-house-of-horror/card-image-gallery?cigfreshness=all-cards&cigrarity=helper) | 1 | PNG 744 × 1 039 | Sélection ciblée sur Manifestation |
| [Tarkir](https://magic.wizards.com/fr/products/tarkir-dragonstorm/card-image-gallery?cigfreshness=all-cards&cigrarity=helper) | 1 | WebP 646 × 902 | Sélection ciblée sur Expérience |
| [Final Fantasy](https://magic.wizards.com/fr/products/final-fantasy/card-image-gallery?cigfreshness=all-cards&cigrarity=helper) | 1 | WebP 744 × 1 039 | Sélection ciblée sur Prédiction |

Les trois premiers articles exposent les libellés et les images dans le HTML. Les galeries plus récentes chargent leurs cartes dynamiquement. Il a fallu consulter les éléments rendus et distinguer les filtres de jetons et d’aides. Il existe aussi une catégorie d’emblèmes à explorer pour élargir le catalogue.

Les deux URL de chaque paire ont été relevées dans les versions française et anglaise, puis rapprochées par chemin d’image et identifiant de fichier commun. La galerie locale stocke ce chemin une fois par paire. Cette régularité ne garantit rien sur les extensions non étudiées. Ne jamais fabriquer une URL française en changeant simplement le préfixe d’une image anglaise. Sur la page française d’Horizons du Modern 3, 36 des 99 occurrences observées pour les jetons pointaient vers des fichiers anglais. Après exclusion et dédoublonnage, 48 visuels français appariés restaient, auxquels s’ajoute l’aide Réserve d’énergie.

Le nom de la galerie décrit la famille de produits et ne donne pas nécessairement le code imprimé. Par exemple l’aide Expérience provient de la galerie Tarkir mais porte TDC 0034. La numérotation dans la galerie locale est un repère de navigation interne.

## Pourquoi l’application passe à côté

Dans [gui.py](../gui.py), la recherche de variantes dans `_token_printings` interroge Gatherer et Scryfall. Elle ne dépouille pas les galeries de Wizards. Les relations entre cartes et jetons, le filtrage et les aides de jeu relèvent aussi de [gatherer.py](../gatherer.py). Il faut distinguer la détection du besoin d’un jeton et la recherche d’un fichier dans une langue donnée.

- **Scryfall**. Lors du sondage, les recherches [jetons FR](https://api.scryfall.com/cards/search?q=t%3Atoken%20lang%3Afr%20include%3Aextras&unique=prints) et [Trésor sous son nom canonique](https://api.scryfall.com/cards/search?q=%21%22Treasure%22%20lang%3Afr%20include%3Aextras&unique=prints) n’ont retourné aucun résultat. Les requêtes EN correspondantes annonçaient 2 906 et 103 impressions. Ce sont des résultats datés de l’essai, pas une limite garantie. Les noms, éditions, règles et identifiants restent très utiles. [Experience](https://api.scryfall.com/cards/tc15/0) a même un layout normal dans cette édition. Ne pas limiter toutes les aides à un type ou layout token.
- **Gatherer**. Sur la première page des recherches par nom exact testées, [Treasure](https://gatherer.wizards.com/search?searchTerm=Treasure&cardPrints=true) a donné deux correspondances EN en SLD. Trésor, Orc Army, Energy Reserve, The Monarch et Goblin Shaman n’en ont pas donné. C’est un sondage limité, sans conclusion générale sur l’absence de ces cartes dans la base.
- **[MTGJSON](https://mtgjson.com/data-models/card/card-token/)** apporte des métadonnées et identifiants. Une traduction ou une référence de jeton n’établit pas l’existence d’une image française.
- **[MTG.onl](https://www.mtg.onl/token-finder/)** permet de comparer les besoins d’un deck en jetons. Aucune couverture bilingue exhaustive vérifiée.
- **Proxies**. [MTG Token Maker](https://mtgcardmaker.org/mtg-token-maker) propose un éditeur, l’ajout d’illustrations et une sortie PNG ou PDF. [MTG Cardsmith](https://mtgcardsmith.com/about/frequently-asked-questions) décrit l’impression de créations personnelles. Ce sont des solutions de création manuelle, sans garantie de texte français, de définition ou d’API réutilisable. Aucun fichier de tiers non officiel n’est intégré à la galerie. Pour une création personnalisée, privilégier une illustration autorisée et du texte relu, idéalement composé directement en haute définition.

## Recommandation pour l’intégration

1. **Conserver la relation de jeu.** Partir des références du deck et des jetons associés à la carte, puis résoudre l’identité canonique. Inclure les aides, les emblèmes et les marqueurs. Un échec de traduction ne doit jamais supprimer un jeton.
2. **Éviter les faux rapprochements.** Utiliser l’identifiant Oracle quand disponible, puis vérifier édition, numéro, face, illustration, types, couleurs, capacités et force/endurance. Par exemple [Goblin de LTC](https://api.scryfall.com/cards/tltc/8) et [Goblin de CLB](https://api.scryfall.com/cards/tclb/34) n’ont pas les mêmes capacités. [Orc Army 5](https://api.scryfall.com/cards/tltr/5) et [Orc Army 6](https://api.scryfall.com/cards/tltr/6) partagent en revanche leur identité de jeu. Ne jamais substituer un simple Gobelin au [Gobelin et Shamane de Kamigawa](https://api.scryfall.com/cards/tneo/8). Son visuel français reste à confirmer.
3. **Indexer les sources hors préparation.** Générer un petit manifeste versionné par extension avec URL de provenance, langue réelle, fichier, taille, niveau de validation et correspondance de jeu. Prévoir une file de validation pour les cas ambigus. L’index comparatif fourni ici n’attribue pas automatiquement d’identifiant Oracle aux images.
4. **Préserver la vitesse.** Rechercher localement dans le manifeste. Télécharger à la demande les aperçus visibles et les originaux choisis, avec le cache existant. Ne pas embarquer de navigateur pour parcourir sept galeries à chaque deck. Garder l’anglais accessible si une source est indisponible. Vérifier les conditions de réutilisation avant toute diffusion d’un catalogue ou d’images.
5. **Présenter le choix.** Dans « Choisir l’édition », afficher langue, source réelle, extension et DPI. Conserver le français en priorité par défaut et le choix manuel par exemplaire. Distinguer « Wizards », « Scryfall », « Gatherer » et « Personnalisé ». Proposer de préciser la langue du visuel personnalisé. Une traduction de l’interface ne suffit jamais à classer un scan en français.
6. **Préserver les originaux.** Le sélecteur personnalisé de `gui.py` doit évoluer si l’on veut importer directement les WebP. Le moteur PDF testé les décode déjà. Conserver les dimensions natives et éviter la recompression JPEG. À 63,5 × 88,9 mm, calculer le minimum de la largeur divisée par 2,5 et de la hauteur divisée par 3,5. Il faut 750 × 1 050 px pour 300 DPI. Les images de cet échantillon atteignent environ 258 ou 297 DPI. Agrandir un fichier ne restaure pas le détail.

## Vérifications réalisées

- 288 URL PNG distinctes ont renvoyé un en-tête PNG avec dimensions. Les quatre WebP ont chargé dans Chromium. Les 292 liens reconstitués dans la galerie correspondent aux URL relevées. Des visuels, dont Expérience et Prédiction, ont été lus à l’écran. Il n’y a pas eu de relecture humaine exhaustive des 292 textes ni de décodage complet de tous les PNG.
- Galerie locale sous Chromium. Recherche dans les deux langues, accents, choix de galerie, état vide, boutons, flèches du clavier, largeurs de 390, 960 et 1 420 px sans débordement horizontal du document.
- Sept tests existants réussis dans `tests/test_accessory_tokens.py` et `tests/test_scryfall_token_filter.py`.
- Essai temporaire du moteur Python via `download_card` puis `build_pdf`. Trésor, Orque et Armée, Réserve d’énergie et Expérience en FR et EN, plus Prédiction en FR. PDFium a confirmé une page A4, neuf images aux dimensions natives et neuf emplacements de 63,5 × 88,9 mm. Les URL ont été passées directement au moteur. Cet essai ne valide ni une intégration automatique dans le client, ni une impression physique.
