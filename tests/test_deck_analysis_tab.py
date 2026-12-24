"""The « Analyser » tab shows the report, draws its charts and simulates swaps."""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from PIL import Image

from app.viewmodels.deck_analysis_vm import DeckAnalysisViewModel, Services, State
from deck_analysis_tab import DeckAnalysisTab
from tests.test_deck_analysis_images import FakeImages
from tests.test_deck_analysis_sources import Combos as FakeCombos
from tests.test_deck_analysis_sources import FakeStats, lines, oracle

PALETTE = {
    "background": "#151D25",
    "surface": "#202B35",
    "surface_alt": "#1A242E",
    "text": "#E6EEF4",
    "muted": "#ACBAC8",
    "border": "#3A4A59",
    "accent": "#70C7B5",
    "accent_soft": "#24473F",
    "warning": "#F3C48A",
    "error": "#F3A5AE",
}


def wait_ready(root: tk.Tk, model: DeckAnalysisViewModel) -> None:
    deadline = time.monotonic() + 10
    while model.state == State.LOADING:
        assert time.monotonic() < deadline
        root.update()
        time.sleep(0.02)
    root.update()


def labels(widget: tk.Misc) -> list[str]:
    found: list[str] = []
    for child in widget.winfo_children():
        if child.winfo_class() == "TLabel":
            found.append(str(child.cget("text")))
        found += labels(child)
    return found


def test_tab_renders_report_and_simulates_a_swap() -> None:
    root = tk.Tk()
    root.geometry("1400x900")
    applied: list[tuple[list[str], list[str]]] = []
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), FakeCombos()))
    try:
        tab = DeckAnalysisTab(
            root,
            dict(PALETTE),
            model=model,
            deck_lines=lines,
            is_dark=lambda: True,
            on_apply=lambda removed, added: applied.append((removed, added)),
        )
        tab.pack(fill="both", expand=True)
        tab.activate()
        wait_ready(root, model)
        assert model.state == State.READY
        texts = labels(tab)
        assert "✔ Légal" in texts
        assert "4 – High-Power" in texts
        bracket_tile = tab.kpis.winfo_children()[1]
        bracket_tile.event_generate("<Enter>")
        root.update()
        tooltip = tab._tooltip  # pyright: ignore[reportPrivateUsage] -- the hover popup
        assert tooltip is not None
        explanation = " ".join(
            str(widget.cget("text")) for widget in tooltip.winfo_children()
        )
        assert "Règles officielles : bracket 4 au minimum" in explanation
        assert "Allure" in explanation
        tooltip.destroy()
        tab._tooltip = None  # pyright: ignore[reportPrivateUsage] -- reset after the check
        assert tab.curve_chart.find_all() and tab.roles_chart.find_all()
        assert tab.combo_table.get_children()
        assert tab.card_table.get_children()

        swaps = tab.swap_table.get_children()
        assert swaps
        first = swaps[0]
        tab.swap_table.focus(first)
        tab._swap_toggled()  # pyright: ignore[reportPrivateUsage] -- drives the check toggle
        assert model.simulated == {int(first)}
        assert tab.swap_table.set(first, "check") == "☑"
        assert "simulation de 1 échange(s)" in tab.status.get()

        table = tab.swap_table
        assert str(table.cget("selectmode")) == "extended"
        tab._simulate_all(False)  # pyright: ignore[reportPrivateUsage] -- clears the swaps
        assert table.set(first, "check") == "☐"
        table.selection_set((first,))
        tab._simulate_selection()  # pyright: ignore[reportPrivateUsage] -- drives the button
        assert model.simulated == {int(first)}
        assert table.set(first, "check") == "☑"
        assert table.selection() == (first,)

        tab._copy_final_list()  # pyright: ignore[reportPrivateUsage] -- drives the button
        assert root.clipboard_get().startswith("// Commander")
        assert "Elvish Mystic" in root.clipboard_get()
        assert any("après modifications" in text for text in labels(tab))
        assert any(
            "Autorisé" in str(tab.combo_table.set(row, "bracket"))
            or "2 cartes" in str(tab.combo_table.set(row, "bracket"))
            for row in tab.combo_table.get_children()
        )

        tab._apply()  # pyright: ignore[reportPrivateUsage] -- drives the apply button handler
        assert applied and applied[0][1] == ["Elvish Mystic"]

        tab.bracket_choice.set("3 – Clash")
        tab._bracket_changed()  # pyright: ignore[reportPrivateUsage] -- drives the bracket box
        assert model.target_bracket == 3
        assert any("dépassé" in text for text in labels(tab))
    finally:
        root.destroy()


def test_role_click_filters_the_card_list() -> None:
    root = tk.Tk()
    root.geometry("1400x900")
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), FakeCombos()))
    try:
        tab = DeckAnalysisTab(
            root, dict(PALETTE), model=model, deck_lines=lines, is_dark=lambda: False
        )
        tab.pack(fill="both", expand=True)
        tab.activate()
        wait_ready(root, model)
        everything = len(tab.card_table.get_children())
        tab.role_choice.set("Terrains")
        tab._clear_filters()  # pyright: ignore[reportPrivateUsage] -- resets every filter
        assert len(tab.card_table.get_children()) == everything
        assert tab.filter_text.get() == "100 cartes"
        tab.search.set("filler 1")
        assert 0 < len(tab.card_table.get_children()) < everything
        assert tab.filter_text.get().startswith("Filtre actif : « filler 1 »")
        assert tab.filter_text.get().endswith("sur 100")
    finally:
        root.destroy()


def hover_row(
    root: tk.Tk, tab: DeckAnalysisTab, table: ttk.Treeview, item: str
) -> tk.Toplevel:
    """Move the pointer over a row and wait for the preview popup."""
    table.see(item)
    root.update()
    box = table.bbox(item, "#1")
    assert isinstance(box, tuple)
    x, y, _width, height = box
    table.event_generate(
        "<Motion>",
        x=x + 4,
        y=y + height // 2,
        rootx=table.winfo_rootx() + x + 4,
        rooty=table.winfo_rooty() + y + height // 2,
    )
    deadline = time.monotonic() + 5
    while (popup := tab._preview) is None:  # pyright: ignore[reportPrivateUsage] -- waits for the popup
        assert time.monotonic() < deadline
        root.update()
        time.sleep(0.02)
    return popup


def test_hovering_a_card_shows_its_picture(tmp_path: Path) -> None:
    picture = tmp_path / "card.png"
    Image.new("RGB", (40, 56), "blue").save(picture)
    root = tk.Tk()
    root.geometry("1400x900")
    images = FakeImages(picture)
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), FakeCombos(), images))
    try:
        tab = DeckAnalysisTab(
            root, dict(PALETTE), model=model, deck_lines=lines, is_dark=lambda: True
        )
        tab.pack(fill="both", expand=True)
        tab.activate()
        wait_ready(root, model)
        table = tab.card_table
        first = table.get_children()[0]
        popup = hover_row(root, tab, table, first)
        assert images.asked == [str(table.set(first, "card")).removesuffix(" ★")]
        assert len(popup.winfo_children()) == 1
        table.event_generate("<Leave>")
        root.update()
        assert tab._preview is None  # pyright: ignore[reportPrivateUsage] -- hidden on leave

        combos = tab.combo_table
        popup = hover_row(root, tab, combos, combos.get_children()[0])
        assert images.asked[-2:] == ["Filler 1", "Filler 2"]
        assert len(popup.winfo_children()) == 2
    finally:
        root.destroy()
