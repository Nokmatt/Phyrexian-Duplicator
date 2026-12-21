"""Small interactive charts drawn on a Tk canvas for the « Analyser » tab.

Each chart redraws itself when its canvas is resized, shows a tooltip over its
marks and can call back on a click. Text always uses the palette's text inks;
the series colors only fill marks.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

FONT = ("Segoe UI", 9)
SMALL = ("Segoe UI", 8)
BOLD = ("Segoe UI Semibold", 10)
HERO = ("Segoe UI Semibold", 20)
PAD = 8
GAP = 2

# Categorical slots (validated light and dark), in fixed order.
SERIES_LIGHT = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
)
SERIES_DARK = (
    "#338ced",
    "#e76624",
    "#00a888",
    "#d28e05",
    "#e24d8b",
    "#0aac23",
    "#9887ef",
    "#eb6263",
)
# Mana colors follow the game's convention; red and green are close for some
# color-blind readers, so every mana mark also carries its letter.
MANA_LIGHT = {
    "W": "#c9971c",
    "U": "#257de0",
    "B": "#8c5a9e",
    "R": "#ec4647",
    "G": "#008a17",
    "C": "#8a8f98",
}
MANA_DARK = {
    "W": "#d28e05",
    "U": "#338ced",
    "B": "#b07cc6",
    "R": "#eb6263",
    "G": "#0aac23",
    "C": "#9aa3ad",
}

Draw = Callable[["ChartCanvas", int, int], None]
Anchor = Literal["nw", "n", "ne", "w", "center", "e", "sw", "s", "se"]


def _bound[K](handler: Callable[[K], None] | None, key: K) -> Callable[[], None] | None:
    """A no-argument click callback, or None without a handler."""
    if handler is None:
        return None
    return lambda: handler(key)


def _arc(
    c: tk.Canvas, box: tuple[float, float, float, float], **options: str | float
) -> int:
    """``create_arc`` through Tk directly: its stub has no typed signature."""
    flat: list[str | float] = []
    for name, value in options.items():
        flat += [f"-{name}", value]
    return int(c.tk.call(str(c), "create", "arc", *box, *flat))


def series_colors(dark: bool) -> tuple[str, ...]:
    return SERIES_DARK if dark else SERIES_LIGHT


def mana_colors(dark: bool) -> dict[str, str]:
    return MANA_DARK if dark else MANA_LIGHT


@dataclass(frozen=True, slots=True)
class Series:
    name: str
    color: str
    values: Sequence[float]


class ChartCanvas(tk.Canvas):
    """A canvas that owns one draw function, its tooltips and click targets."""

    def __init__(
        self, parent: tk.Misc, palette: Mapping[str, str], *, height: int
    ) -> None:
        super().__init__(parent, height=height, highlightthickness=0, borderwidth=0)
        self.palette = palette
        self._draw: Draw | None = None
        self.tips: dict[int, str] = {}
        self.clicks: dict[int, Callable[[], None]] = {}
        self._tip_items: tuple[int, int] | None = None
        self._size = (0, 0)
        self.bind("<Configure>", self._resized)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda _event: self._hide_tip())
        self.bind("<Button-1>", self._click)

    def show(self, draw: Draw | None) -> None:
        self._draw = draw
        self.redraw()

    def redraw(self) -> None:
        self.configure(background=self.palette["surface"])
        self.delete("all")
        self.tips.clear()
        self.clicks.clear()
        self._tip_items = None
        width, height = self.winfo_width(), self.winfo_height()
        if self._draw is not None and width > 20 and height > 20:
            self._draw(self, width, height)

    def _resized(self, event: tk.Event[tk.Misc]) -> None:
        if (event.width, event.height) != self._size:
            self._size = (event.width, event.height)
            self.redraw()

    def target(
        self, item: int, tip: str, on_click: Callable[[], None] | None = None
    ) -> int:
        self.tips[item] = tip
        if on_click is not None:
            self.clicks[item] = on_click
        return item

    def _item_at(self, x: float, y: float) -> int | None:
        for item in reversed(self.find_overlapping(x - 1, y - 1, x + 1, y + 1)):
            if item in self.tips:
                return item
        return None

    def _hover(self, event: tk.Event[tk.Misc]) -> None:
        item = self._item_at(event.x, event.y)
        self.configure(cursor="hand2" if item in self.clicks else "")
        if item is None:
            self._hide_tip()
            return
        self._show_tip(event.x, event.y, self.tips[item])

    def _show_tip(self, x: int, y: int, text: str) -> None:
        self._hide_tip()
        label = self.create_text(
            0, 0, text=text, anchor="nw", font=FONT, fill=self.palette["text"]
        )
        x1, y1, x2, y2 = self.bbox(label)
        width, height = x2 - x1 + 12, y2 - y1 + 8
        left = min(max(4, x + 12), max(4, self.winfo_width() - width - 4))
        top = (
            y + 14 if y + 14 + height < self.winfo_height() else max(4, y - height - 8)
        )
        self.moveto(label, left + 6, top + 4)
        box = self.create_rectangle(
            left,
            top,
            left + width,
            top + height,
            fill=self.palette["surface_alt"],
            outline=self.palette["border"],
        )
        self.tag_raise(label, box)
        self._tip_items = (box, label)

    def _hide_tip(self) -> None:
        if self._tip_items is not None:
            for item in self._tip_items:
                self.delete(item)
            self._tip_items = None

    def _click(self, event: tk.Event[tk.Misc]) -> None:
        item = self._item_at(event.x, event.y)
        if item is not None and item in self.clicks:
            self._hide_tip()
            self.clicks[item]()

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        anchor: Anchor = "center",
        muted: bool = False,
        font: tuple[str, int] = FONT,
    ) -> int:
        color = self.palette["muted" if muted else "text"]
        return self.create_text(x, y, text=value, anchor=anchor, font=font, fill=color)


_NICE_TICKS = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, 100)


def _nice_max(value: float) -> float:
    """The smallest axis top above ``value`` whose four steps are round numbers."""
    if value <= 0:
        return 4.0
    step = value / 4
    scale = 1.0
    while step > _NICE_TICKS[-1] * scale:
        scale *= 10
    return 4 * next(tick * scale for tick in _NICE_TICKS if tick * scale >= step)


def _value_axis(
    c: ChartCanvas,
    left: int,
    top: int,
    right: int,
    bottom: int,
    maximum: float,
    *,
    percent: bool = False,
) -> None:
    for i in range(5):
        value = maximum * i / 4
        y = bottom - (bottom - top) * i / 4
        c.create_line(
            left, y, right, y, fill=c.palette["border"], dash=() if i == 0 else (2, 3)
        )
        label = f"{value:.0%}" if percent else f"{value:g}"
        c.text(left - 4, y, label, anchor="e", muted=True, font=SMALL)


def stacked_columns(
    labels: Sequence[str],
    series: Sequence[Series],
    *,
    overlay: Sequence[float] | None = None,
    overlay_name: str = "",
    on_click: Callable[[int], None] | None = None,
) -> Draw:
    """Columns stacked by series, with an optional reference line (one axis)."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        legend_h = _legend(
            c,
            [(s.name, s.color) for s in series if any(s.values)]
            + ([(overlay_name, c.palette["text"])] if overlay else []),
            PAD,
            PAD,
            width - PAD,
        )
        left, top, right, bottom = 32, PAD + legend_h + 6, width - PAD, height - 22
        totals = [sum(s.values[i] for s in series) for i in range(len(labels))]
        heights: list[float] = [*totals, *(overlay or [])]
        peak = _nice_max(max(heights, default=1.0))
        _value_axis(c, left, top, right, bottom, peak)
        slot = (right - left) / max(1, len(labels))
        bar = min(34.0, slot * 0.62)
        for i, label in enumerate(labels):
            x = left + slot * i + (slot - bar) / 2
            y = float(bottom)
            for s in series:
                value = s.values[i]
                if not value:
                    continue
                h = (bottom - top) * value / peak
                c.create_rectangle(
                    x, y - h + GAP / 2, x + bar, y, fill=s.color, width=0
                )
                y -= h
            c.text(x + bar / 2, bottom + 10, label, muted=True)
            if totals[i]:
                c.text(x + bar / 2, y - 7, f"{totals[i]:g}", font=SMALL)
            detail = "\n".join(
                f"{s.name} : {s.values[i]:g}" for s in series if s.values[i]
            )
            extra = f"\n{overlay_name} : {overlay[i]:.1f}" if overlay else ""
            hit = c.create_rectangle(
                left + slot * i, top, left + slot * (i + 1), bottom, fill="", outline=""
            )
            callback = _bound(on_click, i)
            c.target(
                hit,
                f"MV {label} — {totals[i]:g} carte(s)\n{detail}{extra}".strip(),
                callback,
            )
        if overlay:
            points: list[float] = []
            for i, value in enumerate(overlay):
                points += [
                    left + slot * (i + 0.5),
                    bottom - (bottom - top) * value / peak,
                ]
            if len(points) >= 4:
                c.create_line(*points, fill=c.palette["text"], width=2, dash=(4, 3))

    return draw


