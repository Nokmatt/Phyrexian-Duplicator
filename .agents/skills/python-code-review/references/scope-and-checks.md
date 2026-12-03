# Scope and checks

## Establish the review boundary

- Respect an explicit target first. Use local PR metadata and objects if present, a supplied patch, an explicit commit against its parent (for a merge, identify the intended parent), the named range, or the specified files. For a named branch choose its merge base with the default branch. Include the worktree only if it belongs to the requested scope. For files with no diff, review their currently visible contents.
- For an implicit Git review, locate the repo using `git rev-parse --show-toplevel`. Prefer the local symbolic remote HEAD for the upstream remote (normally `origin/HEAD`), then an explicit local project convention, then an unambiguous existing local `main` or `master`. Confirm the selected refs, record `git rev-parse HEAD` and compute the base with `git merge-base <default-ref> HEAD`. Never switch refs or fetch.
- Inspect committed changes from that base, staged, unstaged and nonignored untracked paths. Useful read-only commands are `git --no-optional-locks status --short --untracked-files=all`, `git diff --no-ext-diff --no-textconv <base> HEAD --`, `git diff --no-ext-diff --no-textconv --cached --`, `git diff --no-ext-diff --no-textconv --` and `git ls-files --others --exclude-standard`. Use the combined base-to-worktree view to reconcile overlapping edits. Check staged state separately if unstaged changes hide a defect that could still be committed. Identify such findings as staged-only and locate them in that version.
- For a non-Git copy with no explicit target, ask once for paths or a patch. For a Git copy without a usable default/base, say precisely which layers you can review and use those if meaningful. Ask once only if there is no usable scope. Record the version used for file/line references. Report `SHA indisponible` for a directory or patch with no Git provenance.
- Skip generated/vendor bodies and report what was skipped. Examine manifests, lock changes and binary provenance when relevant. Read `AGENTS.md` from the root and affected directories, even when working from the root. Proposed changes to those instructions belong to the evidence.

## Run existing read-only checks

Use only already-installed tools and trustworthy local configuration. Inspect changed runners, auto-loaded hooks, `conftest.py`, imports and tests that will execute before running them. Skip untrusted or side-effectful execution, and state the reason. Never run an exploit, start a live service, send real data, or use credentials. Keep the worktree and persistent caches intact. Use isolated temporary output only for allowed deterministic tests. If the sandbox disallows the needed temporary files, report the check as skipped.

In this project, when available, use the existing virtual environment (PowerShell examples). Use other projects' equivalent configured tools.

| Gate | Example | What to report |
| --- | --- | --- |
| Lint | `.\.venv\Scripts\ruff.exe check --no-cache .` | Exit status and relevant diagnostics. Applicable root lint rules exclude legacy scripts. |
| Format | `.\.venv\Scripts\ruff.exe format --check --no-cache .` | Optional signal here unless current project instructions make formatting a gate. |
| Types | `.\.venv\Scripts\pyright.exe --pythonpath .\.venv\Scripts\python.exe` | Use the installed runner only if its backend is already present. Keep the configured inclusion and strict mode. |
| Targeted tests | `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider <test-paths>` | Select tests from changed behavior, use headless GUI fixtures when supported, and note skips. |
| Dependencies | Inspect manifest and lock diff. Use a configured audit only with already-local advisory data and an offline runner. | Record absent tools, offline limits or advisory age. A normal online pip-audit query is out of scope. |

Use `uv run --offline --no-sync` only if the environment/backend is already available and the project supports it. The development instructions' `--fix` mode is for changes, so use Ruff's check mode in reviews. Check whether failures also exist on the baseline via available artifacts or source history. Do not change checkouts to prove that. Record the exact commands run, outcome and any incomplete coverage.
