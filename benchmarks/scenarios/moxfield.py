"""Real deck, real network: import by URL, preparation, scrolling, editions, PDF.

Run only on demand (``python -m benchmarks moxfield <url>``), never by
``all`` nor by the tests. Nothing is simulated: the application requests
Moxfield once (the import), then Gatherer, Scryfall and the image hosts
with its own pacing (Scryfall: one request every 0.5 s at most). One round
only, whatever ``--repeat`` says, so that the deck is requested once.
"""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from typing import cast

import gatherer
import gui
from benchmarks.app_driver import (
    AppHandle,
    Item,
    attr,
    call,
    running_app,
    view_bounds,
)
from benchmarks.harness import Context
from benchmarks.jsontypes import JsonObject, JsonValue
from benchmarks.scenarios.common import add_activity, add_steps, preparation_targets
from benchmarks.scenarios.edition import (
    close_window,
    gallery_of,
    gallery_quiet,
    open_state,
    thumbnails_ready,
)
from benchmarks.scenarios.pdf import one_export
from benchmarks.scenarios.scroll import NOTCHES_PER_STEP
from benchmarks.steps import StepTimers

_NS_PER_MS = 1_000_000
SCROLL_STEPS = 60


def network_targets() -> list[tuple[object, str, str]]:
    """Network calls of the preparation, timed by provider."""
    return [
        (gui.generator, "parse_deck_url", "net.moxfield"),
        (gatherer.GathererCatalog, "_get", "net.gatherer"),
        (gatherer, "_scryfall_api_get", "net.scryfall"),
        (gui.generator, "download_image", "net.images"),
    ]


def _api_requests(log: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not log.is_file():
        return counts
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if "[API]" in line and " GET " in line:
            provider = line.split("[API]", 1)[1].split(" GET ", 1)[0].strip()
            counts[provider] = counts.get(provider, 0) + 1
    return counts


def _scroll(context: Context, handle: AppHandle) -> None:
    handle.set_layout("grid", 6)
    handle.app.preview_canvas.yview_moveto(0)
    handle.settle("haut de l’aperçu")
    for _ in range(SCROLL_STEPS):
        if view_bounds(handle.app.preview_canvas)[1] >= 0.999:
            break
        start = time.perf_counter_ns()
        sync = handle.pump.timed_action(
            "molette", lambda: handle.wheel(-NOTCHES_PER_STEP)
        )
        activity = handle.settle("pas")
        context.add("scroll.step_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
        context.add("scroll.busy_ms", sync + activity.busy_ms)


def _edition(context: Context, handle: AppHandle) -> None:
    items = [item for item in handle.items() if item.get("selected")]
    if not items:
        return
    item: Item = max(
        items, key=lambda entry: len(cast(list[object], entry.get("candidates") or []))
    )
    context.info["edition_card"] = str(item.get("name"))
    context.info["edition_printings"] = len(
        cast(list[object], item.get("candidates") or [])
    )
    start = time.perf_counter_ns()
    handle.pump.timed_action(
        "ouvrir l’édition",
        lambda: call(
            handle.app, "_open_copy_editions", item["kind"], item["grid_index"]
        ),
    )
    state = open_state(handle)
    window = cast(tk.Toplevel, state["window"])
    handle.pump.run_until(
        lambda: bool(window.winfo_viewable()) and gallery_quiet(state),
        timeout_s=60,
        what="ouverture",
    )
    context.add("edition.open_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
    handle.pump.run_until(
        lambda: thumbnails_ready(state), timeout_s=300, what="miniatures"
    )
    context.add("edition.thumbnails_ms", (time.perf_counter_ns() - start) / _NS_PER_MS)
    context.add("edition.drawn_cells", len(gallery_of(state).drawn))
    handle.pump.timed_action("fermer", lambda: close_window(state))
    handle.background_idle("après l’édition", timeout_s=600)


class MoxfieldScenario:
    name = "moxfield"
    title = "Deck Moxfield réel : import, préparation, défilement, éditions, PDF"

    def __init__(self, url: str) -> None:
        self.url = url

    def run(self, context: Context) -> None:
        context.info["url"] = self.url
        with running_app() as handle:
            app = handle.app
            timers = StepTimers()
            with timers.patched([*preparation_targets(app), *network_targets()]):
                cast(tk.StringVar, attr(app, "mode")).set("moxfield")
                call(app, "_switch_source")
                cast(tk.StringVar, attr(app, "moxfield_url")).set(self.url)
                handle.monitor.take()
                start = time.perf_counter_ns()
                marks: dict[str, float] = {}

                def track() -> bool:
                    elapsed = (time.perf_counter_ns() - start) / _NS_PER_MS
                    if "first_tile_ms" not in marks and handle.visible_items():
                        marks["first_tile_ms"] = elapsed
                    if "first_image_ms" not in marks and handle.any_painted():
                        marks["first_image_ms"] = elapsed
                    return handle.preparation_done()

                timers.restart()
                handle.pump.timed_action("préparer", app.prepare)
                prepared = handle.pump.run_until(
                    track, timeout_s=3600, what="préparation"
                )
                marks["prepared_ms"] = (time.perf_counter_ns() - start) / _NS_PER_MS
                handle.background_idle("vérifications", timeout_s=1800)
                marks["background_idle_ms"] = (
                    time.perf_counter_ns() - start
                ) / _NS_PER_MS
            for key, value in marks.items():
                context.add(key, value)
            add_activity(context, "preparation", prepared)
            add_steps(context, timers)
            context.info["cards"] = len(handle.items())
            context.collect_blocks(handle.monitor)

            _scroll(context, handle)
            context.collect_blocks(handle.monitor)
            _edition(context, handle)
            context.collect_blocks(handle.monitor)
            downloads = context.isolation.downloads
            app.output_dir.set(str(downloads))
            one_export(context, handle, downloads)
            requests_by_provider: JsonObject = dict(
                _api_requests(gui.CACHE_DIR / "api.log").items()
            )
            context.info["api_requests"] = requests_by_provider
            errors = handle.dialogs.errors()
            if errors:
                context.info["dialogs"] = list[JsonValue](errors[:5])