def _legend(
    c: ChartCanvas, entries: Sequence[tuple[str, str]], x0: int, y0: int, right: int
) -> int:
    """Draw a wrapping legend; return its height."""
    if len(entries) < 2:
        return 0
    x, y = x0, y0
    for name, color in entries:
        label = c.text(x + 14, y + 6, name, anchor="w", muted=True, font=SMALL)
        _, _, x2, _ = c.bbox(label)
        if x2 > right and x > x0:
            x, y = x0, y + 16
            c.coords(label, x + 14, y + 6)
            _, _, x2, _ = c.bbox(label)
        c.create_rectangle(x, y + 1, x + 10, y + 11, fill=color, width=0)
        x = x2 + 14
    return y - y0 + 14


def donut(
    slices: Sequence[tuple[str, str, float]],
    *,
    center: str,
    caption: str,
    on_click: Callable[[str], None] | None = None,
) -> Draw:
    """A ring of shares; each slice is labeled with its name outside the ring."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        total = sum(value for _, _, value in slices)
        size = min(width - 120, height - 2 * PAD)
        cx, cy = width / 2, height / 2
        r = size / 2
        if total <= 0 or r < 20:
            c.text(cx, cy, "Aucun symbole de mana coloré", muted=True)
            return
        start = 90.0
        for name, color, value in slices:
            if value <= 0:
                continue
            extent = -360 * value / total
            item = _arc(
                c,
                (cx - r, cy - r, cx + r, cy + r),
                start=start,
                extent=extent,
                style="pieslice",
                fill=color,
                outline=c.palette["surface"],
                width=GAP,
            )
            middle = math.radians(start + extent / 2)
            lx, ly = cx + (r + 16) * math.cos(middle), cy - (r + 16) * math.sin(middle)
            c.text(
                lx,
                ly,
                f"{name} {value / total:.0%}",
                font=SMALL,
                anchor="w" if math.cos(middle) >= 0 else "e",
            )
            callback = _bound(on_click, name)
            c.target(
                item, f"{name} : {value:g} symbole(s), {value / total:.0%}", callback
            )
            start += extent
        inner = r * 0.58
        c.create_oval(
            cx - inner,
            cy - inner,
            cx + inner,
            cy + inner,
            fill=c.palette["surface"],
            outline="",
        )
        c.text(cx, cy - 7, center, font=BOLD)
        c.text(cx, cy + 10, caption, muted=True, font=SMALL)

    return draw


def paired_bars(
    groups: Sequence[tuple[str, str, float, float]], first: str, second: str
) -> Draw:
    """Two bars per group on one count axis: the first solid, the second hatched."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        c.create_rectangle(
            PAD, PAD + 1, PAD + 10, PAD + 11, fill=c.palette["muted"], width=0
        )
        c.text(PAD + 14, PAD + 6, first, anchor="w", muted=True, font=SMALL)
        c.create_rectangle(
            PAD + 120,
            PAD + 1,
            PAD + 130,
            PAD + 11,
            outline=c.palette["muted"],
            fill=c.palette["muted"],
            stipple="gray50",
        )
        c.text(PAD + 134, PAD + 6, second, anchor="w", muted=True, font=SMALL)
        left, top, right, bottom = 32, PAD + 24, width - PAD, height - 22
        peak = _nice_max(max([v for g in groups for v in g[2:]], default=1))
        _value_axis(c, left, top, right, bottom, peak)
        slot = (right - left) / max(1, len(groups))
        bar = min(22.0, slot * 0.3)
        for i, (name, color, a, b) in enumerate(groups):
            x = left + slot * i + slot / 2 - bar - GAP / 2
            for offset, value, stipple in ((0.0, a, ""), (bar + GAP, b, "gray50")):
                h = (bottom - top) * value / peak
                c.create_rectangle(
                    x + offset,
                    bottom - h,
                    x + offset + bar,
                    bottom,
                    fill=color,
                    outline=color if stipple else "",
                    stipple=stipple,
                )
                c.text(x + offset + bar / 2, bottom - h - 7, f"{value:g}", font=SMALL)
            c.text(left + slot * (i + 0.5), bottom + 10, name, muted=True)
            hit = c.create_rectangle(
                left + slot * i, top, left + slot * (i + 1), bottom, fill="", outline=""
            )
            ratio = f"{b / a:.2f} source(s) par symbole" if a else "aucun symbole"
            c.target(hit, f"{name}\n{first} : {a:g}\n{second} : {b:g}\n{ratio}")

    return draw


