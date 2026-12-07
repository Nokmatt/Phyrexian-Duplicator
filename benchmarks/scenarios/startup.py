"""Scenario 1: cold start, from the interpreter to a usable window."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

from benchmarks.environment import REPO_ROOT
from benchmarks.harness import Context
from benchmarks.jsontypes import JsonValue

IMPORT_TOP = 15
PROBE_TIMEOUT_S = 120
_NS_PER_MS = 1_000_000


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    # Startup is measured as users get it: without the callback timing.
    env.pop("PHYREXIAN_PERF", None)
    env["PYTHONUTF8"] = "1"
    return env


def _probe(extra: list[str]) -> tuple[float, dict[str, float], str]:
    """Run one cold start; return its wall time, its report and its stderr."""
    command = [sys.executable, *extra, "-m", "benchmarks.startup_probe"]
    # A file, not a pipe: -X importtime fills a pipe before the report line.
    with tempfile.TemporaryFile("w+", encoding="utf-8") as errors:
        start = time.perf_counter_ns()
        process = subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env=_child_env(),
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
        )
        assert process.stdout is not None
        line = process.stdout.readline()
        shown = time.perf_counter_ns()
        try:
            process.communicate(timeout=PROBE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
        errors.seek(0)
        stderr = errors.read()
    if process.returncode != 0 or not line.strip():
        raise RuntimeError(
            f"démarrage en échec ({process.returncode}) : {stderr[-2000:]}"
        )
    report = {key: float(value) for key, value in json.loads(line).items()}
    return (shown - start) / _NS_PER_MS, report, stderr


def parse_importtime(stderr: str, top: int = IMPORT_TOP) -> list[JsonValue]:
    """Slowest imports by cumulative time from ``python -X importtime``."""
    rows: list[tuple[int, int, str]] = []
    for line in stderr.splitlines():
        if not line.startswith("import time:") or "|" not in line:
            continue
        parts = [part.strip() for part in line.removeprefix("import time:").split("|")]
        if len(parts) != 3 or not parts[0].isdigit():
            continue
        rows.append((int(parts[1]), int(parts[0]), parts[2].strip()))
    rows.sort(reverse=True)
    return [
        {"module": name, "cumulative_ms": cumulative / 1000, "self_ms": own / 1000}
        for cumulative, own, name in rows[:top]
    ]


class StartupScenario:
    name = "startup"
    title = "Démarrage : imports, construction de l’UI, premier affichage utilisable"

    def run(self, context: Context) -> None:
        for _ in context.rounds():
            wall_ms, report, _stderr = _probe([])
            context.add("process_to_display_ms", wall_ms)
            for key, value in report.items():
                context.add(key, value)
        _wall, _report, stderr = _probe(["-X", "importtime"])
        context.info["slowest_imports"] = parse_importtime(stderr)
        context.info["importtime_command"] = (
            'uv run python -X importtime -c "import gui" 2> importtime.txt'
        )
