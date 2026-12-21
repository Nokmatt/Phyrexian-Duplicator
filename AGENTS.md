# Project instructions

## Stack and layout
- Target Python 3.13+, `uv`, PySide6, Pydantic v2, `platformdirs`, Pyright, Ruff, pytest and pytest-qt; `pypdfium2` (dev group) renders PDFs for the quality tests.
- New application code belongs in `src/app/`: `core/` holds domain rules and models; `viewmodels/` coordinates UI state and domain use cases; `views/` contains PySide6 UI; `infra/` contains external I/O and adapters. Tests belong in `tests/`.
- The existing root-level Tkinter scripts are the legacy application. Preserve their current entry points; place new MVVM work under `src/app/` and migrate legacy behavior only as a deliberate feature task.
- `src/app/core/deck_analysis/` holds the Commander deck analysis (legality per CR 903, roles, mana, bracket, power, weaknesses, recommendations); its dated data files live in `src/app/core/data/` and ship with the executable. `src/app/infra/` adapts Scryfall, EDHREC and Commander Spellbook through the cached `json_http.CachedJsonClient`; `src/app/viewmodels/deck_analysis_vm.py` runs the analysis off the UI thread. The « Analyser » tab is the typed Tk module `deck_analysis_tab.py` with its canvas charts in `analysis_charts.py`.
- `packaging/` holds the PyInstaller entry point and spec of the standalone Windows executable (dependency group `build`); `.github/workflows/release.yml` builds it and attaches it to the release of each pushed `v*` tag. The executable relaunches itself with `--generate-pdf` to run the generator, and keeps its work files under the `platformdirs` user data folder.
- `benchmarks/` holds the performance benchmark harness (`uv run python -m benchmarks`, see `docs/performance.md`). It drives the legacy app with offline deterministic doubles, writes to the gitignored `benchmarks/results/`, and only runs on demand; its smoke test has the `benchmark` pytest marker, deselected by default. `PHYREXIAN_DATA_DIR` replaces every user folder of the legacy app, and `PHYREXIAN_PERF=1` enables the opt-in callback timing of `src/app/infra/perf_trace.py`.
- Ruff and Pyright validate `src/app/`, `tests/`, `benchmarks/` and the typed root Tk modules `edition_gallery.py`, `deck_analysis_tab.py` and `analysis_charts.py` (legacy UI widgets backed by `src/app/`); the other legacy root scripts remain outside that scope until deliberately migrated.

## Boundaries
- Keep `core/` and `viewmodels/` free of PySide6 imports. Views depend on viewmodels; viewmodels depend on core abstractions; infrastructure implements ports used by core or viewmodels.
- Keep UI code out of domain logic. Do not perform network, disk, or other blocking work on the UI thread.
- Use Python type annotations. Do not use `Any`. Do not use `# type: ignore` unless the same line explains the specific external limitation and why it is safe.
- Store user data under `platformdirs` locations and build paths with `pathlib.Path`; never rely on the current working directory or hard-coded user paths.

## Changes and validation
- Run `uv run ruff check --fix .` to apply safe lint fixes, then `uv run ruff check .`, `uv run pyright`, and `uv run pytest` before submitting changes. On Windows, run commands that open Tk windows through `uv run python tools/headless.py …`; `uv run pytest -m benchmark` runs the benchmark smoke test.
- Keep changes focused. Use imperative Conventional Commit subjects (`feat:`, `fix:`, `refactor:`, `docs:`, `test:`); do not commit secrets, caches, generated PDFs, or user data.
- Update this file whenever the dependency stack, directory architecture, validation commands, or cross-layer rules change. Put view-only and test-only rules in their scoped `AGENTS.md`; do not copy them into agent personas.

## Python code review
- For a code review request (including “relecture de code”, “revue de code”, “relis ça” about code, or “review mon diff”), explicitly launch the `python_reviewer` subagent with the requested scope. If the client cannot launch that role, follow `.agents/skills/python-code-review/SKILL.md` directly.
- Keep the review read-only and report in French. Make code changes only on a separate, explicit implementation request. When already acting as the reviewer, follow the skill directly without delegating again.
