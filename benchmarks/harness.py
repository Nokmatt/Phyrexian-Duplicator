"""Scenario contract, measured rounds and result files."""

from __future__ import annotations

import cProfile
import io
import json
import pstats
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from benchmarks.isolation import Isolation
from benchmarks.jsontypes import JsonObject, JsonValue
from benchmarks.stats import summarize
from benchmarks.tk_runtime import BlockReport, UiBlockMonitor

PROFILE_TOP = 40


@dataclass(frozen=True, slots=True)
class Options:
    repeat: int
    warmup: int
    smoke: bool
    profile: bool
    out_dir: Path
    latency_ms: float = 0.0


@dataclass(slots=True)
class Context:
    """What a scenario receives: options, isolation and its measurements."""

    options: Options
    isolation: Isolation
    metrics: dict[str, list[float]] = field(default_factory=lambda: {})
    info: JsonObject = field(default_factory=lambda: {})
    blocks: BlockReport = field(default_factory=BlockReport)
    measuring: bool = True

    def rounds(
        self, repeat: int | None = None, warmup: int | None = None
    ) -> Iterator[int]:
        """Yield warmup rounds (not recorded), then measured rounds."""
        warm = self.options.warmup if warmup is None else warmup
        count = self.options.repeat if repeat is None else repeat
        for index in range(warm + count):
            self.measuring = index >= warm
            yield index
        self.measuring = True

    def add(self, name: str, value: float) -> None:
        if self.measuring:
            self.metrics.setdefault(name, []).append(float(value))

    def extend(self, name: str, values: list[float]) -> None:
        if self.measuring:
            self.metrics.setdefault(name, []).extend(float(value) for value in values)

    def collect_blocks(self, monitor: UiBlockMonitor) -> None:
        blocks, ticks = monitor.take()
        if self.measuring:
            self.blocks.add(blocks, ticks)

    def size(self, full: int, smoke: int) -> int:
        return smoke if self.options.smoke else full


class Scenario(Protocol):
    name: str
    title: str

    def run(self, context: Context) -> None: ...


@dataclass(slots=True)
class ScenarioResult:
    name: str
    title: str
    status: str
    duration_s: float
    context: Context
    error: str | None = None
    profile_files: list[str] = field(default_factory=lambda: list[str]())

    def as_json(self) -> JsonObject:
        metrics: JsonObject = {
            name: dict(summarize(values).as_json())
            for name, values in sorted(self.context.metrics.items())
            if values
        }
        files: list[JsonValue] = list(self.profile_files)
        return {
            "name": self.name,
            "title": self.title,
            "status": self.status,
            "error": self.error,
            "duration_s": round(self.duration_s, 2),
            "metrics": metrics,
            "info": self.context.info,
            "ui_blocks": self.context.blocks.as_json(),
            "profile_files": files,
        }


def _write_profile(profiler: cProfile.Profile, out_dir: Path, name: str) -> list[str]:
    prof = out_dir / f"{name}.prof"
    profiler.dump_stats(prof)
    text = io.StringIO()
    stats = pstats.Stats(profiler, stream=text)
    stats.sort_stats(pstats.SortKey.CUMULATIVE).print_stats(PROFILE_TOP)
    stats.sort_stats(pstats.SortKey.TIME).print_stats(PROFILE_TOP)
    top = out_dir / f"{name}-top.txt"
    top.write_text(text.getvalue(), encoding="utf-8")
    return [str(prof), str(top)]


def run_scenario(
    scenario: Scenario,
    options: Options,
    isolation: Isolation,
    log: Callable[[str], None],
) -> ScenarioResult:
    isolation.reset()
    context = Context(options, isolation)
    profiler = cProfile.Profile() if options.profile else None
    start = time.perf_counter()
    log(f"== {scenario.name} : {scenario.title}")
    try:
        if profiler is not None:
            profiler.enable()
        try:
            scenario.run(context)
        finally:
            if profiler is not None:
                profiler.disable()
        status, error = "ok", None
    except Exception as exc:  # One failing scenario must not stop the others.
        status, error = "error", "".join(traceback.format_exception(exc))
        log(error)
    result = ScenarioResult(
        scenario.name,
        scenario.title,
        status,
        time.perf_counter() - start,
        context,
        error,
    )
    if profiler is not None:
        result.profile_files = _write_profile(profiler, options.out_dir, scenario.name)
    log(f"   {status} en {result.duration_s:.1f} s")
    return result


def write_results(
    out_dir: Path,
    stamp: str,
    environment: JsonObject,
    options: Options,
    results: list[ScenarioResult],
    summary: str,
) -> tuple[Path, Path]:
    payload: JsonObject = {
        "schema": 1,
        "environment": environment,
        "options": {
            "repeat": options.repeat,
            "warmup": options.warmup,
            "smoke": options.smoke,
            "profile": options.profile,
            "latency_ms": options.latency_ms,
        },
        "scenarios": [result.as_json() for result in results],
    }
    json_path = out_dir / f"bench-{stamp}.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary_path = out_dir / f"bench-{stamp}.md"
    summary_path.write_text(summary, encoding="utf-8")
    return json_path, summary_path
