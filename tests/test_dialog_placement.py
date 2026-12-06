"""Secondary windows follow the monitor of the main Tk window."""

import tkinter as tk
from collections.abc import Callable
from typing import cast
from unittest.mock import patch

import pytest

import gui
from tests.support import dynamic_attribute
from tests.test_gui_behaviors import _hidden_app  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("_ask_resume_session", ("Une carte", "12:00")),
        ("_open_quality_details", ()),
        ("_open_add_cards", ()),
    ],
)
def test_dialog_centers_on_main_monitor(method: str, args: tuple[str, ...]) -> None:
    # Monitor to the left of the primary screen, with a work area offset from y=0.
    work_area = left, top, right, bottom = -1400, 60, -200, 920

    def close_dialog(window: tk.Toplevel) -> None:
        window.destroy()

    with (
        _hidden_app() as app,
        patch.object(gui, "monitor_work_area", return_value=work_area) as work,
        patch.object(app, "_can_add_cards", return_value=True),
        patch.object(app.root, "wait_window", side_effect=close_dialog),
        patch.object(tk.Toplevel, "geometry", autospec=True) as geometry,
    ):
        action = cast(Callable[..., object], dynamic_attribute(app, method))
        action(*args)
        work.assert_called_once_with(app.root)
        size, x, y = str(geometry.call_args.args[1]).split("+")
        width, height = map(int, size.split("x"))
        assert int(x) == left + (right - left - width) // 2
        assert int(y) == top + (bottom - top - height) // 2


def test_native_dialogs_use_the_main_window_as_owner() -> None:
    with (
        _hidden_app() as app,
        patch.object(gui.filedialog, "askopenfilename", return_value="") as open_deck,
        patch.object(gui.filedialog, "askdirectory", return_value="") as choose_folder,
        patch.object(gui.messagebox, "showerror") as invalid_source,
    ):
        for method in ("_load_deck_file", "_browse_output"):
            cast(Callable[[], None], dynamic_attribute(app, method))()
        app.prepare()
        for dialog in (open_deck, choose_folder, invalid_source):
            assert dialog.call_args.kwargs["parent"] is app.root
