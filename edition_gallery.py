"""Virtualized edition gallery of the « Choisir l’édition » window.

Only the visible cells (plus one row of margin) exist as canvas items, so a
card with hundreds of printings keeps a bounded number of Tk objects. The
layout rules live in ``app.core.edition_gallery`` and are tested without Tk.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import font, ttk
from typing import TYPE_CHECKING, NamedTuple

from src.app.core.edition_gallery import (
    CapsuleStyle,
    gallery_columns,
    keyboard_target,
    thumbnail_order,
    visible_cells,
)

if TYPE_CHECKING:
    from PIL import ImageTk

CELL_PAD = 6
CELL_GAP = 6
# Scryfall's "small" image is 146 px wide; the cells never stretch it further.
THUMB_MAX_WIDTH = 146
CARD_RATIO = 88.9 / 63.5


class GalleryEntry(NamedTuple):
    """One printing as the gallery shows it."""

    candidate: int
    title: str
    subtitle: str
    source: str
    scryfall: bool
    capsule: CapsuleStyle


class EditionGallery(ttk.Frame):
    """Grid of 1 to 3 columns of printings, drawn on one canvas."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: Mapping[str, str],
        *,
        on_select: Callable[[int], None],
        on_hover: Callable[[int | None], None],
        on_visible: Callable[[list[int], tuple[int, int]], None],
    ) -> None:
        super().__init__(parent)
        self.palette = palette
        self.on_select = on_select
        self.on_hover = on_hover
        self.on_visible = on_visible
        self.entries: list[GalleryEntry] = []
        self.positions: dict[int, int] = {}
        self.selected: int | None = None
        self.hovered: int | None = None
        self.photos: dict[int, ImageTk.PhotoImage | None] = {}
        self.columns: int = 1
        self.cell_width: int = 1
        self.row_height: int = 1
        self.thumb_bounds: tuple[int, int] = (1, 1)
        self.drawn: range = range(0)
        self._paint_job: str | None = None
        self._reported: tuple[tuple[int, ...], tuple[int, int]] | None = None
        self.title_font = font.Font(root=self, family="Segoe UI", size=9, weight="bold")
        self.text_font = font.Font(root=self, family="Segoe UI", size=8)
        self.line = max(
            self.title_font.metrics("linespace"), self.text_font.metrics("linespace")
        )
        self.canvas = tk.Canvas(
            self,
            highlightthickness=2,
            borderwidth=0,
            takefocus=1,
            background=palette["surface"],
            highlightbackground=palette["surface"],
            highlightcolor=palette["accent"],
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self._yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.empty = self.canvas.create_text(
            0,
            0,
            text="Aucune édition ne correspond aux filtres.",
            fill=palette["muted"],
            font=self.text_font,
            state="hidden",
        )
        self.canvas.bind("<Configure>", self._configured)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", self._leave)
        self.canvas.bind("<Button-1>", self._click)
        for key in ("Left", "Right", "Up", "Down", "Prior", "Next", "Home", "End"):
            self.canvas.bind(f"<{key}>", self._key)
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(sequence, self.scroll)
        self.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event: tk.Event[tk.Misc]) -> None:
        # A repaint queued just before the window closes would call a deleted command.
        if event.widget is self and self._paint_job is not None:
            self.after_cancel(self._paint_job)
            self._paint_job = None

    # Data -----------------------------------------------------------------

    def set_entries(
        self, entries: list[GalleryEntry], selected: int | None, *, reveal: bool = True
    ) -> None:
        """Show these printings; keep the thumbnails already loaded."""
        self.entries = entries
        self.positions = {
            entry.candidate: position for position, entry in enumerate(entries)
        }
        self.selected = selected
        self.hovered = None
        self._layout()
        if reveal:
            self.reveal(selected)
        self.repaint()

    def update_entries(self, entries: list[GalleryEntry]) -> None:
        """Refresh texts and capsules (new DPI measurements) without scrolling."""
        same = [entry.candidate for entry in entries] == [
            entry.candidate for entry in self.entries
        ]
        if same:
            self.entries = entries
            self.repaint()
            return
        # A measurement changed what the filters keep: stay on the first printing
        # in view rather than jumping back to the selection.
        anchor = None
        if self.drawn:
            first = visible_cells(
                self.canvas.canvasy(0),
                self.canvas.winfo_height(),
                self.row_height,
                len(self.entries),
                self.columns,
                margin_rows=0,
            )
            if first:
                anchor = self.entries[first.start].candidate
        self.set_entries(entries, self.selected, reveal=False)
        if anchor is not None and (position := self.positions.get(anchor)) is not None:
            self.scroll_to(position)

    def scroll_to(self, position: int) -> None:
        """Put the row of ``position`` at the top of the view."""
        top = self.cell_box(position)[1] - CELL_GAP
        total = float(self.canvas.cget("scrollregion").split()[-1] or 1)
        self.canvas.yview_moveto(max(0, top) / total)
        self.repaint()

    def select(self, index: int | None, *, reveal: bool = True) -> None:
        """Mark ``index`` as the chosen printing without calling back."""
        if self.selected == index:
            return
        self.selected = index
        if reveal:
            self.reveal(index)
        self.repaint()

    def set_thumbnail(self, index: int, photo: ImageTk.PhotoImage | None) -> None:
        """Show a loaded thumbnail, or « indisponible » for ``None``."""
        self.photos[index] = photo
        if (
            position := self.positions.get(index)
        ) is not None and position in self.drawn:
            self.repaint()

    def clear_thumbnails(self) -> None:
        self.photos.clear()
        self._reported = None

    # Geometry ---------------------------------------------------------------

    def _layout(self) -> None:
        inset = int(self.canvas.cget("highlightthickness"))
        width = max(1, self.canvas.winfo_width() - 2 * inset)
        self.columns = gallery_columns(width)
        self.cell_width = max(
            1, (width - CELL_GAP * (self.columns + 1)) // self.columns
        )
        thumb_width = max(1, min(THUMB_MAX_WIDTH, self.cell_width - 2 * CELL_PAD))
        bounds = thumb_width, round(thumb_width * CARD_RATIO)
        if bounds != self.thumb_bounds:
            self.thumb_bounds = bounds
            self.clear_thumbnails()
        self.row_height = bounds[1] + 3 * self.line + 2 * CELL_PAD + 12 + CELL_GAP
        rows = -(-len(self.entries) // self.columns)
        height = rows * self.row_height + CELL_GAP
        self.canvas.configure(scrollregion=(0, 0, width, max(height, 1)))

    def cell_box(self, position: int) -> tuple[int, int, int, int]:
        row, column = divmod(position, self.columns)
        left = CELL_GAP + column * (self.cell_width + CELL_GAP)
        top = CELL_GAP + row * self.row_height
        return left, top, left + self.cell_width, top + self.row_height - CELL_GAP

    def page_rows(self) -> int:
        return max(1, self.canvas.winfo_height() // max(1, self.row_height))

    def reveal(self, index: int | None) -> None:
        position = self.positions.get(index) if index is not None else None
        if position is None:
            return
        _left, top, _right, bottom = self.cell_box(position)
        total = float(self.canvas.cget("scrollregion").split()[-1] or 1)
        view_top = self.canvas.canvasy(0)
        view_height = self.canvas.winfo_height()
        if top < view_top:
            self.canvas.yview_moveto(max(0, top - CELL_GAP) / total)
        elif bottom > view_top + view_height:
            self.canvas.yview_moveto(max(0, bottom + CELL_GAP - view_height) / total)

    def _yview(self, *args: str) -> None:
        """Scrollbar command: ``moveto fraction`` or ``scroll count units|pages``."""
        if args[0] == "moveto":
            self.canvas.yview_moveto(float(args[1]))
        elif args[0] == "scroll":
            what = "pages" if args[2].startswith("page") else "units"
            self.canvas.yview_scroll(int(args[1]), what)
        self.schedule_repaint()

    def scroll(self, event: tk.Event[tk.Misc]) -> str:
        if event.num == 4 or event.delta > 0:
            steps = -1
        else:
            steps = 1
        self.canvas.yview_scroll(steps * 2, "units")
        self.schedule_repaint()
        return "break"

    def _configured(self, _event: tk.Event[tk.Misc]) -> None:
        self._layout()
        self.canvas.coords(self.empty, self.canvas.winfo_width() / 2, 40)
        self.repaint()

    # Painting ---------------------------------------------------------------

    def schedule_repaint(self) -> None:
        if self._paint_job is None:
            self._paint_job = self.after_idle(self.repaint)

    def repaint(self) -> None:
        if self._paint_job is not None:
            self.after_cancel(self._paint_job)
            self._paint_job = None
        canvas = self.canvas
        canvas.delete("cell")
        canvas.itemconfigure(self.empty, state="hidden" if self.entries else "normal")
        top = canvas.canvasy(0)
        self.drawn = visible_cells(
            top,
            canvas.winfo_height(),
            self.row_height,
            len(self.entries),
            self.columns,
        )
        for position in self.drawn:
            self._paint_cell(position)
        wanted = {self.entries[position].candidate for position in self.drawn}
        for index in [index for index in self.photos if index not in wanted]:
            del self.photos[index]
        self._report_visible(top)

    def _report_visible(self, top: float) -> None:
        on_screen = visible_cells(
            top,
            self.canvas.winfo_height(),
            self.row_height,
            len(self.entries),
            self.columns,
            margin_rows=0,
        )
        selected = None if self.selected is None else self.positions.get(self.selected)
        order = thumbnail_order(self.drawn, on_screen, selected)
        indices = tuple(self.entries[position].candidate for position in order)
        report = indices, self.thumb_bounds
        if report != self._reported:
            self._reported = report
            self.on_visible(list(indices), self.thumb_bounds)

    def _paint_cell(self, position: int) -> None:
        entry = self.entries[position]
        colors = self.palette
        canvas = self.canvas
        left, top, right, bottom = self.cell_box(position)
        selected = entry.candidate == self.selected
        if selected:
            fill = colors["accent_soft"]
        elif entry.candidate == self.hovered:
            fill = colors["tab_hover"]
        else:
            fill = colors["surface_alt" if entry.scryfall else "surface"]
        canvas.create_rectangle(
            left,
            top,
            right,
            bottom,
            fill=fill,
            outline=colors["accent"] if selected else colors["border"],
            width=3 if selected else 1,
            tags="cell",
        )
        thumb_w, thumb_h = self.thumb_bounds
        center = (left + right) / 2
        image_top = top + CELL_PAD
        photo = self.photos.get(entry.candidate, False)
        if photo:
            # The Canvas.create_image stub leaves part of its signature untyped:
            # the same Tk command, called directly, keeps the module fully typed.
            canvas.tk.call(
                str(canvas),
                "create",
                "image",
                center,
                image_top + thumb_h / 2,
                "-image",
                str(photo),
                "-tags",
                "cell",
            )
        else:
            text = "Aperçu indisponible" if photo is None else "Chargement…"
            canvas.create_rectangle(
                center - thumb_w / 2,
                image_top,
                center + thumb_w / 2,
                image_top + thumb_h,
                outline=colors["border"],
                dash=(2, 2),
                tags="cell",
            )
            canvas.create_text(
                center,
                image_top + thumb_h / 2,
                text=text,
                fill=colors["muted"],
                font=self.text_font,
                width=thumb_w - 8,
                justify="center",
                tags="cell",
            )
        if selected:
            radius = 11
            x, y = right - CELL_PAD - radius, top + CELL_PAD + radius
            canvas.create_oval(
                x - radius,
                y - radius,
                x + radius,
                y + radius,
                fill=colors["accent"],
                outline=colors["surface"],
                width=2,
                tags="cell",
            )
            canvas.create_text(
                x,
                y,
                text="✓",
                fill=colors["surface"],
                font=self.title_font,
                tags="cell",
            )
        text_left = left + CELL_PAD
        text_width = self.cell_width - 2 * CELL_PAD
        y = image_top + thumb_h + 6
        canvas.create_text(
            text_left,
            y,
            anchor="nw",
            text=self._fit(entry.title, self.title_font, text_width),
            fill=colors["text"],
            font=self.title_font,
            tags="cell",
        )
        y += self.line
        canvas.create_text(
            text_left,
            y,
            anchor="nw",
            text=self._fit(
                f"{entry.subtitle} · {entry.source}", self.text_font, text_width
            ),
            fill=colors["muted"],
            font=self.text_font,
            tags="cell",
        )
        y += self.line + 3
        caption = canvas.create_text(
            text_left + 7,
            y + self.line / 2,
            anchor="w",
            text=entry.capsule.text,
            fill=colors[entry.capsule.foreground],
            font=self.text_font,
            tags="cell",
        )
        # Same rounded capsule as the tiles: a thick line with round caps.
        x0, y0, x1, y1 = canvas.bbox(caption)
        height = y1 - y0 + 2
        middle = (y0 + y1) / 2
        capsule = canvas.create_line(
            x0 - 5 + height / 2,
            middle,
            x1 + 5 - height / 2,
            middle,
            fill=colors[entry.capsule.fill],
            width=height,
            capstyle="round",
            tags="cell",
        )
        canvas.tag_lower(capsule, caption)

    @staticmethod
    def _fit(text: str, face: font.Font, width: int) -> str:
        if face.measure(text) <= width:
            return text
        while text and face.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    # Interaction --------------------------------------------------------------

    def index_at(self, x: int, y: int) -> int | None:
        canvas_x, canvas_y = self.canvas.canvasx(x), self.canvas.canvasy(y)
        column = int((canvas_x - CELL_GAP / 2) // (self.cell_width + CELL_GAP))
        row = int((canvas_y - CELL_GAP / 2) // self.row_height)
        if not 0 <= column < self.columns or row < 0:
            return None
        position = row * self.columns + column
        if position >= len(self.entries):
            return None
        return self.entries[position].candidate

    def _motion(self, event: tk.Event[tk.Misc]) -> None:
        index = self.index_at(event.x, event.y)
        if index != self.hovered:
            self.hovered = index
            self.repaint()
            # The gaps between cells keep the last preview: no flicker between cells.
            if index is not None:
                self.on_hover(index)

    def _leave(self, _event: tk.Event[tk.Misc]) -> None:
        if self.hovered is not None:
            self.hovered = None
            self.repaint()
        self.on_hover(None)

    def _click(self, event: tk.Event[tk.Misc]) -> None:
        self.canvas.focus_set()
        index = self.index_at(event.x, event.y)
        if index is not None:
            self.choose(index)

    def choose(self, index: int) -> None:
        """Select ``index`` as the user would, calling back."""
        self.select(index)
        self.on_select(index)

    def _key(self, event: tk.Event[tk.Misc]) -> str:
        current = (
            self.positions.get(self.selected, -1) if self.selected is not None else -1
        )
        target = keyboard_target(
            current, event.keysym, len(self.entries), self.columns, self.page_rows()
        )
        if target is not None and target != current:
            self.choose(self.entries[target].candidate)
        return "break"
