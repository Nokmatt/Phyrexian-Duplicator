# Performance

Le dossier `benchmarks/` contient un banc de mesure de l’application Tk
(`gui.py`). Il pilote la vraie `DeckPrintApp` dans des scénarios
reproductibles et écrit des résultats JSON et un résumé lisible. Il ne
modifie pas l’application : il mesure seulement. Il ne tourne pas avec
`uv run pytest` ; seul un test de fumée existe, désélectionné par défaut
(marqueur `benchmark`).

## Lancer le banc

Les commandes suivantes se lancent dans PowerShell sous Windows 11, depuis le
dossier des sources, après `uv sync --locked --all-groups`.

### Sans fenêtre à l’écran (recommandé)

`tools/headless.py` lance la commande sur un bureau Windows invisible : les
fenêtres Tk y sont créées et dessinées, mais rien n’apparaît à l’écran et le
focus n’est jamais volé. Tu peux continuer à travailler pendant la mesure.

```powershell
uv run python tools/headless.py uv run python -m benchmarks all
```

Un seul scénario, avec d’autres réglages :

```powershell
uv run python tools/headless.py uv run python -m benchmarks scroll --repeat 5 --warmup 1
uv run python tools/headless.py uv run python -m benchmarks prepare --attribute
uv run python tools/headless.py uv run python -m benchmarks pdf --profile
```

### Avec la fenêtre visible

La même commande sans `tools/headless.py` ouvre la fenêtre sur ton écran.
Ne touche ni la souris ni le clavier pendant la mesure : un survol ou un clic
change ce qui est mesuré.

```powershell
uv run python -m benchmarks all
```

### Options

| Option | Effet |
|---|---|
| `<scénario>` | `startup`, `prepare`, `scroll`, `interactions`, `edition`, `pdf`, `session`, `memory`, ou `all` (tous, dans cet ordre) ; `prepare-rich` se lance seul. |
| `--repeat N` | Tours mesurés (3 par défaut). |
| `--warmup N` | Tours d’échauffement, exécutés mais non comptés (1 par défaut). |
| `--out DOSSIER` | Dossier des résultats (`benchmarks/results` par défaut). |
| `--profile` | Profil `cProfile` de chaque scénario : fichier `.prof` et texte des 40 fonctions les plus coûteuses. Les durées mesurées pendant ce profilage sont gonflées : ne les compare pas à une mesure sans `--profile`. |
| `--attribute` | Active `PHYREXIAN_PERF=1` : chaque blocage de l’interface est attribué au callback Tk responsable. Équivaut à `$env:PHYREXIAN_PERF = "1"` avant la commande. |
| `--smoke` | Tailles minuscules : vérifie que tout fonctionne, ne mesure rien d’utile. |
| `--latency-ms X` | Latence simulée de chaque image téléchargée hors ligne (0 par défaut). |

### Durée attendue

Sur un poste de bureau récent (Ryzen 9, 2026) :

- `all` avec les réglages par défaut (1 échauffement + 3 tours) : 12 à 15 minutes.
  Le défilement (`scroll`, 16 combinaisons de taille et d’affichage) en prend
  plus de la moitié.
- `all --repeat 1 --warmup 0` : environ 4 minutes.
- `all --smoke --repeat 1 --warmup 0` : moins d’une minute.

### Où sont les résultats

Chaque lancement crée `benchmarks/results/<date-heure>/` (ignoré par git) :

- `bench-<date-heure>.json` : environnement, options, et pour chaque scénario
  toutes les mesures (médiane, p95, p99, min, max, moyenne), les détails et les
  blocages de l’interface ;
- `bench-<date-heure>.md` : le même contenu en tableaux lisibles ;
- avec `--profile` : `<scénario>.prof` et `<scénario>-top.txt`.

Le chemin des deux fichiers s’affiche à la fin. Le code de sortie vaut 0 si
tous les scénarios ont réussi, 1 sinon (l’erreur figure dans le résumé).

### Lire les résultats

- **Échantillons** : « n » compte les échantillons des tours mesurés, sans
  l’échauffement. Une mesure par tour (`export_ms`) ou une par pas (`busy_ms`
  du défilement : un échantillon par pas de molette). Le p99 n’apparaît
  qu’à partir de 100 échantillons. Compare d’abord les médianes, puis le p95.
