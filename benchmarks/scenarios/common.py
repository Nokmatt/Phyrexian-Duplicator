"""Helpers shared by the scenarios that drive the application."""

from __future__ import annotations

import time
from collections.abc import Callable

import gui
from benchmarks.app_driver import AppHandle
from benchmarks.harness import Context
from benchmarks.steps import StepTimers
from benchmarks.tk_runtime import Activity

_NS_PER_MS = 1_000_000


def preparation_targets(app: gui.DeckPrintApp) -> list[tuple[object, str, str]]:
    """Functions timed during a preparation, by step name."""
    generator = gui.generator
    return [
        (generator, "parse_list_text", "parse"),
        (app, "_prepare_worker", "worker"),
        (app, "_prepare_card", "resolve"),
        (app, "_download_preview_file", "download"),
        (gui, "render_preview_thumbnails", "thumbnails"),
        (gui, "compact_preview_thumbnail", "thumbnails_list"),
        (app, "_measure_preview_image", "dpi"),
        (app, "_install_preparation", "ui.install"),
        (app, "_refresh_prepared_sections", "ui.sections"),
        (app, "_show_preview", "ui.show_preview"),
        (app, "_sync_virtual_tiles", "ui.tile_sync"),
        (app, "_refresh_print_quality", "ui.quality"),
    ]


def add_activity(context: Context, prefix: str, activity: Activity) -> None:
    context.add(f"{prefix}.ui_busy_ms", activity.busy_ms)
    context.add(f"{prefix}.ui_longest_event_ms", activity.longest_ms)


def add_steps(context: Context, timers: StepTimers, prefix: str = "step") -> None:
    for name, value in timers.metrics().items():
        context.add(f"{prefix}.{name}", value)


def measure_action(
    context: Context,
    handle: AppHandle,
    name: str,
    action: Callable[[], object],
    done: Callable[[], bool] | None = None,
    timeout_s: float = 60.0,
) -> None:
    """Run ``action`` on the Tk thread, then pump until the UI has settled.

    Records ``<name>.ui_ms`` (the action plus the events it caused: Tk
    thread time), ``<name>.settle_ms`` (wall time until settled, debounce
    timers included) and ``<name>.longest_ms`` (longest single event).
    """
    start = time.perf_counter_ns()
    sync_ms = handle.pump.timed_action(name, action)
    condition = done or handle.ui_quiet
    activity = handle.pump.run_until(
        lambda: handle.ui_quiet() and condition(), timeout_s=timeout_s, what=name
    )
    context.add(f"{name}.ui_ms", sync_ms + activity.busy_ms)
    context.add(f"{name}.settle_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
    context.add(f"{name}.longest_ms", max(sync_ms, activity.longest_ms))