@dataclass(frozen=True, slots=True)
class BarRow:
    label: str
    value: float
    color: str
    tip: str
    low: float | None = None
    high: float | None = None
    on_click: Callable[[], None] | None = None


def horizontal_bars(
    rows: Sequence[BarRow], *, maximum: float | None = None, value_format: str = "{:g}"
) -> Draw:
    """Horizontal bars, each with an optional target band behind it."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        if not rows:
            return
        label_w = 150
        left, right = PAD + label_w, width - PAD - 36
        row_h = (height - 2 * PAD) / len(rows)
        peak = maximum or _nice_max(
            max([max(r.value, r.high or 0, r.low or 0) for r in rows], default=1)
        )
        for i, row in enumerate(rows):
            top = PAD + row_h * i
            mid = top + row_h / 2
            thick = min(14.0, row_h * 0.55)
            c.text(left - 8, mid, row.label, anchor="e")
            if row.low is not None and row.high is not None:
                bx1 = left + (right - left) * row.low / peak
                bx2 = left + (right - left) * min(row.high, peak) / peak
                c.create_rectangle(
                    bx1,
                    mid - thick / 2 - 3,
                    bx2,
                    mid + thick / 2 + 3,
                    fill=c.palette["accent_soft"],
                    outline="",
                )
            elif row.low is not None:
                # A minimum only: a tick marks it, the band would run to the edge.
                tick = left + (right - left) * min(row.low, peak) / peak
                c.create_line(
                    tick,
                    mid - thick / 2 - 4,
                    tick,
                    mid + thick / 2 + 4,
                    fill=c.palette["muted"],
                    width=2,
                )
            length = (right - left) * min(row.value, peak) / peak
            item = c.create_rectangle(
                left,
                mid - thick / 2,
                left + max(length, 2),
                mid + thick / 2,
                fill=row.color,
                width=0,
            )
            c.text(
                left + length + 6,
                mid,
                value_format.format(row.value),
                anchor="w",
                font=SMALL,
            )
            hit = c.create_rectangle(
                PAD, top, width - PAD, top + row_h, fill="", outline=""
            )
            c.tag_lower(hit, item)
            c.target(hit, row.tip, row.on_click)

    return draw


def gauge(value: float, maximum: float, *, color: str, caption: str) -> Draw:
    """A half-ring gauge with the value as a hero number."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        r = min(width / 2 - PAD, height - 30)
        cx, cy = width / 2, PAD + r + 4
        box = (cx - r, cy - r, cx + r, cy + r)
        thickness = max(8.0, r * 0.22)
        _arc(
            c,
            box,
            start=0,
            extent=180,
            style="arc",
            outline=c.palette["border"],
            width=thickness,
        )
        share = max(0.0, min(1.0, value / maximum))
        item = _arc(
            c,
            box,
            start=180,
            extent=-180 * share,
            style="arc",
            outline=color,
            width=thickness,
        )
        c.text(cx, cy - r * 0.25, f"{value:.1f}", font=HERO)
        c.text(cx, cy + 12, caption, muted=True, font=SMALL)
        c.target(item, f"{value:.1f} / {maximum:g}")

    return draw