- **Suffixes** : `_ms` millisecondes, `_mb` mégaoctets, `_kb` kilooctets ;
  sans suffixe, un nombre (`tk_widgets`, `steps`, `calls`).
- **`ui_ms` / `busy_ms`** : temps passé par le thread Tk pour une action et
  tout ce qu’elle a déclenché. C’est le coût réel pour l’interface.
- **`settle_ms` / `step_ms`** : temps écoulé jusqu’à ce que l’interface soit
  stable. Il inclut les délais volontaires de l’application : 12 ms de
  regroupement de la molette, 12 ms avant de synchroniser les tuiles, 100 ms
  avant d’appliquer une recherche.
- **`longest_event_ms`** et **`frames_over_16ms`** : le plus long événement
  Tk d’un pas, et le nombre de pas dont un événement a dépassé 16,7 ms, soit
  une image manquée à 60 Hz.
- **Blocages de l’UI** : une boucle `after` de 4 ms mesure son propre retard.
  Au-delà de 16,7 ms, le blocage est perceptible ; au-delà de 50 ms, il est
  gênant. Le résumé donne leur nombre, le pire et les responsables. Sans
  `--attribute`, le responsable est « unknown » sauf pendant une action du
  banc (« benchmark: … »). Avec `--attribute`, c’est le callback Tk
  (`after:_sync_virtual_tiles`, `DeckPrintApp._poll_events`…) et, entre
  parenthèses, sa durée ; « dont » nomme la méthode instrumentée la plus
  lente qu’il a appelée.
- **Étapes de la préparation** (`prepare`) : pour chaque étape, le nombre
  d’appels, le temps cumulé (sur tous les threads, il peut donc dépasser la
  durée totale), l’appel le plus long et le moment où l’étape s’est terminée,
  compté depuis le clic.

## Scénarios

Tous les scénarios hors ligne utilisent un dossier de données temporaire et
vide (`PHYREXIAN_DATA_DIR`), supprimé à la fin, et un monde de cartes
déterministe : mêmes noms, mêmes impressions et mêmes images à chaque
lancement. Les métadonnées Gatherer et Scryfall sont remplacées par des
doublures instantanées ; les images (PNG de 745 × 1040 environ 1,4 Mo, JPEG
réduits) sont servies par un faux transport `requests` et passent par le vrai
code de téléchargement, de cache, de miniatures et de mesure DPI. Aucun accès
réseau n’a lieu.

| Scénario | Ce qui est mesuré |
|---|---|
| `startup` | Démarrage à froid dans un nouveau processus : import de `gui`, construction de l’UI, premier affichage utilisable, nombre de widgets ; plus les imports les plus lents (`-X importtime`). |
| `prepare` | Préparation d’une decklist de 100 cartes, caches vides : durée totale, première tuile et première image visibles, images visibles, fin des vérifications, étapes (lecture, résolution, téléchargement, miniatures, DPI, installation dans l’UI), blocages. |
| `prepare-rich` | La même préparation aux volumes d’un vrai deck Moxfield : 20 à 49 impressions par carte et 20 lignes de journal Gatherer par carte. Hors de `all` : à lancer seul (`python -m benchmarks prepare-rich`). |
| `scroll` | Défilement pas à pas (3 crans de molette) de 100 puis 250 cartes en grille 3 à 8 colonnes (1600 × 900), en liste (1600 × 900) et en liste compacte (fenêtre minimale 1100 × 800) : temps par pas, p50/p95/p99, images manquées, nombre de widgets Tk et de tuiles. |
| `interactions` | Affichage grille/liste, colonnes, thème et palette, frappe dans la recherche, filtres, panneau des filtres, quantité, retrait et ajout de cartes. |
| `edition` | Fenêtre « Choisir l’édition » d’une carte à 300 impressions : ouverture, grande image, miniatures visibles, défilement de la liste, changement d’édition, fermeture. |
| `pdf` | Génération du PDF d’un deck de 100 cartes par le vrai bouton (processus générateur compris) : durée, mémoire maximale du générateur, mémoire Python de l’interface, taille et pages du fichier. |
| `session` | Enregistrement d’un deck de 100 cartes en JSON, puis réouverture jusqu’aux images visibles et aux vérifications terminées. |
| `memory` | Mémoire après trois préparations successives du même deck, après vidage de l’aperçu et après « Supprimer le cache » : mémoire tracée, mémoire résidente, objets Python, widgets, taille de chaque cache, et lignes de code dont la mémoire a grandi entre la 2ᵉ et la 3ᵉ préparation. |

