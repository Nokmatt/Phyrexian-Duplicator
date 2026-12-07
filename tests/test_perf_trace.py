"""PHYREXIAN_PERF=1 times Tk callbacks by name; unset, nothing is wrapped."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from unittest import SkipTest

import pytest

from src.app.infra import perf_trace


@pytest.fixture(autouse=True)
def restore_tkinter() -> Iterator[None]:
    original = tk.CallWrapper
    yield
    perf_trace.uninstall()
    assert tk.CallWrapper is original


def _root() -> tk.Tk:
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise SkipTest(f"Tk indisponible : {error}") from error
    root.withdraw()
    return root


class Target:
    def work(self, value: int) -> int:
        return value * 2


def test_unset_variable_wraps_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(perf_trace.ENV_VAR, raising=False)
    original = tk.CallWrapper
    target = Target()
    assert perf_trace.install() is None
    perf_trace.instrument_methods(target, ["work"])
    assert tk.CallWrapper is original
    assert "work" not in vars(target)
    assert perf_trace.recorder() is None


def test_enabled_records_callbacks_and_methods_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(perf_trace.ENV_VAR, "1")
    recorder = perf_trace.install()
    assert recorder is not None
    target = Target()
    perf_trace.instrument_methods(target, ["work"])
    root = _root()
    try:
        done: list[int] = []

        def tick() -> None:
            done.append(target.work(21))

        root.after(1, tick)
        while not done:
            root.update()
    finally:
        root.destroy()
    names = {(span.name, span.depth) for span in recorder.spans}
    assert ("after:tick", 0) in names
    assert ("Target.work", 1) in names
    assert done == [42]
    assert all(span.duration_ns >= 0 for span in recorder.spans)
