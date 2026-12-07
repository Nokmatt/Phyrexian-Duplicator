"""Time the steps of a preparation, on whichever thread they run.

The benchmark wraps chosen functions of the application for one round (the
application itself is unchanged): each call records its interval. Steps run
in parallel in worker pools, so a step reports both its ``busy`` time (sum of
its calls) and when it ended relative to the start of the round.
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from unittest.mock import patch

from benchmarks.jsontypes import JsonObject

_NS_PER_MS = 1_000_000


@dataclass(slots=True)
class StepStats:
    count: int = 0
    busy_ns: int = 0
    longest_ns: int = 0
    first_start_ns: int = 0
    last_end_ns: int = 0


class StepTimers:
    def __init__(self) -> None:
        self.origin_ns = time.perf_counter_ns()
        self.steps: dict[str, StepStats] = {}
        self._lock = threading.Lock()

    def record(self, step: str, start_ns: int, end_ns: int) -> None:
        with self._lock:
            stats = self.steps.setdefault(step, StepStats(first_start_ns=start_ns))
            stats.count += 1
            stats.busy_ns += end_ns - start_ns
            stats.longest_ns = max(stats.longest_ns, end_ns - start_ns)
            stats.first_start_ns = min(stats.first_start_ns, start_ns)
            stats.last_end_ns = max(stats.last_end_ns, end_ns)

    def wrap[**P, R](self, step: str, func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def timed(*args: P.args, **kwargs: P.kwargs) -> R:
            start = time.perf_counter_ns()
            try:
                return func(*args, **kwargs)
            finally:
                self.record(step, start, time.perf_counter_ns())

        return timed

    @contextmanager
    def patched(self, targets: list[tuple[object, str, str]]) -> Generator[None]:
        """Time each ``(target, attribute, step)``: ``target.attribute`` as ``step``."""
        with ExitStack() as stack:
            for target, attribute, step in targets:
                original = getattr(target, attribute)
                if not callable(original):
                    raise TypeError(f"{attribute} n’est pas appelable")
                stack.enter_context(
                    patch.object(target, attribute, self.wrap(step, original))
                )
            yield

    def restart(self) -> None:
        with self._lock:
            self.origin_ns = time.perf_counter_ns()
            self.steps.clear()

    def metrics(self) -> dict[str, float]:
        """``<step>.busy_ms``, ``<step>.end_ms`` and ``<step>.calls`` of each step."""
        values: dict[str, float] = {}
        with self._lock:
            for step, stats in sorted(self.steps.items()):
                values[f"{step}.busy_ms"] = stats.busy_ns / _NS_PER_MS
                values[f"{step}.end_ms"] = (
                    stats.last_end_ns - self.origin_ns
                ) / _NS_PER_MS
                values[f"{step}.longest_ms"] = stats.longest_ns / _NS_PER_MS
                values[f"{step}.calls"] = stats.count
        return values

    def as_json(self) -> JsonObject:
        return {name: round(value, 2) for name, value in self.metrics().items()}
