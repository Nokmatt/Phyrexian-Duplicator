"""Drive the Tk event loop step by step and watch it for blocks.

The benchmark never calls ``mainloop``: :class:`Pump` processes one Tk event
at a time, timing each one, so an action's cost on the UI thread is the sum
of the events it caused. :class:`UiBlockMonitor` is a short ``after`` loop
that measures its own lateness: a late tick means something held the Tk
thread. With ``PHYREXIAN_PERF=1`` the late tick is attributed to the Tk
callback that ran meanwhile (see ``src/app/infra/perf_trace.py``).
"""

from __future__ import annotations

import _tkinter
import ctypes
import sys
import time
import tkinter as tk
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field

from benchmarks.jsontypes import JsonObject, JsonValue
from src.app.infra.perf_trace import Recorder

PERCEPTIBLE_MS = 16.7
ANNOYING_MS = 50.0
MONITOR_INTERVAL_MS = 4
MONITOR_TICK = "after:_bench_monitor_tick"
_NS_PER_MS = 1_000_000


class Timeout(RuntimeError):
    """A condition was not met within its time budget."""


@contextmanager
def fine_timer_resolution() -> Generator[None]:
    """Ask Windows for 1 ms timers, so short waits are not 15.6 ms long."""
    if sys.platform != "win32":
        yield
        return
    winmm = ctypes.WinDLL("winmm")
    winmm.timeBeginPeriod(1)
    try:
        yield
    finally:
        winmm.timeEndPeriod(1)


@dataclass(slots=True)
class Activity:
    """What the Tk thread did during one :meth:`Pump.run_until`."""

    elapsed_ms: float = 0.0
    busy_ms: float = 0.0
    longest_ms: float = 0.0
    events: int = 0
    slow_events: int = 0

    def add_event(self, duration_ms: float) -> None:
        self.busy_ms += duration_ms
        self.events += 1
        self.longest_ms = max(self.longest_ms, duration_ms)
        if duration_ms > PERCEPTIBLE_MS:
            self.slow_events += 1


@dataclass(frozen=True, slots=True)
class Action:
    label: str
    start_ns: int
    end_ns: int