### Deck Moxfield réel

```powershell
uv run python tools/headless.py uv run python -m benchmarks moxfield https://moxfield.com/decks/<identifiant>
```

Ce scénario n’est jamais lancé par `all` ni par les tests. Il utilise le vrai
réseau exactement comme l’application : une seule requête Moxfield (l’import),
puis Gatherer, Scryfall (au plus une requête toutes les 0,5 s) et les images,
avec les cadences de l’application. Il enchaîne import, préparation,
défilement, fenêtre d’édition de la carte la plus riche en impressions, puis
PDF, avec le détail par étape et le temps passé par fournisseur réseau
(`net.moxfield`, `net.gatherer`, `net.scryfall`, `net.images`). Il fait un
seul tour quels que soient `--repeat` et `--warmup`, avec des caches vides :
compte plusieurs minutes pour un deck de 100 cartes.

## Mesurer le démarrage des imports

```powershell
uv run python -X importtime -c "import gui" 2> importtime.txt
```

Chaque ligne de `importtime.txt` donne le temps propre et le temps cumulé
(en microsecondes) d’un module. Le scénario `startup` en extrait les 15 plus
lents.

## Instrumentation de l’application (`PHYREXIAN_PERF`)

Sans la variable d’environnement `PHYREXIAN_PERF=1`, l’application ne change
rien : `src/app/infra/perf_trace.py` lit la variable une fois au démarrage et
n’enveloppe aucune fonction. Avec la variable :

- chaque callback Python appelé par Tk (minuteries `after`, liaisons
  d’événements, commandes de boutons, traces de variables) est chronométré
  sous son nom ;
- les gestionnaires que `_poll_events` appelle pour les événements des
  threads, et quelques méthodes de mise en page de l’aperçu
  (`PERF_TRACED_METHODS` dans `gui.py`), sont chronométrés comme appels
  imbriqués.

Les mesures restent en mémoire (200 000 au plus) ; seul le banc les lit.

## Limites

- Les scénarios hors ligne mesurent le travail local de l’application ; les
  attentes réseau et les cadences de Gatherer et Scryfall ne sont mesurées
  que par le scénario `moxfield`.
- Le banc fait tourner la boucle d’événements Tk lui-même (`dooneevent`) au
  lieu de `mainloop`, et suspend le ramasse-miettes automatique pendant
  qu’une fenêtre est ouverte (comme les tests) : des collectes complètes ont
  lieu entre les tours.
- Les mesures dépendent de la machine, de sa charge et de l’écran du bureau
  invisible : compare des résultats obtenus sur le même poste.

## Campagne d’optimisation de décembre 2026

### Protocole

- Référence : le commit `a3a64f4` (code de `main` plus le banc, les filets
  de qualité et les mises à jour de dépendances), comparé à
  `feat/optimisation`, sur le même poste (Windows 11, Ryzen 9 7900X3D,
  Python 3.15.2, Tk 9.0), sur le bureau invisible, sans autre charge.
- Banc hors ligne complet (`all --attribute`, 3 tours) et `prepare-rich`,
  lancés en alternance avant, après, avant, après ; le scénario `pdf` a été
  relancé seul deux fois de plus de chaque côté.
- Decks Moxfield réels : un lien différent par exécution, jamais réutilisé ;
  decks 3, 5 et 7 sur l’ancien code, 4 et 8 sur le nouveau (l’exécution du
  deck 6 a été interrompue après sa requête Moxfield : le lien n’a pas été
  relancé).
- Qualité : `tests/test_pdf_quality.py`, `tests/test_image_fingerprints.py`
  et `tests/test_end_to_end.py` comparent les flux d’images du PDF octet par
  octet, le rendu des pages pixel par pixel et les images affichées ; aucune
  empreinte n’a été régénérée.

