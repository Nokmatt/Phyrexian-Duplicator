"""Smoke run of every offline benchmark scenario, at tiny sizes.

Deselected by default (marker ``benchmark``). Run it headless on Windows:
``uv run python tools/headless.py uv run pytest -m benchmark``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from benchmarks.cli import OFFLINE_ORDER

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.benchmark
def test_every_offline_scenario_runs_once_at_tiny_sizes(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.pop("PHYREXIAN_DATA_DIR", None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks",
            "all",
            "--smoke",
            "--repeat",
            "1",
            "--warmup",
            "0",
            "--attribute",
            "--out",
            str(tmp_path),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=170,
    )
    assert completed.returncode == 0, (
        completed.stdout[-4000:] + completed.stderr[-4000:]
    )
    [result] = list(tmp_path.glob("*/bench-*.json"))
    payload = cast(dict[str, object], json.loads(result.read_text(encoding="utf-8")))
    scenarios = cast(list[dict[str, object]], payload["scenarios"])
    assert [scenario["name"] for scenario in scenarios] == list(OFFLINE_ORDER)
    assert all(scenario["status"] == "ok" for scenario in scenarios)
    assert all(scenario["metrics"] for scenario in scenarios)
    environment = cast(dict[str, object], payload["environment"])
    assert environment["dependencies"] and environment["tcl_tk"]
    assert list(tmp_path.glob("*/bench-*.md"))
