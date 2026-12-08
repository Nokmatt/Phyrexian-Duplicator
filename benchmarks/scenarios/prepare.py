"""Scenario 2: preparing a 100-card deck, cold caches, offline."""

from __future__ import annotations

import time

import gui
from benchmarks.app_driver import AppHandle, running_app
from benchmarks.fakes import CardWorld, Offline, offline
from benchmarks.harness import Context
from benchmarks.jsontypes import JsonValue
from benchmarks.scenarios.common import add_activity, add_steps, preparation_targets
from benchmarks.steps import StepTimers

_NS_PER_MS = 1_000_000


def _one_preparation(
    context: Context, handle: AppHandle, deck: str, state: Offline
) -> None:
    timers = StepTimers()
    state.network.reset()
    marks: dict[str, float] = {}
    with timers.patched(preparation_targets(handle.app)):
        handle.monitor.take()
        start = time.perf_counter_ns()

        def since() -> float:
            return (time.perf_counter_ns() - start) / _NS_PER_MS

        def track() -> bool:
            if "first_tile_ms" not in marks and handle.visible_items():
                marks["first_tile_ms"] = since()
            if "first_image_ms" not in marks and handle.any_painted():
                marks["first_image_ms"] = since()
            return handle.preparation_done()

        timers.restart()
        sync_ms = handle.pump.timed_action(
            "préparer", lambda: handle.start_preparation(deck)
        )
        prepared = handle.pump.run_until(track, timeout_s=600, what="préparation")
        marks["prepared_ms"] = since()
        visible = handle.pump.run_until(
            lambda: track() and handle.visible_painted(), timeout_s=120, what="aperçus"
        )
        marks["visible_images_ms"] = since()
        background = handle.background_idle("vérifications")
        marks["background_idle_ms"] = since() - 250  # minus the stability window
    for key, value in marks.items():
        context.add(key, value)
    add_activity(context, "preparation", prepared)
    context.add(
        "preparation.ui_busy_total_ms",
        sync_ms + prepared.busy_ms + visible.busy_ms + background.busy_ms,
    )
    add_steps(context, timers)
    context.add("images_downloaded", state.network.images)
    context.add("image_mb", state.network.image_bytes / 2**20)
    context.add("visible_tiles", len(handle.visible_items()))
    context.collect_blocks(handle.monitor)
    if state.network.unexpected:
        context.info["unexpected_requests"] = list[JsonValue](
            state.network.unexpected[:20]
        )


class PrepareScenario:
    name = "prepare"
    title = "Préparation d’un deck de 100 cartes (caches vides, réseau simulé)"

    def world(self, count: int) -> CardWorld:
        del count
        return CardWorld()

    def run(self, context: Context) -> None:
        count = context.size(100, 12)
        world = self.world(count)
        deck = world.decklist(count)
        context.info["deck"] = (
            f"{count} cartes distinctes, {deck.count(chr(10)) + 1} lignes"
        )
        with offline(
            gui.generator, world, latency_ms=context.options.latency_ms
        ) as state:
            for _ in context.rounds():
                context.isolation.reset()
                with running_app() as handle:
                    _one_preparation(context, handle, deck, state)
                    errors = handle.dialogs.errors()
                    if errors:
                        raise RuntimeError(f"Erreur affichée : {errors[0]}")


class RichPrepareScenario(PrepareScenario):
    """The same preparation with the volume of a real Moxfield deck.

    Real decks list 20 to 50 printings per card and their Gatherer and
    Scryfall requests write thousands of journal lines; the default
    scenario keeps its smaller world so that its numbers stay comparable.
    """

    name = "prepare-rich"
    title = (
        "Préparation d’un deck de 100 cartes aux volumes d’un vrai deck "
        "(20 à 49 impressions, 20 lignes de journal par carte)"
    )

    def world(self, count: int) -> CardWorld:
        return CardWorld(
            printings_override={index: 20 + index % 30 for index in range(count)},
            api_log_lines=20,
        )
