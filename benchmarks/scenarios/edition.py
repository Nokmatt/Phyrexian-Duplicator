"""Scenario 5: the two-pane « Choisir l’édition » window, 300 printings.

Per round: open the window from the card's tile, wait for the large image
and the visible thumbnails, scroll the list step by step (wheel), switch the
edition a few times, then cancel. The in-memory thumbnail cache is emptied
before each round; the images stay on disk after the first round.
"""

from __future__ import annotations

import time
import tkinter as tk
from collections import OrderedDict
from collections.abc import Callable
from tkinter import ttk
from typing import cast

import gui
from benchmarks.app_driver import AppHandle, Item, WheelEvent, attr, call, running_app
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context
from edition_gallery import EditionGallery

PRINTINGS = 300
SWITCH_TO = (150, 299, 1, 75, 0)
_NS_PER_MS = 1_000_000

State = dict[str, object]


def _state(handle: AppHandle) -> State | None:
    return cast(State | None, attr(handle.app, "copy_popup_state"))


def open_state(handle: AppHandle) -> State:
    state = _state(handle)
    if state is None:
        raise RuntimeError("la fenêtre d’édition ne s’est pas ouverte")
    return state


def gallery_of(state: State) -> EditionGallery:
    return cast(EditionGallery, state["gallery"])


def _row(state: State) -> dict[str, object]:
    rows = cast(list[dict[str, object]], state["rows"])
    return rows[cast(int, state["active_copy"])]


def thumbnails_ready(state: State) -> bool:
    gallery = gallery_of(state)
    return all(
        gallery.entries[position].candidate in gallery.photos
        for position in gallery.drawn
    )


def gallery_quiet(state: State) -> bool:
    return getattr(gallery_of(state), "_paint_job", None) is None


def press(state: State, label: str) -> None:
    pending: list[tk.Misc] = [cast(tk.Toplevel, state["window"])]
    while pending:
        widget = pending.pop()
        if isinstance(widget, ttk.Button) and widget.cget("text") == label:
            widget.invoke()
            return
        pending.extend(widget.winfo_children())
    raise LookupError(f"Bouton absent : {label}")


def _timed_wait(
    handle: AppHandle, condition: Callable[[], bool], what: str
) -> tuple[float, float]:
    start = time.perf_counter_ns()
    activity = handle.pump.run_until(condition, timeout_s=60, what=what)
    return (time.perf_counter_ns() - start) / _NS_PER_MS, activity.busy_ms


def _one_round(context: Context, handle: AppHandle, item: Item, steps: int) -> None:
    cast("OrderedDict[object, object]", attr(handle.app, "gallery_thumbnails")).clear()
    image = cast(list[ttk.Label], item["image_widgets"])[0]
    start = time.perf_counter_ns()
    sync_ms = handle.pump.timed_action(
        "ouvrir l’édition", lambda: image.event_generate("<Button-1>")
    )
    state = open_state(handle)
    window = cast(tk.Toplevel, state["window"])
    opened, busy = _timed_wait(
        handle,
        lambda: (
            bool(window.winfo_viewable()) and handle.ui_quiet() and gallery_quiet(state)
        ),
        "ouverture",
    )
    context.add("open_ms", sync_ms + opened)
    context.add("open.ui_ms", sync_ms + busy)
    _timed_wait(handle, lambda: _row(state).get("photo") is not None, "grande image")
    context.add("large_image_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
    _timed_wait(handle, lambda: thumbnails_ready(state), "miniatures")
    context.add("first_thumbnails_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
    context.add("drawn_cells", len(gallery_of(state).drawn))
    context.add("window_widgets", _count(window))

    gallery = gallery_of(state)
    for _ in range(steps):
        step_start = time.perf_counter_ns()
        event = WheelEvent(gallery.canvas, delta=-120, x_root=0, y_root=0)
        sync = handle.pump.timed_action(
            "molette liste",
            lambda event=event: gallery.scroll(cast("tk.Event[tk.Misc]", event)),
        )
        _drawn, busy = _timed_wait(handle, lambda: gallery_quiet(state), "défilement")
        context.add(
            "scroll.step_ms", (time.perf_counter_ns() - step_start) / _NS_PER_MS
        )
        context.add("scroll.busy_ms", sync + busy)
        _timed_wait(handle, lambda: thumbnails_ready(state), "miniatures du pas")
        context.add(
            "scroll.thumbnails_ms", (time.perf_counter_ns() - step_start) / _NS_PER_MS
        )

    candidates = cast(list[dict[str, object]], item.get("candidates") or [])
    for wanted in SWITCH_TO:
        index = min(wanted, len(candidates) - 1)
        if cast(gui.CopyChoice, _row(state)["choice"]).current() == index:
            continue
        previous = _row(state).get("photo")
        switch_start = time.perf_counter_ns()
        sync = handle.pump.timed_action(
            "changer d’édition",
            lambda index=index: call(handle.app, "_select_copy_edition", 0, index),
        )
        _done, busy = _timed_wait(
            handle,
            lambda previous=previous: (
                _row(state).get("photo") not in (None, previous) and handle.ui_quiet()
            ),
            "changement d’édition",
        )
        context.add(
            "switch.image_ms", (time.perf_counter_ns() - switch_start) / _NS_PER_MS
        )
        context.add("switch.ui_ms", sync + busy)

    close_ms = handle.pump.timed_action("annuler", lambda: press(state, "Annuler"))
    _closed, busy = _timed_wait(handle, lambda: _state(handle) is None, "fermeture")
    context.add("close.ui_ms", close_ms + busy)
    handle.background_idle("après fermeture")
    context.collect_blocks(handle.monitor)


def _count(root: tk.Misc) -> int:
    pending: list[tk.Misc] = [root]
    count = 0
    while pending:
        widget = pending.pop()
        count += 1
        pending.extend(widget.winfo_children())
    return count


class EditionScenario:
    name = "edition"
    title = "Fenêtre « Choisir l’édition » : 300 impressions"

    def run(self, context: Context) -> None:
        printings = context.size(PRINTINGS, 40)
        world = CardWorld(printings_override={0: printings})
        with offline(gui.generator, world, latency_ms=context.options.latency_ms):
            with running_app() as handle:
                handle.prepare(world.decklist(context.size(6, 3)))
                item = next(
                    entry
                    for entry in handle.items()
                    if cast(str, entry.get("name")) == CardWorld.name(0)
                )
                candidates = cast(list[object], item.get("candidates") or [])
                context.info["printings"] = len(candidates)
                handle.monitor.take()
                for _ in context.rounds():
                    _one_round(context, handle, item, context.size(25, 3))
