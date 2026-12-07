"""Run the real ``DeckPrintApp`` under the benchmark's control.

The legacy module is untyped: :func:`attr` and :func:`call` reach its
members by name, as ``tests/support.py`` does for the tests.
"""

from __future__ import annotations

import gc
import os
import queue
import threading
import time
import tkinter as tk
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import ttk
from typing import cast
from unittest.mock import patch

import gui
from benchmarks.tk_runtime import Activity, Pump, UiBlockMonitor
from src.app.infra import perf_trace

Item = dict[str, object]

# Scheduled UI work of the preview; none pending means the UI has settled.
UI_JOBS = (
    "preview_wheel_job",
    "preview_sync_job",
    "preview_fit_job",
    "preview_search_job",
    "preparation_layout_job",
    "toolbar_layout_job",
)


def attr(target: object, name: str) -> object:
    """Read a member of an untyped legacy object."""
    return getattr(target, name)


def call(target: object, name: str, *arguments: object) -> object:
    """Call a method of an untyped legacy object."""
    method = cast(Callable[..., object], getattr(target, name))
    return method(*arguments)


def view_bounds(canvas: tk.Canvas) -> tuple[float, float]:
    """Visible fraction of a canvas: ``yview()`` without its untyped overload."""
    yview = cast(Callable[[], tuple[float, float]], attr(canvas, "yview"))
    return yview()


@dataclass(slots=True)
class Dialogs:
    """Message boxes answered automatically, never shown."""

    shown: list[tuple[str, str]] = field(
        default_factory=lambda: list[tuple[str, str]]()
    )

    def answer(self, kind: str) -> Callable[..., bool]:
        def respond(
            title: object = "", message: object = "", **_options: object
        ) -> bool:
            self.shown.append((kind, f"{title}: {message}"))
            return True

        return respond

    def errors(self) -> list[str]:
        return [text for kind, text in self.shown if kind == "showerror"]


@dataclass(slots=True)
class WheelEvent:
    """The fields of a Tk ``<MouseWheel>`` event the preview reads."""

    widget: tk.Misc
    delta: int
    x_root: int
    y_root: int
    num: int | None = None


@dataclass(slots=True)
class AppHandle:
    app: gui.DeckPrintApp
    root: tk.Tk
    pump: Pump
    monitor: UiBlockMonitor
    dialogs: Dialogs

    # Typed views of the legacy state -------------------------------------
    def items(self) -> list[Item]:
        cards = cast(list[Item], attr(self.app, "card_items"))
        tokens = cast(list[Item], attr(self.app, "token_items"))
        return [*cards, *tokens]

    def flag(self, name: str) -> bool:
        return bool(attr(self.app, name))

    def ui_quiet(self) -> bool:
        return all(attr(self.app, name) is None for name in UI_JOBS)

    def events_empty(self) -> bool:
        return cast("queue.Queue[object]", attr(self.app, "events")).empty()

    def preview_jobs_empty(self) -> bool:
        return cast(gui.PreviewJobs, attr(self.app, "preview_jobs")).qsize() == 0

    def preparation_done(self) -> bool:
        return (
            self.flag("prepared")
            and not self.flag("checking_preparation")
            and not self.flag("preparation_loading")
        )

    def active_tiles(self) -> dict[tuple[str, int], Item]:
        return cast(dict[tuple[str, int], Item], attr(self.app, "preview_active_tiles"))

    def photo_refs(self) -> dict[tuple[str, int, int], object]:
        return cast(dict[tuple[str, int, int], object], attr(self.app, "photo_refs"))

    def visible_items(self) -> list[Item]:
        """Items whose tile intersects the visible part of the preview."""
        canvas = self.app.preview_canvas
        top = float(canvas.canvasy(0))
        bottom = top + canvas.winfo_height()
        visible: list[Item] = []
        for item in self.active_tiles().values():
            rect = cast(tuple[int, int, int, int] | None, item.get("virtual_rect"))
            if rect and rect[1] < bottom and rect[1] + rect[3] > top:
                visible.append(item)
        return visible

    def painted(self, item: Item) -> bool:
        errors = cast(dict[int, str], item.get("preview_errors") or {})
        key = (str(item.get("kind")), cast(int, item.get("grid_index")), 0)
        return key in self.photo_refs() or bool(errors)

    def visible_painted(self) -> bool:
        visible = self.visible_items()
        return bool(visible) and all(self.painted(item) for item in visible)

    def any_painted(self) -> bool:
        return bool(self.photo_refs())

    def widget_count(self) -> int:
        pending: list[tk.Misc] = [self.root]
        count = 0
        while pending:
            widget = pending.pop()
            count += 1
            pending.extend(widget.winfo_children())
        return count

    # Driving ------------------------------------------------------------
    def settle(self, what: str, timeout_s: float = 30.0) -> Activity:
        return self.pump.run_until(self.ui_quiet, timeout_s=timeout_s, what=what)

    def background_idle(self, what: str, timeout_s: float = 120.0) -> Activity:
        """Wait until workers have nothing queued and the UI has caught up."""
        stable_since: list[float] = []

        def idle() -> bool:
            now = time.perf_counter()
            if not (
                self.ui_quiet() and self.events_empty() and self.preview_jobs_empty()
            ):
                stable_since.clear()
                return False
            if not stable_since:
                stable_since.append(now)
            # A job taken by a worker is no longer queued: wait for its event.
            return now - stable_since[0] >= 0.25

        return self.pump.run_until(idle, timeout_s=timeout_s, what=what)

    def wheel(self, notches: int) -> None:
        """Turn the wheel over the preview (negative ``notches`` scrolls down)."""
        canvas = self.app.preview_canvas
        event = WheelEvent(
            canvas,
            delta=120 * notches,
            x_root=canvas.winfo_rootx() + canvas.winfo_width() // 2,
            y_root=canvas.winfo_rooty() + canvas.winfo_height() // 2,
        )
        call(self.app, "_on_preview_mousewheel", event)

    def radio(self, frame: tk.Misc, label: str) -> ttk.Radiobutton:
        for widget in frame.winfo_children():
            if isinstance(widget, ttk.Radiobutton) and widget.cget("text") == label:
                return widget
        raise LookupError(f"Bouton radio absent : {label}")

    def set_layout(self, layout: str, columns: int | None = None) -> None:
        """Choose « Grille » or « Liste » and a column count, as a click would."""
        segments = cast(tk.Misc, attr(self.app, "preview_layout_segments"))
        self.radio(segments, "Liste" if layout == "list" else "Grille").invoke()
        if columns is not None:
            column_segments = cast(tk.Misc, attr(self.app, "preview_column_segments"))
            self.radio(column_segments, str(columns)).invoke()

    def start_preparation(self, decklist: str) -> None:
        app = self.app
        cast(tk.StringVar, attr(app, "mode")).set("decklist")
        call(app, "_switch_source")
        text = cast(tk.Text, attr(app, "deck_text"))
        text.delete("1.0", "end")
        text.insert("1.0", decklist)
        cast(tk.BooleanVar, attr(app, "include_tokens")).set(False)
        cast(tk.BooleanVar, attr(app, "language_fr")).set(True)
        cast(tk.BooleanVar, attr(app, "language_en")).set(True)
        app.prepare()

    def prepare(self, decklist: str, timeout_s: float = 300.0) -> Activity:
        """Prepare a deck and wait for its visual checks and visible images."""
        with self.pump.action("préparation"):
            self.start_preparation(decklist)
        activity = self.pump.run_until(
            self.preparation_done, timeout_s=timeout_s, what="préparation"
        )
        self.background_idle("aperçus après préparation")
        return activity


