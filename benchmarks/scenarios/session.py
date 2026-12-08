"""Scenario 7: saving a prepared deck to JSON and opening it again."""

from __future__ import annotations

import time

import gui
from benchmarks.app_driver import call, data_dir, running_app
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context

_NS_PER_MS = 1_000_000


class SessionScenario:
    name = "session"
    title = "Enregistrer et ouvrir un deck de 100 cartes"

    def run(self, context: Context) -> None:
        count = context.size(100, 12)
        world = CardWorld()
        path = data_dir() / "decks" / "bench-deck.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with offline(gui.generator, world, latency_ms=context.options.latency_ms):
            with running_app() as handle:
                handle.prepare(world.decklist(count))
                handle.monitor.take()
                for _ in context.rounds():
                    save_ms = handle.pump.timed_action(
                        "enregistrer",
                        lambda: call(handle.app, "_save_session_file", path),
                    )
                    context.add("save_ms", save_ms)
                    context.add("file_kb", path.stat().st_size / 1024)
                    handle.settle("après enregistrement")

                    start = time.perf_counter_ns()
                    open_ms = handle.pump.timed_action(
                        "ouvrir",
                        lambda: call(handle.app, "_restore_session_file", path),
                    )
                    context.add("open.sync_ms", open_ms)
                    visible = handle.pump.run_until(
                        lambda: handle.ui_quiet() and handle.visible_painted(),
                        timeout_s=120,
                        what="deck ouvert",
                    )
                    context.add(
                        "open.visible_ms", (time.perf_counter_ns() - start) / _NS_PER_MS
                    )
                    context.add("open.ui_busy_ms", open_ms + visible.busy_ms)
                    handle.pump.run_until(
                        handle.preparation_done, timeout_s=300, what="vérifications"
                    )
                    context.add(
                        "open.checked_ms", (time.perf_counter_ns() - start) / _NS_PER_MS
                    )
                    handle.background_idle("après ouverture")
                    context.collect_blocks(handle.monitor)
                errors = handle.dialogs.errors()
                if errors:
                    raise RuntimeError(f"Erreur affichée : {errors[0]}")
