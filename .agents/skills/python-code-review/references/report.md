# Report format

Return the report in French. Use a short Markdown heading or bold label for each section and precise line anchors. Include only sections with useful content, plus the verdict, checks and limits.

- **Verdict** — `OK` if no actionable issue remains in the reviewed scope, `OK avec remarques` for non-blocking issues or material verification limits, `Modifications demandées` for regressions that merit fixing before merge.
- **Constats** — Order by severity. **Bloquant** stops delivery because the change creates an immediate critical security, data-loss or critical-path failure. **Majeur** is a significant reachable functional, security or compatibility regression. **Mineur** has limited scope and a well-defined failure. **Nit** is an optional small improvement with a concrete benefit. Omit tool-covered style.
- Per finding give `chemin:ligne`, category, scenario and impact, evidence, minimal fix and confidence **haute** or **moyenne**. Anchor to a changed line and cite the supporting caller, test, contract or documentation. State when evidence is static. Use separate **Questions** for low confidence and **Préexistant** only when relevant.
- **Tests manquants** — Name the untested behavior and expected result. Avoid repeating the findings.
- **Vérifications** — Record reviewed SHA/base and worktree state or explain the absence of a SHA. List commands actually run and results, distinguishing passed, failed and skipped. State unverified risks and exclusions. Do not write files or post external comments.

## Examples

**Good** — Majeur · Exactitude · `src/export.py:42` · Confiance haute. Une sélection de zéro carte déclenche une division par zéro, car le point d’entrée transmet une liste vide et le calcul divise par sa longueur. Preuve statique dans `src/dialog.py:81` et `src/export.py:42`. Ajouter le retour anticipé prévu par le contrat.

**Good** — Mineur · Concurrence · `src/app/views/refresh.py:29` · Confiance haute. Fermer la fenêtre pendant la lecture laisse le rappel modifier un widget détruit. Le worker conserve le rappel et le chemin de fermeture ne le déconnecte pas. Invalider la génération de ce rappel à la fermeture et couvrir la fermeture pendant une lecture.

**Reject** — « L’asynchrone pourrait poser des problèmes » ne donne ni chemin, ni effet observable, ni preuve. Vérifier l’appel, le contrat et le déclencheur avant de publier. Une virgule déjà signalée par Ruff ne mérite pas un constat de revue.
