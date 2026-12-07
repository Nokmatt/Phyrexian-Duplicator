"""Scenario 4: everyday actions on a prepared 100-card deck.

Each action runs as a user's click would (radio buttons, theme buttons,
search field, filters, quantities, « Ajouter des cartes »), then the UI is
pumped until it has settled. ``ui_ms`` is the Tk thread's time for the
action and what it caused; ``settle_ms`` includes the application's own
debounce delays (100 ms for the search).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import cast

import gui
from benchmarks.app_driver import AppHandle, Item, attr, call, running_app
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context
from benchmarks.scenarios.common import measure_action

SEARCH_TEXT = "Bench Card 05"
ADDED_CARD_FIRST = 300


def _first_card(handle: AppHandle) -> Item:
    return next(item for item in handle.items() if item.get("kind") == "card")


def _view_and_columns(context: Context, handle: AppHandle) -> None:
    measure_action(context, handle, "view.list", lambda: handle.set_layout("list"))
    measure_action(context, handle, "view.grid", lambda: handle.set_layout("grid"))
    for columns in (3, 8, 6):
        measure_action(
            context,
            handle,
            f"columns.{columns}",
            lambda columns=columns: handle.set_layout("grid", columns),
        )


def _theme(context: Context, handle: AppHandle) -> None:
    theme = cast(ttk.Button, attr(handle.app, "theme_button"))
    palette = cast(ttk.Button, attr(handle.app, "palette_button"))
    for name in ("theme.light", "theme.dark"):
        measure_action(context, handle, name, theme.invoke)
    for name in ("palette.classic", "palette.phyrexian"):
        measure_action(context, handle, name, palette.invoke)


def _search(context: Context, handle: AppHandle) -> None:
    variable = cast(tk.StringVar, attr(handle.app, "preview_search_text"))
    for length in range(1, len(SEARCH_TEXT) + 1):
        text = SEARCH_TEXT[:length]
        # One keystroke: the field's trace schedules the debounced search.
        sync_ms = handle.pump.timed_action(
            "frappe", lambda text=text: variable.set(text)
        )
        context.add("search.keystroke_ms", sync_ms + handle.pump.wait(0.03).busy_ms)
    measure_action(context, handle, "search.result", lambda: None)
    measure_action(context, handle, "search.clear", lambda: variable.set(""))


def _filters(context: Context, handle: AppHandle) -> None:
    label = gui.PREVIEW_SECTION_LABELS["creature"]
    measure_action(
        context,
        handle,
        "filter.creatures",
        lambda: call(handle.app, "_toggle_preview_type", label),
    )
    measure_action(
        context,
        handle,
        "filter.all",
        lambda: call(handle.app, "_toggle_all_preview_types"),
    )
    panel = cast(ttk.Button, attr(handle.app, "filters_toggle_button"))
    measure_action(context, handle, "filter.panel_open", panel.invoke)
    measure_action(context, handle, "filter.panel_close", panel.invoke)


def _quantities(context: Context, handle: AppHandle) -> None:
    item = _first_card(handle)
    measure_action(
        context,
        handle,
        "quantity.change",
        lambda: call(handle.app, "_set_preview_quantity", item, 3),
    )
    measure_action(
        context,
        handle,
        "quantity.restore",
        lambda: call(handle.app, "_set_preview_quantity", item, 1),
    )
    measure_action(
        context,
        handle,
        "cards.remove",
        lambda: call(handle.app, "_remove_copies", item, int(str(item["quantity"]))),
    )
    measure_action(
        context,
        handle,
        "cards.restore",
        lambda: call(handle.app, "_set_preview_quantity", item, 1),
    )


def _add_cards(context: Context, handle: AppHandle, round_index: int) -> None:
    name = CardWorld.name(ADDED_CARD_FIRST + round_index)
    measure_action(
        context,
        handle,
        "cards.add",
        lambda: call(handle.app, "_start_add_cards", f"1 {name}"),
        done=lambda: not handle.flag("adding_cards"),
    )


class InteractionsScenario:
    name = "interactions"
    title = "Affichage, thème, colonnes, recherche, filtres, ajout/retrait, quantité"

    def run(self, context: Context) -> None:
        count = context.size(100, 12)
        world = CardWorld()
        with offline(gui.generator, world, latency_ms=context.options.latency_ms):
            with running_app() as handle:
                handle.prepare(world.decklist(count))
                handle.monitor.take()
                for round_index in context.rounds():
                    for group in (
                        _view_and_columns,
                        _theme,
                        _search,
                        _filters,
                        _quantities,
                    ):
                        group(context, handle)
                        handle.background_idle("entre deux actions")
                    _add_cards(context, handle, round_index)
                    handle.background_idle("après ajout")
                    context.collect_blocks(handle.monitor)
                context.info["tk_widgets"] = handle.widget_count()
