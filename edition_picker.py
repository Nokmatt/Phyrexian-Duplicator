"""Two-line edition menu for the Tk preview and per-copy dialog."""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from contextlib import suppress
from tkinter import font, ttk
from typing import NamedTuple


class EditionRow(NamedTuple):
    printing_id: str
    title: str
    dpi: str
    best: bool


def monitor_work_area(field: tk.Misc) -> tuple[int, int, int, int]:
    """Return the work area containing the field in Tk's desktop coordinates."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("size", wintypes.DWORD),
                ("monitor", wintypes.RECT),
                ("work", wintypes.RECT),
                ("flags", wintypes.DWORD),
            ]

        api = ctypes.windll.user32
        api.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
        api.MonitorFromRect.restype = wintypes.HANDLE
        left, top = field.winfo_rootx(), field.winfo_rooty()
        rect = wintypes.RECT(
            left, top, left + field.winfo_width(), top + field.winfo_height()
        )
        monitor = api.MonitorFromRect(ctypes.byref(rect), 2)  # MONITOR_DEFAULTTONEAREST
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        # A pointer-sized handle is necessary on 64-bit Windows.
        if monitor and api.GetMonitorInfoW(
            wintypes.HANDLE(monitor), ctypes.byref(info)
        ):
            work = info.work
            return work.left, work.top, work.right, work.bottom
    x, y = field.winfo_vrootx(), field.winfo_vrooty()
    return x, y, x + field.winfo_vrootwidth(), y + field.winfo_vrootheight()


def popup_geometry(
    field: tuple[int, int, int, int],
    work: tuple[int, int, int, int],
    width: int,
    height: int,
) -> str:
    left, top, right, bottom = work
    x, y, field_w, field_h = field
    width = min(max(field_w, width), right - left)
    below = bottom - (y + field_h)
    above = y - top
    upwards = below < height and above > below
    height = max(1, min(height, above if upwards else below, bottom - top))
    x = max(left, min(x, right - width))
    y = max(top, min(y - height if upwards else y + field_h, bottom - height))
    # Tk interprets "-100" as a distance from the right. "+-100" is an absolute x.
    return f"{width}x{height}+{x}+{y}"


class EditionPicker(ttk.Combobox):
    """A compact read-only field with a scrollable, formatted edition list."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        rows: Callable[[], list[EditionRow]],
        on_open: Callable[[EditionPicker], None],
        on_close: Callable[[EditionPicker], None],
        palette: dict[str, str],
        **kwargs,
    ):
        super().__init__(master, state="readonly", **kwargs)
        self.rows = rows
        self.on_open = on_open
        self.on_close = on_close
        self.palette = palette
        self.menu: tk.Toplevel | None = None
        self.entries: list[EditionRow] = []
        self.active = 0
        self.visible_indices = range(0)
        self._previous_grab: tk.Misc | None = None
        self._drawn: dict[int, EditionRow] = {}
        self._focus_job: str | None = None
        for sequence in (
            "<ButtonPress-1>",
            "<Down>",
            "<Up>",
            "<F4>",
            "<space>",
            "<Return>",
        ):
            self.bind(sequence, self.post)
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(sequence, lambda _event: "break")
        self.bind("<Unmap>", lambda _event: self.dismiss())
        self.bind("<Destroy>", lambda _event: self.dismiss())

    def post(self, _event: tk.Event | None = None) -> str:
        if self.menu is not None or self.instate(["disabled"]):
            return "break"
        self.entries = self.rows()
        if not self.entries:
            return "break"
        self._previous_grab = self.grab_current()
        owner = self.winfo_toplevel()
        menu = self.menu = tk.Toplevel(owner)
        try:
            menu.withdraw()
            menu.overrideredirect(True)
            menu.transient(owner)
            menu.bind(
                "<Unmap>",
                lambda event: self.dismiss() if event.widget is menu else None,
            )
            menu.configure(background=self.palette["border"], padx=1, pady=1)
            self.active = min(max(0, self.current()), len(self.entries) - 1)
            self._build_list(menu)
            if self.tk.call("tk", "windowingsystem") == "win32":
                # Match the lifetime and stacking of Tk's native combobox popdown.
                menu.attributes("-topmost", True)
            menu.deiconify()
            menu.update_idletasks()
            if self.menu is menu:
                if menu.winfo_viewable():
                    self._activate(menu)
                else:
                    menu.bind(
                        "<Map>",
                        lambda event: (
                            self._activate(menu) if event.widget is menu else None
                        ),
                    )
        except Exception:
            self.dismiss()
            raise
        return "break"

    def _activate(self, menu: tk.Toplevel) -> None:
        if self.menu is not menu:
            return
        try:
            menu.unbind("<Map>")
            # A mapped override-redirect window can still be *behind* its Tk owner.
            # Raising it before capturing input is essential on Windows.
            menu.lift()
            self._resize_list()
            menu.grab_set()
            self.canvas.focus_force()
            menu.bind("<FocusOut>", lambda _event: self._check_focus_later(menu))
            self.on_open(self)
        except Exception:
            self.dismiss()
            raise

    def _check_focus_later(self, menu: tk.Toplevel) -> None:
        if self.menu is menu and self._focus_job is None:
            self._focus_job = self.after_idle(self._dismiss_if_unfocused, menu)

    def _dismiss_if_unfocused(self, menu: tk.Toplevel) -> None:
        self._focus_job = None
        if self.menu is not menu:
            return
        focus = str(self.tk.call("focus", "-displayof", self))
        if focus != str(menu) and not focus.startswith(f"{menu}."):
            self.dismiss()

    def _build_list(self, menu: tk.Toplevel) -> None:
        self.title_font = font.Font(root=self, family="Segoe UI", size=10, weight="bold")
        self.dpi_font = font.Font(root=self, family="Segoe UI", size=8)
        self._title_height = self.title_font.metrics("linespace")
        self.row_height = 14 + self._title_height + self.dpi_font.metrics("linespace")
        c = self.canvas = tk.Canvas(
            menu,
            highlightthickness=0,
            bd=0,
            background=self.palette["surface"],
            cursor="hand2",
            yscrollincrement=self.row_height,
        )
        bar = ttk.Scrollbar(menu, command=c.yview)
        self._drawn.clear()
        self._canvas_width = 0
        self._row_pressed = False
        self._initial_reveal = True
        self._cursor = c.create_line(
            0, 0, 0, 0, width=3, capstyle="round", fill=self.palette["accent"]
        )

        def scrolled(first, last):
            if self.menu is menu:
                bar.set(first, last)
                self._paint_visible()

        c.configure(
            yscrollcommand=scrolled,
            scrollregion=(0, 0, 1, len(self.entries) * self.row_height),
        )
        bar.pack(side="right", fill="y")
        c.pack(side="left", fill="both", expand=True)
        # Measure each distinct glyph once. Long lists otherwise require hundreds
        # of synchronous Tk font calls before the first row can appear.
        glyphs = set("".join(row.title for row in self.entries))
        widths = {glyph: self.title_font.measure(glyph) for glyph in glyphs}
        title_width = max(sum(widths[ch] for ch in row.title) for row in self.entries)
        work = monitor_work_area(self)
        field = (
            self.winfo_rootx(),
            self.winfo_rooty(),
            self.winfo_width(),
            self.winfo_height(),
        )
        menu.geometry(
            popup_geometry(
                field,
                work,
                title_width + bar.winfo_reqwidth() + 32,
                self.row_height * min(8, len(self.entries)) + 2,
            )
        )
        c.bind("<Configure>", lambda _event: self._resize_list())
        self._paint_visible()
        c.bind("<ButtonPress-1>", self._press_row)
        c.bind("<ButtonRelease-1>", self._click)
        menu.bind("<ButtonPress-1>", self._outside)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            menu.bind(seq, self.scroll_menu)
        for seq in (
            "<Up>",
            "<Down>",
            "<Home>",
            "<End>",
            "<Prior>",
            "<Next>",
            "<Return>",
            "<space>",
            "<Escape>",
            "<Tab>",
            "<Shift-Tab>",
            "<F4>",
        ):
            menu.bind(seq, self._key)

    def refresh_menu(self) -> None:
        if self.menu is None:
            return
        rows = self.rows()
        if not rows:
            self.dismiss()
            return
        previous = self.entries[self.active].printing_id
        self.entries = rows
        if self.active >= len(rows) or rows[self.active].printing_id != previous:
            self.active = next(
                (i for i, row in enumerate(rows) if row.printing_id == previous),
                min(len(rows) - 1, max(0, self.current())),
            )
        self.canvas.configure(scrollregion=(0, 0, 1, len(rows) * self.row_height))
        self._paint_visible()

    def _resize_list(self) -> None:
        if self.menu is None:
            return
        if self._initial_reveal and self.canvas.winfo_height() > 1:
            self._initial_reveal = False
            self._reveal_active()
        self._paint_visible()

    def _paint_visible(self) -> None:
        if self.menu is None:
            return
        c, h = self.canvas, self.row_height
        width = c.winfo_width()
        top = c.canvasy(0)
        first = max(0, int(top // h))
        stop = min(len(self.entries), int((top + c.winfo_height()) // h) + 1)
        self.visible_indices = range(first, stop)
        resized = width != self._canvas_width
        self._canvas_width = width
        for i in list(self._drawn):
            if i < first or i >= stop:
                c.delete(f"row{i}")
                del self._drawn[i]
        for i in range(first, stop):
            row = self.entries[i]
            y = i * h
            old = self._drawn.get(i)
            if old is None:
                c.create_rectangle(
                    0, y, width, y + h, width=0, tags=(f"bg{i}", f"row{i}")
                )
                c.create_text(
                    13,
                    y + 5,
                    anchor="nw",
                    font=self.title_font,
                    fill=self.palette["text"],
                    tags=(f"title{i}", f"row{i}"),
                )
                c.create_text(
                    width - 12,
                    y + 7 + self._title_height,
                    anchor="ne",
                    font=self.dpi_font,
                    fill=self.palette["muted"],
                    tags=(f"dpi{i}", f"row{i}"),
                )
            elif resized:
                c.coords(f"bg{i}", 0, y, width, y + h)
                c.coords(f"dpi{i}", width - 12, y + 7 + self._title_height)
            if row != old:
                c.itemconfigure(f"title{i}", text=row.title)
                c.itemconfigure(f"dpi{i}", text=row.dpi)
                self._drawn[i] = row
        self._mark_active()

    def _mark_active(self) -> None:
        y = self.active * self.row_height
        for index in self._drawn:
            if self.entries[index].best:
                background = self.palette["best_dpi"]
            elif index == self.active:
                background = self.palette["accent_soft"]
            else:
                background = self.palette["surface_alt" if index % 2 else "surface"]
            self.canvas.itemconfigure(f"bg{index}", fill=background)
        self.canvas.coords(self._cursor, 4, y + 7, 4, y + self.row_height - 7)
        self.canvas.tag_raise(self._cursor)

    def _press_row(self, _event):
        self._row_pressed = True

    def _reveal_active(self):
        top = self.canvas.canvasy(0)
        height = self.canvas.winfo_height()
        y = self.active * self.row_height
        if y < top or y + self.row_height > top + height:
            dest = y if y < top else y + self.row_height - height
            self.canvas.yview_moveto(dest / (len(self.entries) * self.row_height))

    def scroll_menu(self, event):
        if self.menu is not None:
            if event.num in (4, 5):
                steps = -1 if event.num == 4 else 1
            elif event.delta:
                steps = -int(event.delta / 120) or (-1 if event.delta > 0 else 1)
            else:
                return "break"
            self.canvas.yview_scroll(steps, "units")
        return "break"

    def _click(self, event):
        if not self._row_pressed:
            return "break"
        self._row_pressed = False
        if not (
            0 <= event.x < self.canvas.winfo_width()
            and 0 <= event.y < self.canvas.winfo_height()
        ):
            return "break"
        i = int(self.canvas.canvasy(event.y) // self.row_height)
        if 0 <= i < len(self.entries):
            self._select(i)
        return "break"

    def _outside(self, event):
        menu = self.menu
        if menu and not (
            menu.winfo_rootx() <= event.x_root < menu.winfo_rootx() + menu.winfo_width()
            and menu.winfo_rooty()
            <= event.y_root
            < menu.winfo_rooty() + menu.winfo_height()
        ):
            self.dismiss()
            return "break"

    def _key(self, event):
        key = event.keysym
        if key in ("Return", "space"):
            self._select(self.active)
        elif key in ("Escape", "F4", "Tab", "ISO_Left_Tab"):
            self.dismiss()
            if key in ("Tab", "ISO_Left_Tab"):
                target = self.tk_focusPrev() if event.state & 1 else self.tk_focusNext()
                if target:
                    target.focus_set()
        else:
            page = max(1, self.canvas.winfo_height() // self.row_height)
            dest = {
                "Down": self.active + 1,
                "Up": self.active - 1,
                "Home": 0,
                "End": len(self.entries) - 1,
                "Prior": self.active - page,
                "Next": self.active + page,
            }
            self.active = max(0, min(len(self.entries) - 1, dest[key]))
            self._mark_active()
            self._reveal_active()
        return "break"

    def _select(self, index: int):
        self.current(index)
        self.dismiss()
        self.event_generate("<<ComboboxSelected>>")

    def dismiss(self):
        menu = self.menu
        if menu is None:
            return
        self.menu = None
        if self._focus_job is not None:
            self.after_cancel(self._focus_job)
            self._focus_job = None
        previous, self._previous_grab = self._previous_grab, None
        try:
            with suppress(tk.TclError):
                if menu.grab_status() is not None:
                    menu.grab_release()
            with suppress(tk.TclError):
                menu.destroy()
            with suppress(tk.TclError):
                if (
                    previous is not None
                    and previous.winfo_viewable()
                    and previous.grab_current() is None
                ):
                    previous.grab_set()
                if self.winfo_exists() and self.winfo_viewable():
                    self.focus_set()
        finally:
            self._drawn.clear()
            self.on_close(self)
