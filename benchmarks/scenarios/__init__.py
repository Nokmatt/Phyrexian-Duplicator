"""Benchmark scenarios; each module imports ``gui`` (after isolation)."""

from __future__ import annotations

import importlib

from benchmarks.harness import Scenario

# Scenario name: (module, class). Imported on demand: they import gui.
OFFLINE: dict[str, tuple[str, str]] = {
    "startup": ("startup", "StartupScenario"),
    "prepare": ("prepare", "PrepareScenario"),
    "prepare-rich": ("prepare", "RichPrepareScenario"),
    "scroll": ("scroll", "ScrollScenario"),
    "interactions": ("interactions", "InteractionsScenario"),
    "edition": ("edition", "EditionScenario"),
    "pdf": ("pdf", "PdfScenario"),
    "session": ("session", "SessionScenario"),
    "memory": ("memory", "MemoryScenario"),
}


def scenario_named(name: str, url: str | None = None) -> Scenario:
    if name == "moxfield":
        from benchmarks.scenarios.moxfield import MoxfieldScenario

        if not url:
            raise ValueError("le scénario moxfield demande une URL")
        return MoxfieldScenario(url)
    if name not in OFFLINE:
        raise ValueError(f"scénario inconnu : {name}")
    module_name, class_name = OFFLINE[name]
    module = importlib.import_module(f"benchmarks.scenarios.{module_name}")
    factory: type[Scenario] = getattr(module, class_name)
    return factory()
