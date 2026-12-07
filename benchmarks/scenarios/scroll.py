"""Scenario 3: scrolling the preview, wheel step by wheel step.

For each deck size and each layout, one pass scrolls from the top to the
bottom with the real wheel handler (three notches per step). A step lasts
until the UI has settled: wheel coalescing, viewport sync and row fitting
done, no event pending. Thumbnails are loaded once before measuring, so
every pass sees the same state; the photo cache (96 images) still makes
the application rebuild Tk images while scrolling, as it does for users.
"""

from __future__ import annotations

import time

import gui
from benchmarks.app_driver import AppHandle, attr, running_app, view_bounds
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context
from benchmarks.tk_runtime import PERCEPTIBLE_MS

NOTCHES_PER_STEP = 3
_NS_PER_MS = 1_000_000

# (label, layout, columns, window size)
LAYOUTS: tuple[tuple[str, str, int | None, str], ...] = (
    *((f"grid{columns}", "grid", columns, "1600x900") for columns in range(3, 9)),
    ("list", "list", None, "1600x900"),
    ("list-compact", "list", None, "1100x800"),
)
SMOKE_LAYOUTS = (LAYOUTS[3], LAYOUTS[6])


def _at_bottom(handle: AppHandle) -> bool:
    return view_bounds(handle.app.preview_canvas)[1] >= 0.999


def _to_top(handle: AppHandle) -> None:
    handle.app.preview_canvas.yview_moveto(0)
    handle.settle("retour en haut")


def _prime_thumbnails(handle: AppHandle) -> None:
    """Show every card once so its thumbnail is in the model, then go back up."""
    canvas = handle.app.preview_canvas
    _to_top(handle)
    while True:
        handle.pump.run_until(
            handle.visible_painted, timeout_s=120, what="miniatures visibles"
        )
        if _at_bottom(handle):
            break
        first, last = view_bounds(canvas)
        canvas.yview_moveto(first + (last - first) * 0.9)
        handle.settle("page suivante")
    handle.background_idle("miniatures chargées")
    _to_top(handle)


def _pass(context: Context, handle: AppHandle, prefix: str, max_steps: int) -> None:
    _to_top(handle)
    steps = frames_over = 0
    highest_widgets = handle.widget_count()
    highest_tiles = len(handle.active_tiles())
    while steps < max_steps and not _at_bottom(handle):
        start = time.perf_counter_ns()
        sync_ms = handle.pump.timed_action(
            "molette", lambda: handle.wheel(-NOTCHES_PER_STEP)
        )
        activity = handle.settle("pas de défilement")
        steps += 1
        longest = max(sync_ms, activity.longest_ms)
        frames_over += longest > PERCEPTIBLE_MS
        context.add(f"{prefix}.step_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
        context.add(f"{prefix}.busy_ms", sync_ms + activity.busy_ms)
        context.add(f"{prefix}.longest_event_ms", longest)
        highest_tiles = max(highest_tiles, len(handle.active_tiles()))
        if steps % 10 == 0:
            highest_widgets = max(highest_widgets, handle.widget_count())
    highest_widgets = max(highest_widgets, handle.widget_count())
    context.add(f"{prefix}.steps", steps)
    context.add(f"{prefix}.frames_over_16ms", frames_over)
    context.add(f"{prefix}.tk_widgets", highest_widgets)
    context.add(f"{prefix}.active_tiles", highest_tiles)
    context.collect_blocks(handle.monitor)


class ScrollScenario:
    name = "scroll"
    title = "Défilement de l’aperçu (grille 3 à 8, liste, liste compacte ; 100 et 250)"

    def run(self, context: Context) -> None:
        sizes = (100, 250) if not context.options.smoke else (12,)
        layouts = SMOKE_LAYOUTS if context.options.smoke else LAYOUTS
        max_steps = context.size(200, 4)
        world = CardWorld()
        context.info["step"] = f"{NOTCHES_PER_STEP} crans de molette (180 px) par pas"
        context.info["layouts"] = [f"{label} {size}" for label, _, _, size in layouts]
        with offline(gui.generator, world, latency_ms=context.options.latency_ms):
            for count in sizes:
                context.isolation.reset()
                with running_app("1600x900") as handle:
                    handle.prepare(world.decklist(count))
                    _prime_thumbnails(handle)
                    handle.monitor.take()
                    for label, layout, columns, geometry in layouts:
                        handle.root.geometry(geometry)
                        handle.set_layout(layout, columns)
                        handle.background_idle(f"disposition {label}")
                        handle.monitor.take()
                        prefix = f"{count}.{label}"
                        for _ in context.rounds():
                            _pass(context, handle, prefix, max_steps)
                        context.info[f"{prefix}.content_px"] = int(
                            str(attr(handle.app, "preview_content_height"))
                        )
