"""Opt-in timing of the Tk thread, for the benchmark harness.

Nothing here runs unless ``PHYREXIAN_PERF=1`` is set before the application
starts. Then :func:`install` times every Python callback Tk calls (``after``
callbacks, event bindings, button commands, variable traces) by name, and
:func:`instrument_methods` times chosen methods of an object, such as the
handlers ``_poll_events`` dispatches the worker events to. Without the
variable, :func:`install` returns ``None`` and wraps nothing, so the
application runs exactly as before.
"""

from __future__ import annotations

import functools
import os
import threading
import time
import tkinter
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import cast

ENV_VAR = "PHYREXIAN_PERF"
DEFAULT_CAPACITY = 200_000


@dataclass(frozen=True, slots=True)
class Span:
    """One timed call on the Tk thread; ``depth`` 0 is a callback from Tk."""

    name: str
    start_ns: int
    end_ns: int
    depth: int

    @property
    def duration_ns(self) -> int:
        return self.end_ns - self.start_ns


class Recorder:
    """Keep the most recent spans of the thread that created it."""

    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        self.spans: deque[Span] = deque(maxlen=capacity)
        self.thread_id = threading.get_ident()
        self._depth = 0

    def call[**P, R](
        self, name: str, func: Callable[P, R], *args: P.args, **kwargs: P.kwargs
    ) -> R:
        if threading.get_ident() != self.thread_id:
            return func(*args, **kwargs)
        depth = self._depth
        self._depth = depth + 1
        start = time.perf_counter_ns()
        try:
            return func(*args, **kwargs)
        finally:
            self.spans.append(Span(name, start, time.perf_counter_ns(), depth))
            self._depth = depth

    def wrap[**P, R](self, name: str, func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def timed(*args: P.args, **kwargs: P.kwargs) -> R:
            return self.call(name, func, *args, **kwargs)

        return timed

    def between(self, start_ns: int, end_ns: int) -> list[Span]:
        """Spans that overlap ``[start_ns, end_ns]``, oldest first."""
        return [
            span
            for span in tuple(self.spans)
            if span.end_ns >= start_ns and span.start_ns <= end_ns
        ]

    def clear(self) -> None:
        self.spans.clear()


_recorder: Recorder | None = None
_original_call_wrapper: type[tkinter.CallWrapper] | None = None


def enabled() -> bool:
    return os.environ.get(ENV_VAR) == "1"


def recorder() -> Recorder | None:
    """The active recorder, or ``None`` when timing is off."""
    return _recorder


def callback_name(func: object) -> str:
    """Readable name of a Tk callback: ``after:`` marks a timer callback."""
    if isinstance(func, functools.partial):
        inner: object = getattr(cast(object, func), "func", None)
        return "partial:" + callback_name(inner)
    qualname = str(getattr(func, "__qualname__", "") or type(func).__qualname__)
    if qualname.endswith("after.<locals>.callit"):
        return "after:" + str(getattr(func, "__name__", "?"))
    if qualname.endswith("<lambda>"):
        code = getattr(func, "__code__", None)
        line = getattr(code, "co_firstlineno", None)
        return f"{qualname}:{line}" if line is not None else qualname
    return qualname


class _TimedCallWrapper(tkinter.CallWrapper):
    def __call__(self, *args: object) -> object:
        active = _recorder
        # typeshed leaves CallWrapper.__call__ unannotated: it returns the result.
        call = cast(
            Callable[..., object],
            super().__call__,  # pyright: ignore[reportUnknownMemberType]
        )
        if active is None:
            return call(*args)
        return active.call(callback_name(self.func), call, *args)


def install(capacity: int = DEFAULT_CAPACITY) -> Recorder | None:
    """Time every Tk callback registered from now on, only when enabled."""
    global _recorder, _original_call_wrapper
    if not enabled():
        return None
    if _recorder is None:
        _recorder = Recorder(capacity)
        _original_call_wrapper = tkinter.CallWrapper
        # tkinter's Misc._register looks this class up at each registration.
        tkinter.CallWrapper = _TimedCallWrapper
    return _recorder


def uninstall() -> None:
    """Restore tkinter; callbacks already registered stop recording."""
    global _recorder, _original_call_wrapper
    if _original_call_wrapper is not None:
        tkinter.CallWrapper = _original_call_wrapper
    _recorder = None
    _original_call_wrapper = None


def instrument_methods(target: object, names: Iterable[str]) -> None:
    """Replace each named method of ``target`` by a timed one, when enabled."""
    active = _recorder
    if active is None:
        return
    owner = type(target).__name__
    for name in names:
        method = getattr(target, name, None)
        if callable(method):
            setattr(target, name, active.wrap(f"{owner}.{name}", method))
