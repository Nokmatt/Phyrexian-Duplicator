"""Scenario 8: memory after three successive preparations, then clearing.

The same 100-card deck is prepared three times in one window, then the
preview is cleared and « Supprimer le cache » runs. After each stage (and a
full collection) the scenario records the traced Python memory, the
process's resident memory, the number of Python objects and Tk widgets, and
the size of each in-memory cache: a cache that keeps growing from the
second to the third preparation is a leak or an unbounded cache.
"""

from __future__ import annotations

import gc
import threading
import tracemalloc
from collections.abc import Sized
from typing import cast

import gui
from benchmarks.app_driver import AppHandle, attr, call, running_app
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context
from benchmarks.jsontypes import JsonObject, JsonValue
from benchmarks.memory import process_memory

CACHES = (
    "photo_refs",
    "preview_photos",
    "gallery_thumbnails",
    "edition_hover_thumbnails",
    "mana_photos",
    "image_dpis",
    "preview_image_stamps",
    "preview_measured_dpis",
    "preview_item_indexes",
    "preview_tile_pool",
    "preview_active_tiles",
    "card_items",
)
_MB = 2**20
# Recorded as metrics; every value (caches included) goes to the stage table.
HEADLINE = ("traced_mb", "traced_peak_mb", "rss_mb", "python_objects", "tk_widgets")


def _measure(context: Context, handle: AppHandle, stage: str) -> JsonObject:
    handle.background_idle(stage)
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    memory = process_memory()
    values: dict[str, float] = {
        "traced_mb": current / _MB,
        "traced_peak_mb": peak / _MB,
        "rss_mb": memory.rss_mb if memory else 0.0,
        "python_objects": len(gc.get_objects()),
        "tk_widgets": handle.widget_count(),
        "threads": threading.active_count(),
    }
    for name in CACHES:
        values[f"cache.{name}"] = len(cast(Sized, attr(handle.app, name)))
    for key in HEADLINE:
        context.add(f"{stage}.{key}", values[key])
    tracemalloc.reset_peak()
    return {key: round(value, 2) for key, value in values.items()}


def _growth(
    before: tracemalloc.Snapshot, after: tracemalloc.Snapshot
) -> list[JsonValue]:
    ignored = [tracemalloc.Filter(False, tracemalloc.__file__)]
    differences = after.filter_traces(ignored).compare_to(
        before.filter_traces(ignored), "lineno"
    )
    return [
        {"where": str(stat.traceback), "growth_kb": round(stat.size_diff / 1024, 1)}
        for stat in differences[:10]
    ]


class MemoryScenario:
    name = "memory"
    title = "Mémoire après trois préparations successives puis vidage"

    def run(self, context: Context) -> None:
        count = context.size(100, 12)
        world = CardWorld()
        deck = world.decklist(count)
        stages: JsonObject = {}
        with offline(gui.generator, world, latency_ms=context.options.latency_ms):
            with running_app() as handle:
                tracemalloc.start()
                try:
                    for _ in context.rounds(repeat=1, warmup=0):
                        stages["baseline"] = _measure(context, handle, "baseline")
                        # On disk: snapshots kept in memory would count as growth.
                        dumps = context.isolation.root / "snapshots"
                        dumps.mkdir(exist_ok=True)
                        for number in (1, 2, 3):
                            handle.prepare(deck)
                            stages[f"prep{number}"] = _measure(
                                context, handle, f"prep{number}"
                            )
                            tracemalloc.take_snapshot().dump(str(dumps / f"{number}"))
                        call(handle.app, "_clear_preview")
                        stages["cleared"] = _measure(context, handle, "cleared")
                        call(handle.app, "_clear_cache")
                        handle.pump.run_until(
                            lambda: not handle.flag("clearing_cache"),
                            timeout_s=120,
                            what="suppression du cache",
                        )
                        stages["cache_deleted"] = _measure(
                            context, handle, "cache_deleted"
                        )
                        context.info["growth_prep2_to_prep3"] = _growth(
                            tracemalloc.Snapshot.load(str(dumps / "2")),
                            tracemalloc.Snapshot.load(str(dumps / "3")),
                        )
                        context.collect_blocks(handle.monitor)
                finally:
                    tracemalloc.stop()
        context.info["stages"] = stages
        prep2 = stages["prep2"]
        prep3 = stages["prep3"]
        if isinstance(prep2, dict) and isinstance(prep3, dict):
            context.info["leak_check_prep2_to_prep3"] = {
                key: round(float(str(prep3[key])) - float(str(prep2[key])), 2)
                for key in ("traced_mb", "rss_mb", "python_objects", "tk_widgets")
            }
