"""Two-line edition menu for the Tk preview and per-copy dialog."""

from __future__ import annotations

import sys
import tkinter as tk
import time
import unicodedata
from collections.abc import Callable
from contextlib import suppress
from tkinter import font, ttk
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from PIL import ImageTk

# The open list lets the card visuals underneath show through; text stays legible.
MENU_OPACITY = 0.75
# Card proportions (63.5 x 88.9 mm) for the opaque preview shown beside the list.
HOVER_PREVIEW_BOUNDS = (250, 350)
HOVER_PREVIEW_GAP = 8


def _normalized(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def extension_match(values: tuple[str, ...], query: str) -> int | None:
    """Find an extension by name or code, ignoring accents and case."""
    needle = _normalized(query)
    if not needle:
        return None
    labels = [_normalized(value) for value in values]
    return next((i for i, label in enumerate(labels) if label.startswith(needle)),
                next((i for i, label in enumerate(labels) if needle in label), None))


def extension_search(values: tuple[str, ...], query: str) -> list[str]:
    """Extensions whose name or code contains ``query``, ignoring accents and case."""
    needle = _normalized(query)
    return [value for value in values if needle in _normalized(value)]


def attach_extension_typeahead(picker: ttk.Combobox) -> None:
    """Typing filters the extension list to the matching names and codes.

    The field shows what is typed and the open list keeps only its results;
    Enter or a click chooses one. Closing the list without choosing restores
    the previous extension and the full list.
    """
    popdown = str(picker.tk.call("ttk::combobox::PopdownWindow", str(picker)))
    listbox = f"{popdown}.f.l"
    query = ""
    saved = ""
    full: tuple[str, ...] | None = None

    def is_open() -> bool:
        return bool(int(picker.tk.call("winfo", "ismapped", popdown)))

    def show(matches: list[str]) -> None:
        picker.configure(values=matches)
        picker.tk.call("ttk::combobox::ConfigureListbox", str(picker))
        picker.tk.call("ttk::combobox::PlacePopdown", str(picker), popdown)
        picker.tk.call(listbox, "selection", "clear", 0, "end")
        picker.tk.call(listbox, "selection", "set", 0)
        picker.tk.call(listbox, "activate", 0)
        picker.tk.call(listbox, "see", 0)

    def typed(keysym: str, char: str) -> str:
        nonlocal query, saved, full
        if keysym == "BackSpace":
            if not query:
                return "break"
            candidate = query[:-1]
        elif char and char.isprintable() and not char.isspace() or char == " " and query:
            candidate = query + char
        else:
            return ""
        if not is_open():
            picker.tk.call("ttk::combobox::Post", str(picker))
        if full is None:
            full = tuple(str(value) for value in picker.cget("values"))
            saved = picker.get()
        matches = extension_search(full, candidate) if candidate else list(full)
        if not matches:
            picker.bell()
            return "break"
        query = candidate
        show(matches)
        picker.set(query or saved)
        return "break"

    def closed(window: str) -> None:
        nonlocal query, saved, full
        if window != popdown or full is None:
            return
        chosen = picker.get()
        picker.configure(values=full)
        if chosen not in full:
            picker.set(saved)
        query, saved, full = "", "", None

    command = picker.register(typed)
    picker.tk.call(
        "bind", listbox, "<KeyPress>",
        f'if {{[{command} %K %A] eq "break"}} break',
    )
    # Typing on the closed field opens the list with the first letter.
    picker.bind("<KeyPress>", lambda event: typed(event.keysym, event.char) or None)
    picker.tk.call("bind", popdown, "<Unmap>", f"+{picker.register(closed)} %W")


class EditionRow(NamedTuple):
    printing_id: str
    title: str
    dpi: str
    best: bool


def monitor_work_area(
    field: tk.Misc, point: tuple[int, int] | None = None,
) -> tuple[int, int, int, int]:
    """Return the work area containing the field or pointer in desktop coordinates."""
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
        if point is None:
            rect = wintypes.RECT(
                left, top, left + field.winfo_width(), top + field.winfo_height()
            )
        else:
            x, y = point
            rect = wintypes.RECT(x, y, x + 1, y + 1)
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


def hover_preview_position(
    menu: tuple[int, int, int, int],
    size: tuple[int, int],
    work: tuple[int, int, int, int],
    gap: int = HOVER_PREVIEW_GAP,
) -> tuple[int, int]:
    """Place the preview beside the list without covering it, top-aligned with it."""
    left, top, right, bottom = work
    x, y, width, _height = menu
    preview_width, preview_height = size
    after, before = x + width + gap, x - gap - preview_width
    if after + preview_width <= right:
        px = after
    elif before >= left:
        px = before
    else:
        # Neither side has room: keep the wider side, inside the work area.
        px = after if right - (x + width) >= x - left else before
        px = max(left, min(px, right - preview_width))
    return px, max(top, min(y, bottom - preview_height))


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
        on_hover: Callable[[EditionPicker, int | None], None] | None = None,
        indices: Callable[[], list[int]] | None = None,
        on_empty: Callable[[], None] | None = None,
        on_control_enter: Callable[[tk.Event], str] | None = None,
        opacity: float = MENU_OPACITY,
        **kwargs,
    ):
        super().__init__(master, state="readonly", **kwargs)
        self.rows = rows
        self.indices = indices
        self.on_empty = on_empty
        self.on_control_enter = on_control_enter
        self.menu_indices: list[int] = []
        self.on_open = on_open
        self.on_close = on_close
        self.on_hover = on_hover
        self.opacity = opacity
        self.palette = palette
        self.menu: tk.Toplevel | None = None
        self.entries: list[EditionRow] = []
        self.active = 0
        # Row under the mouse pointer, and the printing it showed when hovered.
        self.hovered: int | None = None
        self._hovered_id: str | None = None
        self.preview: tk.Toplevel | None = None
        self.preview_bounds = HOVER_PREVIEW_BOUNDS
        self._preview_image: tk.PhotoImage | ImageTk.PhotoImage | None = None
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
        self._bind_control_enter(self)
        self.bind("<Unmap>", lambda _event: self.dismiss())
        self.bind("<Destroy>", lambda _event: self.dismiss())

    def _bind_control_enter(self, widget: tk.Misc) -> None:
        if self.on_control_enter is not None:
            for sequence in ("<Control-Return>", "<Control-KP_Enter>"):
                widget.bind(sequence, self.on_control_enter)

    def post(self, _event: tk.Event | None = None) -> str:
        if self.menu is not None or self.instate(["disabled"]):
            return "break"
        self.entries = self.filtered_rows()
        if not self.entries:
            if self.on_empty:
                self.on_empty()
            return "break"
        self._previous_grab = self.grab_current()
        owner = self.winfo_toplevel()
        menu = self.menu = tk.Toplevel(owner)
        try:
            menu.withdraw()
            menu.overrideredirect(True)
            menu.transient(owner)
            self._apply_opacity(menu)
            menu.bind(
                "<Unmap>",
                lambda event: self.dismiss() if event.widget is menu else None,
            )
            menu.configure(background=self.palette["border"], padx=1, pady=1)
            self.active = (
                self.menu_indices.index(self.current())
                if self.current() in self.menu_indices
                else 0
            )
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
            # X11 ignores an opacity requested before the list was mapped.
            self._apply_opacity(menu)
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

    def _apply_opacity(self, menu: tk.Toplevel) -> None:
        if self.opacity < 1:
            # Platforms without window opacity simply keep an opaque list.
            with suppress(tk.TclError):
                menu.attributes("-alpha", self.opacity)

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
        c.bind("<Motion>", lambda event: self._hover_at(event.x, event.y))
        c.bind("<Leave>", self._leave_list)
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
        self._bind_control_enter(menu)

    def filtered_rows(self) -> list[EditionRow]:
        rows = self.rows()
        self.menu_indices = self.indices() if self.indices else list(range(len(rows)))
        return [rows[i] for i in self.menu_indices]

    def neighbor(self, delta: int) -> int | None:
        indices = (
            self.indices() if self.indices else list(range(len(self.cget("values"))))
        )
        current = self.current()
        if delta < 0:
            return next((i for i in reversed(indices) if i < current), None)
        return next((i for i in indices if i > current), None)

    def refresh_menu(self) -> None:
        if self.menu is None:
            return
        rows = self.filtered_rows()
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
        hovered = self.hovered
        if hovered is not None and (
            hovered >= len(rows) or rows[hovered].printing_id != self._hovered_id
        ):
            # Another printing now sits under the pointer: refresh its preview.
            self._set_hover(hovered if hovered < len(rows) else None, force=True)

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
            elif index == self.hovered:
                background = self.palette["tab_hover"]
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
            if self.hovered is not None:
                # The rows moved under a still pointer.
                c = self.canvas
                self._hover_at(event.x_root - c.winfo_rootx(), event.y_root - c.winfo_rooty())
        return "break"

    def _hover_at(self, x: int, y: int) -> None:
        if self.menu is None:
            return
        c = self.canvas
        inside = 0 <= x < c.winfo_width() and 0 <= y < c.winfo_height()
        self._set_hover(int(c.canvasy(y) // self.row_height) if inside else None)

    def _leave_list(self, event: tk.Event) -> None:
        # Grab changes report a leave while the pointer is still over the rows.
        self._hover_at(event.x, event.y)

    def _set_hover(self, index: int | None, *, force: bool = False) -> None:
        if index is not None and not 0 <= index < len(self.entries):
            index = None
        if index == self.hovered and not force:
            return
        self.hovered = index
        self._hovered_id = None if index is None else self.entries[index].printing_id
        if self.menu is not None:
            self._mark_active()
        if index is None:
            self.hide_preview()
        if self.on_hover is not None:
            self.on_hover(self, index)

    def show_preview(
        self,
        index: int,
        image: tk.PhotoImage | ImageTk.PhotoImage | None,
        text: str = "",
        *,
        size: tuple[int, int] | None = None,
    ) -> None:
        """Show a card beside the open list while ``index`` is still hovered.

        ``size`` widens the frame, e.g. to show both faces of a double-faced card.
        """
        menu = self.menu
        if menu is None or index != self.hovered:
            return
        preview = self.preview
        if preview is None:
            preview = self.preview = self._create_preview(menu)
        width, height = size or self.preview_bounds
        frame = preview.nametowidget("frame")
        frame.configure(width=width, height=height)
        label = preview.nametowidget("frame.image")
        label.configure(wraplength=width - 24)
        self._preview_image = image
        label.configure(
            image=image if image is not None else "",
            text="" if image is not None else text,
        )
        menu.update_idletasks()
        x, y = hover_preview_position(
            (menu.winfo_rootx(), menu.winfo_rooty(), menu.winfo_width(), menu.winfo_height()),
            (width + 2, height + 2),
            monitor_work_area(self),
        )
        preview.geometry(f"+{x}+{y}")
        if not preview.winfo_ismapped():
            preview.deiconify()
        preview.lift()

    def _create_preview(self, menu: tk.Toplevel) -> tk.Toplevel:
        # A child of the list: it closes with it and never counts as leaving it.
        preview = tk.Toplevel(menu, name="preview")
        preview.withdraw()
        preview.overrideredirect(True)
        preview.configure(background=self.palette["border"], padx=1, pady=1)
        width, height = self.preview_bounds
        frame = tk.Frame(
            preview, name="frame", width=width, height=height,
            background=self.palette["surface"],
        )
        frame.pack_propagate(False)
        frame.pack()
        tk.Label(
            frame, name="image", bd=0, highlightthickness=0, font=self.dpi_font,
            background=self.palette["surface"], foreground=self.palette["muted"],
            wraplength=width - 24, justify="center",
        ).pack(fill="both", expand=True)
        if self.tk.call("tk", "windowingsystem") == "win32":
            preview.attributes("-topmost", True)
        # Keyboard navigation stays on the list if the system activates the preview.
        preview.bind("<FocusIn>", lambda _event: self.canvas.focus_set())
        return preview

    def hide_preview(self) -> None:
        preview = self.preview
        self._preview_image = None
        if preview is not None:
            with suppress(tk.TclError):
                preview.withdraw()
                preview.nametowidget("frame.image").configure(image="", text="")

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
        self.current(self.menu_indices[index])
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
            self.preview = None
            self._preview_image = None
            try:
                if self.hovered is not None:
                    self.hovered = self._hovered_id = None
                    if self.on_hover is not None:
                        self.on_hover(self, None)
            finally:
                self.on_close(self)