### Résultats (médianes des deux passages alternés)

| Mesure | Avant | Après | Écart |
|---|---:|---:|---:|
| Démarrage jusqu’à la fenêtre utilisable | 518 ms | 385 ms | −26 % |
| Import de `gui` | 224 ms | 100 ms | −56 % |
| Préparation de 100 cartes (fin) | 3,4 s | 2,1 s | −37 % |
| Thread de l’interface occupé pendant la préparation | 2,3 s | 0,75 s | −67 % |
| `prepare-rich` : interface occupée (total) | 8,2 s | 1,4 s | −83 % |
| Passage en vue grille / liste | 320 / 460 ms | 269 / 390 ms | −18 % |
| 8 colonnes | 416 / 344 ms | 289 / 251 ms | −29 % |
| Réouverture d’un deck enregistré | 631 ms | 487 ms | −20 % |
| Défilement 250 cartes, grille 8 (occupé par cran, médiane) | 73 ms | 44 ms | −39 % |
| Défilement 250 cartes, grille 7 | 64 ms | 35 ms | −45 % |
| Défilement 250 cartes, liste | 118–143 ms | 103–105 ms | −20 % |
| Export PDF de 100 cartes | 9,8 s | 3,3–4,0 s | −60 % |
| Mémoire maximale du générateur PDF | 557 Mo | 396 Mo | −29 % |

Decks Moxfield réels (un deck par ligne, decks différents) :

| Deck | Code | Interface occupée | Plus long blocage | Mise en place | Export PDF | Mémoire PDF |
|---|---|---:|---:|---:|---:|---:|
| 3 | avant | 14,2 s | 259 ms | 259 ms | 7,4 s | 416 Mo |
| 5 | avant | 12,5 s | 237 ms | 237 ms | 6,3 s | 361 Mo |
| 7 | avant | 16,3 s | 245 ms | 244 ms | 5,6 s | 295 Mo |
| 4 | après | 7,5 s | 94 ms | 61 ms | 2,5 s | 277 Mo |
| 8 | après | 8,2 s | 100 ms | 57 ms | 2,5 s | 286 Mo |

Taille et nombre de pages des PDF du banc : identiques avant et après.

### Optimisations retenues

- `perf: load requests, reportlab and other unneeded modules after startup`
  et `perf: keep ReportLab off the startup path…` : imports paresseux
  (PEP 810, `__lazy_modules__`, ignoré avant Python 3.15) ; les threads
  d’aperçu créent leur session HTTP à leur premier travail.
- `perf: scroll the hidden generation log only once it is shown` : chaque
  `see("end")` sur le journal remesurait tout le texte ; avec les milliers de
  lignes d’un vrai deck, le coût croissait comme le carré du journal.
- `perf: run the window icon handlers for the toplevel only` : les liaisons
  `<Map>`/`<Destroy>` de la fenêtre s’exécutaient pour chaque widget.
- `perf: skip redundant horizontal scrollbar updates of the preview` : la
  barre horizontale redessinait son image étirée à chaque cran vertical.
- `perf: prepare PDF images in parallel worker threads` et
  `perf: free each PDF image stream once it is written into the file` :
  décodage et compression des images du PDF en parallèle, octets identiques.

### Écartées ou sans gain

- Décodage PNG par Tk au lieu de Pillow (pixels identiques, plus lent).
- Enregistrement du deck en arrière-plan (changerait le moment des messages).
- Thème, palette, panneau de filtres : le coût est le travail de Tk lui-même.
- Import paresseux de `requests` dans le générateur PDF : 1 à 3 %.
- Taille de la marge de tuiles (`PREVIEW_TILE_OVERSCAN_ROWS`) : sans effet.

### Budgets non atteints

- Défilement : 16 ms au p95 par cran avec 250 cartes. Le code Python ne prend
  que 3 à 12 ms par cran ; le reste est le travail de Tk pour afficher
  (5–6 ms) ou déplacer (1–3 ms) chaque tuile, qui dépend du nombre de widgets
  par tuile. L’atteindre demanderait de changer la structure des tuiles.
- Aucun blocage de plus de 50 ms : il en reste pendant le défilement des
  listes et au début de chaque export PDF (le même nombre avant et après).