def data_dir() -> Path:
    override = gui.DATA_DIR_OVERRIDE
    if override is None:
        raise RuntimeError("PHYREXIAN_DATA_DIR doit être défini avant import gui")
    return override


def _join_new_threads(before: set[threading.Thread]) -> None:
    for thread in set(threading.enumerate()) - before:
        if thread.daemon:
            thread.join(timeout=10)


@contextmanager
def running_app(geometry: str = "1600x900") -> Generator[AppHandle]:
    """A real, shown application whose dialogs answer themselves.

    Automatic garbage collection pauses while it runs, as in the tests: a Tk
    image collected on a worker thread cannot reach Tcl without a mainloop.
    Collections happen on the Tk thread, between measured rounds.
    """
    gc.collect()
    collecting = gc.isenabled()
    gc.disable()
    before = set(threading.enumerate())
    dialogs = Dialogs()
    root = tk.Tk()
    app: gui.DeckPrintApp | None = None
    monitor: UiBlockMonitor | None = None
    try:
        with ExitStack() as stack:
            for kind in (
                "askyesno",
                "askokcancel",
                "showerror",
                "showinfo",
                "showwarning",
            ):
                stack.enter_context(
                    patch.object(gui.messagebox, kind, dialogs.answer(kind))
                )
            app = gui.DeckPrintApp(root, session_path=data_dir() / "last-deck.json")
            # Completion sound and PDF viewer: outside the application's window.
            stack.enter_context(patch.object(app, "_notify_completion_async", _nothing))
            stack.enter_context(patch.object(app, "_open_pdf", _nothing))
            root.geometry(geometry)
            root.deiconify()
            pump = Pump(root)
            monitor = UiBlockMonitor(root, pump, perf_trace.recorder())
            pump.run_until(
                lambda: bool(root.winfo_viewable()), timeout_s=20, what="affichage"
            )
            monitor.start()
            yield AppHandle(app, root, pump, monitor, dialogs)
    finally:
        if monitor is not None:
            monitor.stop()
        if app is not None:
            app.close()
        else:
            root.destroy()
        _cancel_timers(root)
        _join_new_threads(before)
        gc.collect()
        if collecting:
            gc.enable()


def _cancel_timers(root: tk.Tk) -> None:
    """Drop the timers of a closed window (its ``_poll_events`` loop, …).

    Without ``mainloop`` the next window's event loop would run them on a
    destroyed interpreter and print « invalid command name ».
    """
    try:
        pending = cast(object, root.tk.call("after", "info"))
        idents = (
            pending.split()
            if isinstance(pending, str)
            else [str(ident) for ident in cast(tuple[object, ...], pending)]
        )
        for ident in idents:
            root.tk.call("after", "cancel", ident)
    except tk.TclError:
        pass


def _nothing(*_arguments: object, **_options: object) -> None:
    return None


def env_flag(name: str) -> bool:
    return os.environ.get(name) == "1"