def lines(
    x_labels: Sequence[str],
    series: Sequence[Series],
    *,
    percent: bool = True,
    x_title: str = "",
) -> Draw:
    """Lines on one axis with a per-column tooltip listing every series."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        legend_h = _legend(
            c, [(s.name, s.color) for s in series], PAD, PAD, width - PAD
        )
        left, top, right, bottom = 38, PAD + legend_h + 8, width - PAD, height - 24
        peak = (
            1.0
            if percent
            else _nice_max(max([v for s in series for v in s.values], default=1))
        )
        _value_axis(c, left, top, right, bottom, peak, percent=percent)
        count = len(x_labels)
        step = (right - left) / max(1, count - 1)
        for s in series:
            points = [
                coord
                for i, v in enumerate(s.values)
                for coord in (left + step * i, bottom - (bottom - top) * v / peak)
            ]
            if len(points) >= 4:
                c.create_line(*points, fill=s.color, width=2)
            for i in range(0, len(points), 2):
                x, y = points[i], points[i + 1]
                c.create_oval(
                    x - 3,
                    y - 3,
                    x + 3,
                    y + 3,
                    fill=s.color,
                    outline=c.palette["surface"],
                    width=GAP,
                )
        for i, label in enumerate(x_labels):
            x = left + step * i
            c.text(x, bottom + 10, label, muted=True, font=SMALL)
            fmt = "{:.0%}" if percent else "{:g}"
            detail = "\n".join(f"{s.name} : {fmt.format(s.values[i])}" for s in series)
            hit = c.create_rectangle(
                x - step / 2, top, x + step / 2, bottom, fill="", outline=""
            )
            c.target(hit, f"{x_title} {label}\n{detail}".strip())

    return draw


def columns(
    labels: Sequence[str],
    values: Sequence[float],
    *,
    colors: Sequence[str],
    percent: bool = True,
    tips: Sequence[str] | None = None,
) -> Draw:
    """Single-series columns (a color per column is allowed for status)."""

    def draw(c: ChartCanvas, width: int, height: int) -> None:
        left, top, right, bottom = 38, PAD + 8, width - PAD, height - 22
        peak = (
            _nice_max(max(values, default=1))
            if not percent
            else max(0.2, math.ceil(max(values, default=0.2) * 5) / 5)
        )
        _value_axis(c, left, top, right, bottom, peak, percent=percent)
        slot = (right - left) / max(1, len(values))
        bar = min(30.0, slot * 0.6)
        for i, value in enumerate(values):
            x = left + slot * i + (slot - bar) / 2
            h = (bottom - top) * value / peak
            c.create_rectangle(
                x, bottom - h, x + bar, bottom, fill=colors[i % len(colors)], width=0
            )
            c.text(x + bar / 2, bottom + 10, labels[i], muted=True)
            hit = c.create_rectangle(
                left + slot * i, top, left + slot * (i + 1), bottom, fill="", outline=""
            )
            text = f"{value:.1%}" if percent else f"{value:g}"
            c.target(hit, tips[i] if tips else f"{labels[i]} : {text}")

    return draw