class Pump:
    """Process Tk events from the benchmark thread, which is Tk's thread."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.actions: list[Action] = []
        self._current: Activity | None = None

    def step(self) -> bool:
        """Process at most one pending event; return whether one was."""
        start = time.perf_counter_ns()
        did = self.root.tk.dooneevent(_tkinter.ALL_EVENTS | _tkinter.DONT_WAIT)
        if did and self._current is not None:
            self._current.add_event((time.perf_counter_ns() - start) / _NS_PER_MS)
        return bool(did)

    def drain(self) -> None:
        """Process everything pending now, idle callbacks included."""
        while self.step():
            pass

    def run_until(
        self,
        condition: Callable[[], bool],
        *,
        timeout_s: float,
        what: str,
        settle: bool = True,
    ) -> Activity:
        """Pump until ``condition`` holds (and, with ``settle``, nothing is due)."""
        activity = Activity()
        previous, self._current = self._current, activity
        start = time.perf_counter_ns()
        deadline = start + int(timeout_s * 1e9)
        try:
            while True:
                did = self.step()
                if not did and condition() and (not settle or not self.step()):
                    break
                if time.perf_counter_ns() > deadline:
                    raise Timeout(f"{what} : délai de {timeout_s:g} s dépassé")
                if not did:
                    time.sleep(0.0005)
        finally:
            self._current = previous
            if previous is not None:
                previous.busy_ms += activity.busy_ms
                previous.events += activity.events
                previous.slow_events += activity.slow_events
                previous.longest_ms = max(previous.longest_ms, activity.longest_ms)
        activity.elapsed_ms = (time.perf_counter_ns() - start) / _NS_PER_MS
        return activity

    def wait(self, seconds: float) -> Activity:
        """Keep the UI running for a while, as an idle user would."""
        end = time.perf_counter() + seconds
        return self.run_until(
            lambda: time.perf_counter() >= end,
            timeout_s=seconds + 5,
            what="attente",
            settle=False,
        )

    @contextmanager
    def action(self, label: str) -> Generator[None]:
        """Label work the benchmark itself runs on the Tk thread."""
        start = time.perf_counter_ns()
        try:
            yield
        finally:
            self.actions.append(Action(label, start, time.perf_counter_ns()))
            del self.actions[:-2000]

    def timed_action(self, label: str, run: Callable[[], object]) -> float:
        """Run ``run`` as a labelled action; return its duration in ms."""
        start = time.perf_counter_ns()
        with self.action(label):
            run()
        return (time.perf_counter_ns() - start) / _NS_PER_MS


@dataclass(frozen=True, slots=True)
class Block:
    """A monitor tick that came more than 16.7 ms late."""

    at_ms: float
    late_ms: float
    callback: str
    inner: str | None

    def as_json(self) -> JsonObject:
        return {
            "at_ms": round(self.at_ms, 1),
            "late_ms": round(self.late_ms, 2),
            "callback": self.callback,
            "inner": self.inner,
        }


class UiBlockMonitor:
    """A 4 ms ``after`` loop that records how late each of its ticks runs."""

    def __init__(
        self,
        root: tk.Misc,
        pump: Pump,
        recorder: Recorder | None,
        interval_ms: int = MONITOR_INTERVAL_MS,
    ) -> None:
        self.root = root
        self.pump = pump
        self.recorder = recorder
        self.interval_ms = interval_ms
        self.blocks: list[Block] = []
        self.ticks = 0
        self._origin = time.perf_counter_ns()
        self._expected = 0
        self._job: str | None = None

    def start(self) -> None:
        self._expected = time.perf_counter_ns() + self.interval_ms * _NS_PER_MS
        self._job = self.root.after(self.interval_ms, self._bench_monitor_tick)

    def stop(self) -> None:
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def take(self) -> tuple[list[Block], int]:
        """Blocks and tick count since the previous call."""
        blocks, ticks = self.blocks, self.ticks
        self.blocks, self.ticks = [], 0
        return blocks, ticks

    def _bench_monitor_tick(self) -> None:
        now = time.perf_counter_ns()
        self.ticks += 1
        late = (now - self._expected) / _NS_PER_MS
        if late > PERCEPTIBLE_MS:
            self.blocks.append(self._attribute(self._expected, now, late))
        self._expected = time.perf_counter_ns() + self.interval_ms * _NS_PER_MS
        self._job = self.root.after(self.interval_ms, self._bench_monitor_tick)

    def _attribute(self, start: int, end: int, late: float) -> Block:
        """Name what held the Tk thread between ``start`` and ``end``.

        The candidate covering most of the window wins: a Tk callback (with
        PHYREXIAN_PERF=1) or an action of the benchmark. One covering less
        than a quarter of the window did not cause the block (Tk's own
        redraw or geometry work, between callbacks, did).
        """
        at = (start - self._origin) / _NS_PER_MS
        minimum = max(2 * _NS_PER_MS, (end - start) // 4)

        def overlap(first: int, last: int) -> int:
            return min(last, end) - max(first, start)

        spans = [
            span
            for span in (self.recorder.between(start, end) if self.recorder else [])
            if span.depth == 0 and span.name != MONITOR_TICK
        ]
        worst = max(spans, key=lambda s: overlap(s.start_ns, s.end_ns), default=None)
        actions = [
            a for a in self.pump.actions if a.end_ns >= start and a.start_ns <= end
        ]
        action = max(actions, key=lambda a: overlap(a.start_ns, a.end_ns), default=None)
        span_share = overlap(worst.start_ns, worst.end_ns) if worst else 0
        action_share = overlap(action.start_ns, action.end_ns) if action else 0
        if worst is not None and span_share >= max(minimum, action_share):
            assert self.recorder is not None
            inner = [
                span
                for span in self.recorder.between(worst.start_ns, worst.end_ns)
                if span.depth == 1
            ]
            slowest = max(inner, key=lambda span: span.duration_ns, default=None)
            return Block(
                at,
                late,
                f"{worst.name} ({worst.duration_ns / _NS_PER_MS:.1f} ms)",
                None
                if slowest is None
                else f"{slowest.name} ({slowest.duration_ns / _NS_PER_MS:.1f} ms)",
            )
        if action is not None and action_share >= minimum:
            return Block(at, late, f"benchmark: {action.label}", None)
        if self.recorder is None:
            return Block(at, late, "unknown (set PHYREXIAN_PERF=1)", None)
        return Block(
            at, late, "unattributed (Tk redraw/geometry between callbacks)", None
        )


@dataclass(slots=True)
class BlockReport:
    """Blocks gathered during the measured rounds of one scenario."""

    blocks: list[Block] = field(default_factory=lambda: list[Block]())
    ticks: int = 0

    def add(self, blocks: list[Block], ticks: int) -> None:
        self.blocks.extend(blocks)
        self.ticks += ticks

    def as_json(self) -> JsonObject:
        over_50 = [block for block in self.blocks if block.late_ms > ANNOYING_MS]
        worst = max(self.blocks, key=lambda block: block.late_ms, default=None)
        totals: dict[str, float] = {}
        counts: Counter[str] = Counter()
        worst_by: dict[str, float] = {}
        for block in self.blocks:
            key = block.callback.split(" (", 1)[0]
            totals[key] = totals.get(key, 0.0) + block.late_ms
            counts[key] += 1
            worst_by[key] = max(worst_by.get(key, 0.0), block.late_ms)
        culprits: list[JsonValue] = [
            {
                "callback": key,
                "count": counts[key],
                "total_late_ms": round(total, 1),
                "worst_ms": round(worst_by[key], 1),
            }
            for key, total in sorted(totals.items(), key=lambda pair: -pair[1])[:8]
        ]
        return {
            "monitor_ticks": self.ticks,
            "over_16ms": len(self.blocks),
            "over_50ms": len(over_50),
            "worst_ms": round(worst.late_ms, 1) if worst else 0.0,
            "worst": worst.as_json() if worst else None,
            "top_callbacks": culprits,
            "worst_blocks": [
                block.as_json()
                for block in sorted(self.blocks, key=lambda block: -block.late_ms)[:10]
            ],
        }
