"""The « Analyser » tab: a visual report of the prepared Commander deck.

The view only displays the state of ``DeckAnalysisViewModel``; the analysis
and every request run on the view model's worker thread.
"""

from __future__ import annotations

import time
import tkinter as tk
import webbrowser
from collections.abc import Callable, MutableMapping, Sequence
from tkinter import ttk
from typing import Literal

from analysis_charts import (
    BarRow,
    ChartCanvas,
    Series,
    columns,
    donut,
    gauge,
    horizontal_bars,
    lines,
    mana_colors,
    paired_bars,
    series_colors,
    stacked_columns,
)
from edition_picker import hover_preview_position, monitor_work_area
from src.app.core.deck_analysis.analysis import AnalysisReport, CardLine
from src.app.core.deck_analysis.legality import Severity
from src.app.core.deck_analysis.mana import CURVE_MAX, TURNS, TYPE_LABELS, TYPE_ORDER
from src.app.core.deck_analysis.models import COLOR_NAMES, COLORS
from src.app.core.deck_analysis.ports import Combo
from src.app.core.deck_analysis.power import BRACKET_NAMES, bracket_explanation
from src.app.core.deck_analysis.recommendations import Suggestion
from src.app.core.deck_analysis.roles import (
    GAME_CHANGER_LABELS,
    ROLE_LABELS,
    Role,
    game_changer_category,
)
from src.app.core.deck_analysis.weaknesses import DEFAULT_TARGETS, Level, Target
from src.app.viewmodels.deck_analysis_vm import (
    ANALYSIS_STEPS,
    DeckAnalysisViewModel,
    DeckLine,
    State,
)

POLL_MS = 150
PREVIEW_DELAY_MS = 120
PREVIEW_GAP = 6
ROLE_ROWS = (
    Role.LAND,
    Role.RAMP,
    Role.DRAW,
    Role.REMOVAL,
    Role.WIPE,
    Role.COUNTER,
    Role.TUTOR,
    Role.PROTECTION,
    Role.RECURSION,
    Role.WINCON,
)
LEVEL_ICONS = {Level.CRITICAL: "⛔", Level.WARNING: "⚠", Level.INFO: "ℹ"}
CREDITS = (
    "Données : Scryfall, EDHREC et Commander Spellbook (commanderspellbook.com). "
    "Règles : Comprehensive Rules du 7 août 2026 ; brackets du 14 décembre 2026."
)
ALL_ROLES = "Tous les rôles"


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _roles_text(roles: frozenset[Role]) -> str:
    return ", ".join(ROLE_LABELS[role] for role in sorted(roles)) or "—"


def _mv(value: float) -> str:
    return f"{value:g}"


def combo_bracket_text(combo: Combo, *, complete: bool) -> str:
    """Why a combo does or does not limit the bracket.

    Brackets 1 to 3 forbid only two-card combos; longer combos, or two cards
    with a prerequisite, are allowed in every bracket.
    """
    count = len(combo.cards)
    if combo.two_card:
        return "2 cartes : interdit en 1–3" + ("" if complete else " si complété")
    if combo.requirements:
        return f"Autorisé : {count} cartes + prérequis"
    return f"Autorisé : {count} cartes"


class DeckAnalysisTab(ttk.Frame):
    """Header, KPI band and scrolling report sections."""

    def __init__(
        self,
        parent: tk.Misc,
        palette: MutableMapping[str, str],
        *,
        model: DeckAnalysisViewModel,
        deck_lines: Callable[[], list[DeckLine]],
        is_dark: Callable[[], bool],
        on_apply: Callable[[list[str], list[str]], None] | None = None,
    ) -> None:
        super().__init__(parent, style="App.TFrame")
        self.palette = palette
        self.model = model
        self.deck_lines = deck_lines
        self.is_dark = is_dark
        self.on_apply = on_apply
        self._poll_job: str | None = None
        self._active_progress: list[str] | None = None
        self._analysis_started = 0.0
        self.progress_detail = tk.StringVar(value="")
        self.progress_caption = tk.StringVar(value="")
        self.card_filter: Callable[[CardLine], bool] | None = None
        self.filter_text = tk.StringVar(value="")
        self.filter_label = ""
        self.role_choice = tk.StringVar(value=ALL_ROLES)
        self.search = tk.StringVar(value="")
        self.status = tk.StringVar(value="Préparez un deck, puis ouvrez cet onglet.")
        self.notice = tk.StringVar(value="")
        self.bracket_choice = tk.StringVar(value="")
        self.budget = tk.StringVar(value="")
        self.charts: list[ChartCanvas] = []
        self._sort: dict[ttk.Treeview, tuple[str, bool]] = {}
        self._rows: dict[str, list[ttk.Frame]] = {}
        self._card_names: dict[
            ttk.Treeview, dict[tuple[str, str], tuple[str, ...]]
        ] = {}
        self._hover_names: tuple[str, ...] = ()
        self._hover_point = (0, 0)
        self._hover_job: str | None = None
        self._preview: tk.Toplevel | None = None
        self._tooltip: tk.Toplevel | None = None
        self._preview_images: list[tk.PhotoImage] = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self._build_header()
        self._build_body()
        self.apply_theme()

    # ----------------------------------------------------------------- layout
    def _build_header(self) -> None:
        header = ttk.Frame(self, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        ttk.Label(header, text="Analyse du deck", style="Heading.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(header, textvariable=self.status, style="Muted.TLabel").grid(
            row=0, column=1, sticky="w", padx=(12, 0)
        )
        controls = ttk.Frame(header, style="App.TFrame")
        controls.grid(row=0, column=2, sticky="e")
        ttk.Label(controls, text="Bracket visé", style="Muted.TLabel").pack(side="left")
        self.bracket_box = ttk.Combobox(
            controls,
            textvariable=self.bracket_choice,
            state="readonly",
            width=18,
            values=[f"{n} – {name}" for n, name in BRACKET_NAMES.items()],
        )
        self.bracket_box.pack(side="left", padx=(6, 12))
        self.bracket_box.bind("<<ComboboxSelected>>", self._bracket_changed)
        ttk.Label(controls, text="Prix max. par carte (€)", style="Muted.TLabel").pack(
            side="left"
        )
        budget = ttk.Entry(controls, textvariable=self.budget, width=7)
        budget.pack(side="left", padx=(6, 12))
        budget.bind("<Return>", self._budget_changed)
        budget.bind("<FocusOut>", self._budget_changed)
        self.analyze_button = ttk.Button(
            controls,
            text="Analyser à nouveau",
            style="Accent.TButton",
            command=self.reanalyze,
        )
        self.analyze_button.pack(side="left")
        self.loading_frame = ttk.Frame(header, style="App.TFrame")
        self.loading_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 2))
        self.loading_frame.columnconfigure(0, weight=1)
        self.analysis_progress = ttk.Progressbar(
            self.loading_frame,
            maximum=ANALYSIS_STEPS,
            mode="determinate",
            style="Accent.Horizontal.TProgressbar",
        )
        self.analysis_progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            self.loading_frame,
            textvariable=self.progress_caption,
            style="Muted.TLabel",
        ).grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.progress_label = ttk.Label(
            self.loading_frame,
            textvariable=self.progress_detail,
            style="Muted.TLabel",
            justify="left",
            wraplength=900,
        )
        self.progress_label.grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )
        self.loading_frame.bind(
            "<Configure>",
            lambda event: self.progress_label.configure(wraplength=max(1, event.width)),
        )
        self.loading_frame.grid_remove()
        self.notice_label = ttk.Label(
            self,
            textvariable=self.notice,
            style="Muted.TLabel",
            wraplength=900,
            justify="left",
        )
        self.notice_label.grid(row=1, column=0, sticky="ew", pady=(4, 2))

    def _build_body(self) -> None:
        host = ttk.Frame(self, style="App.TFrame")
        host.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        host.columnconfigure(0, weight=1)
        host.rowconfigure(0, weight=1)
        self.scroll_canvas = tk.Canvas(host, highlightthickness=0, borderwidth=0)
        self.scroll_canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(host, orient="vertical", command=self._scroll_y)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.scroll_canvas.configure(yscrollcommand=scrollbar.set)
        self.body = ttk.Frame(self.scroll_canvas, style="App.TFrame")
        window = self.scroll_canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind(
            "<Configure>",
            lambda _e: self.scroll_canvas.configure(
                scrollregion=self.scroll_canvas.bbox("all")
            ),
        )
        self.scroll_canvas.bind(
            "<Configure>",
            lambda e: self.scroll_canvas.itemconfigure(window, width=e.width),
        )
        # The window's own tag sees the wheel over every child; the handler
        # only acts while the pointer is over this tab's scrolling area.
        self.winfo_toplevel().bind("<MouseWheel>", self._wheel, add="+")
        self.body.columnconfigure(0, weight=1, uniform="column")
        self.body.columnconfigure(1, weight=1, uniform="column")

        self.kpis = ttk.Frame(self.body, style="App.TFrame")
        self.kpis.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.curve_chart = self._chart_section(
            "Courbe de mana",
            1,
            0,
            240,
            "Cartes non-terrain par valeur de mana. "
            "Cliquez une colonne pour filtrer la liste.",
        )
        colors = self._section("Couleurs : symboles demandés et sources", 1, 1)
        colors.columnconfigure(0, weight=2)
        colors.columnconfigure(1, weight=3)
        self.donut_chart = self._chart(colors, 220, row=1, column=0)
        self.pips_chart = self._chart(colors, 220, row=1, column=1)
        self.roles_chart = self._chart_section(
            "Rôles et cibles",
            2,
            0,
            300,
            "La bande claire montre la cible. Cliquez un rôle pour filtrer la liste.",
        )
        power = self._section("Puissance et bracket", 2, 1)
        power.columnconfigure(0, weight=1)
        power.columnconfigure(1, weight=2)
        self.power_chart = self._chart(power, 200, row=1, column=0, columnspan=2)
        self.bracket_text = ttk.Label(
            power, style="Surface.TLabel", justify="left", wraplength=620
        )
        self.bracket_text.grid(row=2, column=0, columnspan=2, sticky="nw", pady=(8, 0))
        self.odds_chart = self._chart_section(
            "Probabilités de tirage",
            3,
            0,
            230,
            "Chances d'avoir un terrain par tour jusqu'au tour T, et au moins "
            "une source de chaque couleur (99 cartes, 7 en main, une pioche "
            "par tour).",
        )
        self.hand_chart = self._chart_section(
            "Terrains en main de départ",
            3,
            1,
            230,
            "Probabilité d'avoir 0 à 7 terrains dans 7 cartes ; "
            "2 à 5 sont mis en avant.",
        )
        self.legality_box = self._section("Légalité (règles 903)", 4, 0)
        self.weakness_box = self._section("Faiblesses", 4, 1)
        combos = self._section("Combos (Commander Spellbook)", 5, 0, columnspan=2)
        self.combo_table = self._table(
            combos,
            (
                ("status", "Statut", 130),
                ("cards", "Cartes", 380),
                ("result", "Résultat", 300),
                ("bracket", "Bracket", 210),
            ),
            height=6,
        )
        self.combo_table.bind("<Double-1>", self._open_combo)
        self.combo_links: dict[str, str] = {}
        self._build_improvements()
        self._build_cards()
        ttk.Label(self.body, text=CREDITS, style="Muted.TLabel", wraplength=900).grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(4, 8)
        )

    def _build_improvements(self) -> None:
        box = self._section("Améliorations proposées", 6, 0, columnspan=2)
        ttk.Label(
            box,
            style="SurfaceMuted.TLabel",
            wraplength=900,
            justify="left",
            text="Cochez un échange (clic dans la colonne « Simuler », ou Espace) "
            "pour simuler son effet sur toutes les mesures. Sélectionnez plusieurs "
            "lignes avec Ctrl ou Maj, puis « Simuler la sélection » pour ne simuler "
            "qu'elles. Les retraits imposés par les règles ou le bracket visé "
            "passent en premier. Survolez une carte pour voir son image.",
        ).grid(row=1, column=0, columnspan=2, sticky="w")
        actions = ttk.Frame(box, style="Surface.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 4))
        ttk.Button(
            actions,
            text="Tout simuler",
            style="Quiet.TButton",
            command=lambda: self._simulate_all(True),
        ).pack(side="left")
        ttk.Button(
            actions,
            text="Ne rien simuler",
            style="Quiet.TButton",
            command=lambda: self._simulate_all(False),
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            actions,
            text="Simuler la sélection",
            style="Quiet.TButton",
            command=self._simulate_selection,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            actions,
            text="Copier les échanges",
            style="Quiet.TButton",
            command=self._copy_swaps,
        ).pack(side="left", padx=(6, 0))
        if self.on_apply is not None:
            self.apply_button = ttk.Button(
                actions,
                text="Appliquer au deck préparé",
                style="Accent.TButton",
                command=self._apply,
            )
            self.apply_button.pack(side="left", padx=(12, 0))
        self.simulation_label = ttk.Label(actions, style="SurfaceMuted.TLabel")
        self.simulation_label.pack(side="left", padx=(12, 0))
        self.swap_table = self._table(
            box,
            (
                ("check", "Simuler", 70),
                ("cut", "Retirer", 200),
                ("cut_why", "Pourquoi", 300),
                ("add", "Ajouter", 200),
                ("add_why", "Pourquoi", 300),
            ),
            height=8,
            row=3,
            selectmode="extended",
        )
        self.swap_table.bind("<ButtonRelease-1>", self._swap_clicked)
        self.swap_table.bind("<Double-1>", self._swap_toggled)
        self.swap_table.bind("<space>", self._swap_toggled)
        ttk.Label(box, text="À retirer", style="SectionTitle.TLabel").grid(
            row=4, column=0, sticky="w", pady=(10, 2)
        )
        ttk.Label(box, text="À ajouter", style="SectionTitle.TLabel").grid(
            row=4, column=1, sticky="w", pady=(10, 2), padx=(8, 0)
        )
        cut_columns = (
            ("card", "Carte", 170),
            ("mv", "MV", 40),
            ("roles", "Rôles", 140),
            ("inclusion", "Inclusion", 70),
            ("synergy", "Synergie", 70),
            ("why", "Motif", 260),
        )
        self.cut_table = self._table(
            box, cut_columns, height=8, row=5, column=0, columnspan=1
        )
        self.add_table = self._table(
            box,
            (*cut_columns[:5], ("price", "Prix", 60), ("why", "Motif", 220)),
            height=8,
            row=5,
            column=1,
            columnspan=1,
        )

    def _build_cards(self) -> None:
        box = self._section(
            "Liste des cartes finale après modifications", 7, 0, columnspan=2
        )
        bar = ttk.Frame(box, style="Surface.TFrame")
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        roles = ttk.Combobox(
            bar,
            textvariable=self.role_choice,
            state="readonly",
            width=24,
            values=[ALL_ROLES, *(ROLE_LABELS[r] for r in Role)],
        )
        roles.pack(side="left")
        roles.bind("<<ComboboxSelected>>", lambda _e: self._set_filter(None, ""))
        entry = ttk.Entry(bar, textvariable=self.search, width=28)
        entry.pack(side="left", padx=(8, 0))
        self.search.trace_add("write", self._search_changed)
        self.filter_status = ttk.Label(
            bar, textvariable=self.filter_text, style="SurfaceMuted.TLabel"
        )
        self.filter_status.pack(side="left", padx=(8, 0))
        ttk.Button(
            bar,
            text="Effacer le filtre",
            style="Quiet.TButton",
            command=self._clear_filters,
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            bar,
            text="Copier la liste finale",
            style="Quiet.TButton",
            command=self._copy_final_list,
        ).pack(side="left", padx=(8, 0))
        self.card_table = self._table(
            box,
            (
                ("card", "Carte", 220),
                ("qty", "Qté", 40),
                ("type", "Type", 110),
                ("mv", "MV", 40),
                ("roles", "Rôles", 220),
                ("play", "Jouable à temps", 110),
                ("synergy", "Synergie", 80),
                ("inclusion", "Inclusion", 80),
                ("price", "Prix", 70),
            ),
            height=14,
            row=2,
        )

    def _section(
        self, title: str, row: int, column: int, *, columnspan: int = 1
    ) -> ttk.Frame:
        frame = ttk.Frame(self.body, padding=(12, 10), style="Section.TFrame")
        frame.grid(
            row=row,
            column=column,
            columnspan=columnspan,
            sticky="nsew",
            padx=(0 if column == 0 else 4, 0 if column + columnspan == 2 else 4),
            pady=4,
        )
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=title, style="SectionTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
        return frame

    def _chart(
        self,
        parent: tk.Misc,
        height: int,
        *,
        row: int,
        column: int = 0,
        columnspan: int = 1,
    ) -> ChartCanvas:
        chart = ChartCanvas(parent, self.palette, height=height)
        chart.grid(row=row, column=column, columnspan=columnspan, sticky="nsew")
        self.charts.append(chart)
        return chart

    def _chart_section(
        self, title: str, row: int, column: int, height: int, hint: str
    ) -> ChartCanvas:
        frame = self._section(title, row, column)
        chart = self._chart(frame, height, row=1, columnspan=2)
        ttk.Label(
            frame,
            text=hint,
            style="SurfaceMuted.TLabel",
            wraplength=420,
            justify="left",
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
        return chart

    def _table(
        self,
        parent: tk.Misc,
        spec: Sequence[tuple[str, str, int]],
        *,
        height: int,
        row: int = 1,
        column: int = 0,
        columnspan: int = 2,
        selectmode: Literal["browse", "extended"] = "browse",
    ) -> ttk.Treeview:
        frame = ttk.Frame(parent, style="Surface.TFrame")
        frame.grid(
            row=row,
            column=column,
            columnspan=columnspan,
            sticky="nsew",
            padx=(8 if column else 0, 0),
        )
        frame.columnconfigure(0, weight=1)
        table = ttk.Treeview(
            frame,
            columns=[key for key, _, _ in spec],
            show="headings",
            height=height,
            selectmode=selectmode,
        )
        for key, title, width in spec:
            table.heading(
                key, text=title, command=lambda k=key, t=table: self._sort_by(t, k)
            )
            table.column(key, width=width, minwidth=36, stretch=True, anchor="w")
        table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            frame,
            orient="vertical",
            command=lambda *args: table.tk.call(str(table), "yview", *args),
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        table.configure(yscrollcommand=scrollbar.set)
        self._card_names[table] = {}
        table.bind("<Motion>", lambda e, t=table: self._hover(t, e), add="+")
        table.bind("<Leave>", lambda _e: self._hover_off(), add="+")
        table.bind("<MouseWheel>", lambda _e: self._hover_off(), add="+")
        return table

    # ----------------------------------------------------------------- events
    def _scroll_y(self, *args: str) -> None:
        self.scroll_canvas.tk.call(str(self.scroll_canvas), "yview", *args)

    def _search_changed(self, *_args: object) -> None:
        self._fill_cards()

    def _wheel(self, event: tk.Event[tk.Misc]) -> None:
        canvas = self.scroll_canvas
        if not canvas.winfo_viewable() or isinstance(event.widget, ttk.Treeview):
            return
        x, y = event.x_root - canvas.winfo_rootx(), event.y_root - canvas.winfo_rooty()
        if 0 <= x < canvas.winfo_width() and 0 <= y < canvas.winfo_height():
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _sort_by(self, table: ttk.Treeview, key: str) -> None:
        previous, descending = self._sort.get(table, ("", False))
        descending = not descending if previous == key else False
        self._sort[table] = (key, descending)

        def value(item: str) -> tuple[int, float | str]:
            text = str(table.set(item, key)).rstrip("%€ ").replace(",", ".")
            try:
                return 0, float(text.lstrip("+"))
            except ValueError:
                return 1, text.casefold()

        items = sorted(table.get_children(""), key=value, reverse=descending)
        for index, item in enumerate(items):
            table.move(item, "", index)

    def _bracket_changed(self, _event: object = None) -> None:
        choice = self.bracket_choice.get()[:1]
        if choice.isdigit():
            self.model.set_target_bracket(int(choice))
            self.render()

    def _budget_changed(self, _event: object = None) -> None:
        text = self.budget.get().strip().replace(",", ".")
        try:
            value = float(text) if text else None
        except ValueError:
            self.budget.set("")
            value = None
        if value != self.model.budget and self.model.state == State.READY:
            self.model.set_budget(value)
            self.render()

    def _swap_clicked(self, event: tk.Event[tk.Misc]) -> None:
        table = self.swap_table
        if table.identify_column(event.x) == "#1" and table.identify_row(event.y):
            self._swap_toggled()

    def _swap_toggled(self, _event: object = None) -> None:
        item = self.swap_table.focus()
        if not item:
            return
        index = int(item)
        self.model.toggle_swap(index, index not in self.model.simulated)
        self._render_simulation(self.swap_table.selection(), item)

    def _render_simulation(self, selection: Sequence[str], focus: str) -> None:
        self.render(keep_tables=True)
        kept = [item for item in selection if self.swap_table.exists(item)]
        if kept:
            self.swap_table.selection_set(kept)
        if focus and self.swap_table.exists(focus):
            self.swap_table.focus(focus)

    def _simulate_selection(self) -> None:
        selection = self.swap_table.selection()
        if not selection:
            self.status.set("Sélectionnez d'abord des échanges dans le tableau.")
            return
        self.model.simulate_only(int(item) for item in selection)
        self._render_simulation(selection, self.swap_table.focus())

    def _simulate_all(self, enabled: bool) -> None:
        self.model.simulate_all(enabled)
        self.render(keep_tables=True)

    def _copy_swaps(self) -> None:
        text = self.model.swap_text()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status.set("Échanges copiés dans le presse-papiers.")

    def _copy_final_list(self) -> None:
        text = self.model.final_list_text()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status.set("Liste finale copiée dans le presse-papiers.")

    # ---------------------------------------------------------- card preview
    def _hover(self, table: ttk.Treeview, event: tk.Event[tk.Misc]) -> None:
        names = self._card_names.get(table, {})
        item = table.identify_row(event.y)
        column = table.identify_column(event.x)
        hovered = names.get((item, column)) or names.get((item, "")) or ()
        self._hover_point = (event.x_root, event.y_root)
        if hovered == self._hover_names:
            if self._preview is not None:
                self._place_preview()
            return
        self._hover_off()
        self._hover_names = hovered
        if hovered:
            self._hover_job = self.after(PREVIEW_DELAY_MS, self._show_preview)

    def _hover_off(self) -> None:
        self._hover_names = ()
        if self._hover_job is not None:
            self.after_cancel(self._hover_job)
            self._hover_job = None
        if self._preview is not None:
            self._preview.destroy()
            self._preview = None
        self._preview_images = []

    def _show_preview(self) -> None:
        """Show every hovered card side by side once all pictures are known."""
        self._hover_job = None
        names = self._hover_names
        for name in names:
            self.model.card_image(name)  # starts loading the missing pictures
        if any(self.model.image_pending(name) for name in names):
            self._hover_job = self.after(PREVIEW_DELAY_MS, self._show_preview)
            return
        paths = [self.model.card_image(name) for name in names]
        images: list[tk.PhotoImage] = []
        for path in paths:
            if path is None:
                continue
            try:
                images.append(tk.PhotoImage(master=self, file=str(path)))
            except tk.TclError:
                continue
        if not images:
            return
        x, y = self._hover_point
        left, top, right, bottom = monitor_work_area(self, (x, y))
        width = sum(image.width() for image in images) + PREVIEW_GAP * len(images)
        height = max(image.height() for image in images)
        factor = max(
            1,
            -(-width // max(1, right - left - 40)),
            -(-height // max(1, bottom - top - 20)),
        )
        if factor > 1:
            images = [image.subsample(factor, factor) for image in images]
        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.tk.call("wm", "attributes", str(popup), "-topmost", 1)
        popup.configure(background=self.palette["border"])
        for index, image in enumerate(images):
            tk.Label(popup, image=image, borderwidth=0).pack(
                side="left", padx=(1 if index == 0 else PREVIEW_GAP, 1), pady=1
            )
        self._preview, self._preview_images = popup, images
        self._place_preview()

    def _place_preview(self) -> None:
        popup = self._preview
        if popup is None:
            return
        popup.update_idletasks()
        x, y = self._hover_point
        size = (popup.winfo_reqwidth(), popup.winfo_reqheight())
        work = monitor_work_area(self, (x, y))
        left, top = hover_preview_position((x, y - size[1] // 2, 16, 1), size, work)
        popup.geometry(f"+{left}+{top}")

    def _apply(self) -> None:
        removed, added = self.model.chosen_changes()
        if not removed and not added:
            self.status.set("Cochez d'abord les échanges à appliquer.")
            return
        if self.on_apply is not None:
            self.on_apply(removed, added)

    def _open_combo(self, _event: object = None) -> None:
        url = self.combo_links.get(self.combo_table.focus())
        if url:
            webbrowser.open(url)

    def _set_filter(
        self, predicate: Callable[[CardLine], bool] | None, label: str
    ) -> None:
        self.card_filter = predicate
        self.filter_label = label
        self._fill_cards()

    def _clear_filters(self) -> None:
        self.role_choice.set(ALL_ROLES)
        self.search.set("")
        self._set_filter(None, "")

    # ------------------------------------------------------------ life cycle
    def activate(self) -> None:
        """Analyze the prepared deck when the tab is shown (once per deck)."""
        self.model.start(self.deck_lines())
        self._schedule_poll()
        self.render()

    def reanalyze(self) -> None:
        self.model.start(self.deck_lines())
        if self.model.state == State.READY:
            self.model.refresh()
        self._schedule_poll()
        self.render()

    def _schedule_poll(self) -> None:
        if self._poll_job is None and self.model.state == State.LOADING:
            self._poll_job = self.after(POLL_MS, self._poll)

    def _poll(self) -> None:
        self._poll_job = None
        if self.model.poll():
            self.render()
        elif self.model.state == State.LOADING:
            self._render_progress()
        self._schedule_poll()

    def destroy(self) -> None:
        self._hover_off()
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        self.model.close()
        super().destroy()

    def apply_theme(self) -> None:
        colors = self.palette
        style = ttk.Style(self)
        style.configure(
            "KpiValue.TLabel",
            background=colors["surface"],
            foreground=colors["text"],
            font=("Segoe UI Semibold", 16),
        )
        style.configure(
            "KpiGood.TLabel",
            background=colors["surface"],
            foreground=colors["accent"],
            font=("Segoe UI Semibold", 16),
        )
        style.configure(
            "KpiBad.TLabel",
            background=colors["surface"],
            foreground=colors["error"],
            font=("Segoe UI Semibold", 16),
        )
        style.configure(
            "FilterActive.TLabel",
            background=colors["surface"],
            foreground=colors["warning"],
        )
        style.configure(
            "Notice.TLabel",
            background=colors["background"],
            foreground=colors["warning"],
        )
        self.scroll_canvas.configure(background=colors["background"])
        self.notice_label.configure(style="Notice.TLabel")
        self.render()

    # -------------------------------------------------------------- rendering
    def _render_progress(self) -> None:
        """Advance only at real milestones; elapsed time stays live during requests."""
        if self._active_progress is not self.model.progress:
            self._active_progress = self.model.progress
            self._analysis_started = time.monotonic()
        # The worker appends messages; one snapshot keeps stage and label aligned.
        steps = tuple(self.model.progress)
        stage = min(max(1, len(steps)), ANALYSIS_STEPS)
        elapsed = max(0, int(time.monotonic() - self._analysis_started))
        minutes, seconds = divmod(elapsed, 60)
        self.status.set("Analyse du deck en cours…")
        self.progress_detail.set(steps[-1] if steps else "Préparation de l’analyse…")
        self.progress_caption.set(
            f"Étape {stage}/{ANALYSIS_STEPS} · {minutes} min {seconds:02} s"
        )
        self.analysis_progress.configure(value=stage - 1)
        self.loading_frame.grid()

    def render(self, *, keep_tables: bool = False) -> None:
        model = self.model
        if model.state == State.LOADING:
            self._render_progress()
            self.analyze_button.configure(state="disabled")
            return
        self.loading_frame.grid_remove()
        if model.state == State.READY:
            self.analysis_progress.configure(value=ANALYSIS_STEPS)
        self.analyze_button.configure(state="normal")
        if model.state == State.ERROR:
            self.status.set(model.error)
            return
        report = model.report
        if report is None:
            return
        base = model.base or report
        self.status.set(
            f"{report.deck.size} cartes analysées"
            + (
                f" · simulation de {len(model.simulated)} échange(s)"
                if model.simulated
                else ""
            )
        )
        self.notice.set("  ·  ".join(model.notices))
        self.bracket_choice.set(
            f"{base.target_bracket} – {BRACKET_NAMES[base.target_bracket]}"
        )
        self._render_kpis(report)
        self._render_charts(report)
        self._render_lists(report)
        self._render_combos(report)
        self._render_swaps(base)
        if not keep_tables:
            self._render_suggestions(base)
        self._fill_cards()

    def _kpi(
        self,
        column: int,
        title: str,
        value: str,
        detail: str,
        style: str = "KpiValue.TLabel",
        tooltip: str | None = None,
    ) -> None:
        tile = ttk.Frame(self.kpis, padding=(12, 8), style="Section.TFrame")
        tile.grid(
            row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 6, 0)
        )
        self.kpis.columnconfigure(column, weight=1, uniform="kpi")
        ttk.Label(tile, text=title, style="SurfaceMuted.TLabel").pack(anchor="w")
        ttk.Label(tile, text=value, style=style).pack(anchor="w")
        ttk.Label(
            tile,
            text=detail,
            style="SurfaceMuted.TLabel",
            wraplength=170,
            justify="left",
        ).pack(anchor="w")
        if tooltip:
            ttk.Label(
                tile, text="ⓘ Survolez pour le détail", style="SurfaceMuted.TLabel"
            ).pack(anchor="w")
            self._attach_tooltip(tile, tooltip)

    def _attach_tooltip(self, tile: tk.Misc, text: str) -> None:
        """Show ``text`` in a popup while the pointer is over ``tile``."""

        def inside() -> bool:
            widget = tile.winfo_containing(*tile.winfo_pointerxy())
            while widget is not None:
                if widget == tile:
                    return True
                widget = widget.master
            return False

        def show(_event: object = None) -> None:
            if self._tooltip is not None:
                return
            popup = tk.Toplevel(self)
            popup.overrideredirect(True)
            popup.tk.call("wm", "attributes", str(popup), "-topmost", 1)
            popup.configure(background=self.palette["border"])
            tk.Label(
                popup,
                text=text,
                justify="left",
                anchor="w",
                background=self.palette["surface"],
                foreground=self.palette["text"],
                padx=12,
                pady=10,
            ).pack(padx=1, pady=1)
            popup.update_idletasks()
            x, y = tile.winfo_pointerxy()
            size = (popup.winfo_reqwidth(), popup.winfo_reqheight())
            work = monitor_work_area(self, (x, y))
            left, top = hover_preview_position((x, y, 16, 16), size, work)
            popup.geometry(f"+{left}+{top}")
            self._tooltip = popup

        def hide(_event: object = None) -> None:
            if self._tooltip is not None and not inside():
                self._tooltip.destroy()
                self._tooltip = None

        for widget in (tile, *tile.winfo_children()):
            widget.bind("<Enter>", show, add="+")
            widget.bind("<Leave>", hide, add="+")

    def _render_kpis(self, report: AnalysisReport) -> None:
        for child in self.kpis.winfo_children():
            child.destroy()
        if self._tooltip is not None:
            self._tooltip.destroy()
            self._tooltip = None
        errors = sum(1 for issue in report.legality if issue.severity == Severity.ERROR)
        self._kpi(
            0,
            "Légalité",
            "✔ Légal" if report.legal else f"✖ {errors} problème(s)",
            "Commander, règles 903",
            "KpiGood.TLabel" if report.legal else "KpiBad.TLabel",
        )
        bracket = report.bracket
        fits = not report.target_violations
        pace = bracket.pace
        pace_text = (
            f" · allure {pace.points}/{pace.maximum}"
            + (
                f", joue comme un {pace.bracket}"
                if pace.bracket > bracket.bracket
                else ""
            )
            if pace
            else ""
        )
        self._kpi(
            1,
            "Bracket estimé",
            f"{bracket.suggested} – {bracket.suggested_name}",
            f"Règles : {bracket.bracket} minimum{pace_text}\n"
            f"Visé : {report.target_bracket} "
            + ("(respecté)" if fits else "(dépassé)"),
            "KpiValue.TLabel" if fits else "KpiBad.TLabel",
            tooltip=bracket_explanation(bracket),
        )
        tile = ttk.Frame(self.kpis, padding=(6, 4), style="Section.TFrame")
        tile.grid(row=0, column=2, sticky="nsew", padx=(6, 0))
        self.kpis.columnconfigure(2, weight=1, uniform="kpi")
        chart = ChartCanvas(tile, self.palette, height=96)
        chart.pack(fill="both", expand=True)
        chart.show(
            gauge(
                report.power.score,
                10,
                color=series_colors(self.is_dark())[0],
                caption="Puissance / 10",
            )
        )
        mana = report.mana
        self._kpi(3, "MV moyenne", f"{mana.average_mv:.2f}", "hors terrains")
        lands = mana.lands + mana.mdfc_lands
        self._kpi(
            4,
            "Terrains",
            f"{lands}",
            f"{mana.recommended_lands} recommandés (Karsten)"
            + (f", dont {mana.mdfc_lands} MDFC" if mana.mdfc_lands else ""),
        )
        combos = report.combos
        self._kpi(
            5,
            "Combos",
            f"{len(combos.included)}" if combos else "—",
            f"{len(combos.almost_included)} à une carte près"
            if combos
            else "Commander Spellbook indisponible",
        )
        self._kpi(
            6,
            "Prix estimé",
            f"{report.total_price:,.0f} €".replace(",", " "),
            "prix Scryfall (EUR, sinon USD)",
        )

    def _render_charts(self, report: AnalysisReport) -> None:
        dark = self.is_dark()
        palette = series_colors(dark)
        mana = mana_colors(dark)
        profile = report.mana
        labels = [str(i) for i in range(CURVE_MAX)] + [f"{CURVE_MAX}+"]
        series = [
            Series(TYPE_LABELS[kind], palette[i], profile.curve[kind])
            for i, kind in enumerate(TYPE_ORDER)
        ]
        stats = report.stats
        overlay = None
        if stats and stats.average_curve:
            overlay = [stats.average_curve.get(i, 0.0) for i in range(CURVE_MAX)]
            overlay.append(
                sum(v for k, v in stats.average_curve.items() if k >= CURVE_MAX)
            )

        def curve_click(index: int) -> None:
            label = labels[index]
            self._set_filter(
                lambda line: (
                    not line.card.is_land
                    and min(CURVE_MAX, int(line.card.cmc)) == index
                ),
                f"MV {label}",
            )

        self.curve_chart.show(
            stacked_columns(
                labels,
                series,
                overlay=overlay,
                overlay_name="Moyenne EDHREC",
                on_click=curve_click,
            )
        )
        identity = [c for c in COLORS if c in report.deck.identity]
        slices = [
            (f"{c} {COLOR_NAMES[c]}", mana[c], profile.pips.get(c, 0.0))
            for c in identity
        ]
        total = sum(profile.pips.values())
        self.donut_chart.show(donut(slices, center=f"{total:g}", caption="symboles"))
        self.pips_chart.show(
            paired_bars(
                [
                    (
                        f"{c} {COLOR_NAMES[c]}",
                        mana[c],
                        profile.pips.get(c, 0.0),
                        float(profile.sources.get(c, 0)),
                    )
                    for c in identity
                ],
                "Symboles demandés",
                "Sources de mana",
            )
        )
        self.roles_chart.show(horizontal_bars(self._role_rows(report)))
        self._render_power(report)
        odds = [
            Series(
                "Terrain à chaque tour",
                self.palette["text"],
                profile.land_drop_odds[:8],
            )
        ]
        odds += [
            Series(f"{c} {COLOR_NAMES[c]}", mana[c], profile.color_odds[c][:8])
            for c in identity
        ]
        self.odds_chart.show(lines([str(t) for t in TURNS[:8]], odds, x_title="Tour"))
        keep = [
            self.palette["accent"] if 2 <= k <= 5 else self.palette["muted"]
            for k in range(8)
        ]
        tips = [
            f"{k} terrain(s) : {p:.1%}" + (" — main gardable" if 2 <= k <= 5 else "")
            for k, p in enumerate(profile.opening_lands)
        ]
        self.hand_chart.show(
            columns(
                [str(k) for k in range(8)],
                profile.opening_lands,
                colors=keep,
                tips=tips,
            )
        )

    def _role_rows(self, report: AnalysisReport) -> list[BarRow]:
        rows: list[BarRow] = []
        recommended = report.mana.recommended_lands
        for role in ROLE_ROWS:
            count = report.roles[role]
            target = DEFAULT_TARGETS.get(role)
            if role == Role.LAND:
                count += report.mana.mdfc_lands
                target = Target(recommended - 1, recommended + 2)
            color = self.palette["accent"]
            state = "pas de cible"
            if target is not None:
                if count < target.minimum / 2:
                    color, state = self.palette["error"], "très en dessous de la cible"
                elif count < target.minimum:
                    color, state = self.palette["warning"], "en dessous de la cible"
                elif target.maximum is not None and count > target.maximum:
                    state = "au-dessus de la cible"
                else:
                    state = "dans la cible"
            bounds = ""
            if target is not None:
                bounds = (
                    f"{target.minimum}–{target.maximum}"
                    if target.maximum
                    else f"≥ {target.minimum}"
                )
            label = ROLE_LABELS[role]
            rows.append(
                BarRow(
                    label=label,
                    value=count,
                    color=color,
                    tip=f"{label} : {count} carte(s)\nCible {bounds or '—'} : {state}",
                    low=target.minimum if target else None,
                    high=target.maximum if target else None,
                    on_click=lambda r=role: self._filter_role(r),
                )
            )
        return rows

    def _filter_role(self, role: Role) -> None:
        self.role_choice.set(ROLE_LABELS[role])
        self._set_filter(None, "")

    def _render_power(self, report: AnalysisReport) -> None:
        contributions = report.power.contributions
        top = max(
            (
                9 * c.weight / sum(x.weight for x in contributions)
                for c in contributions
            ),
            default=1.0,
        )
        color = series_colors(self.is_dark())[0]
        self.power_chart.show(
            horizontal_bars(
                [
                    BarRow(
                        c.label,
                        c.points,
                        color,
                        f"{c.label} : +{c.points:.2f} point(s)\n{c.detail}\n"
                        f"Intensité {c.value:.0%}, poids {c.weight:g}",
                    )
                    for c in contributions
                ],
                maximum=top,
                value_format="+{:.2f}",
            )
        )
        bracket = report.bracket
        factors = bracket.factors
        lines_text = [
            f"Bracket estimé : {bracket.suggested} – {bracket.suggested_name}",
            f"Règles officielles : bracket {bracket.bracket} au minimum.",
        ]
        lines_text += [f"• {reason}" for reason in bracket.reasons]
        pace = bracket.pace
        if pace is not None:
            verdict = (
                f"le deck joue comme un bracket {pace.bracket}"
                if pace.bracket > bracket.bracket
                else "rien à ajouter aux règles"
            )
            lines_text.append(
                f"Allure : {pace.points}/{pace.maximum} points ({verdict} ; "
                "indication mesurée sur 450 decks Moxfield, fiable ~6 fois sur 10) :"
            )
            lines_text += [
                f"  {'✔' if item.points else '✗'} {item.label} : {item.detail}"
                for item in pace.criteria
            ]
        if factors.game_changers:
            lines_text.append(f"Game Changers ({len(factors.game_changers)}) :")
            lines_text += [
                f"  {name} — {GAME_CHANGER_LABELS.get(cat, cat)}"
                for name, cat in factors.game_changers
            ]
        else:
            lines_text.append("Aucun Game Changer.")
        lines_text.append(
            f"Tuteurs : {len(factors.tutors)} · Tours supplémentaires : "
            f"{len(factors.extra_turns)} · Combos à 2 cartes : "
            f"{factors.two_card_combos}"
        )
        if report.target_violations:
            lines_text.append(f"Hors du bracket {report.target_bracket} visé :")
            lines_text += [f"• {reason}" for reason in report.target_violations]
        self.bracket_text.configure(text="\n".join(lines_text))

    def _row(
        self,
        parent: ttk.Frame,
        row: int,
        icon: str,
        title: str,
        detail: str,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        frame = ttk.Frame(parent, style="Surface.TFrame")
        self._rows.setdefault(str(parent), []).append(frame)
        frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=2)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text=icon, style="Surface.TLabel", width=2).grid(
            row=0, column=0, sticky="nw"
        )
        head = ttk.Label(
            frame, text=title, style="Surface.TLabel", wraplength=480, justify="left"
        )
        head.grid(row=0, column=1, sticky="w")
        ttk.Label(
            frame,
            text=detail,
            style="SurfaceMuted.TLabel",
            wraplength=480,
            justify="left",
        ).grid(row=1, column=1, sticky="w")
        if on_click is not None:
            for widget in (frame, head):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e: on_click())

    def _clear(self, box: ttk.Frame) -> None:
        for frame in self._rows.pop(str(box), []):
            frame.destroy()

    def _render_lists(self, report: AnalysisReport) -> None:
        self._clear(self.legality_box)
        if not report.legality:
            self._row(
                self.legality_box,
                1,
                "✔",
                "Deck légal en Commander",
                "100 cartes, singleton, identité couleur et liste de bannissement "
                "respectées.",
            )
        for index, issue in enumerate(report.legality, start=1):
            card = issue.card
            self._row(
                self.legality_box,
                index,
                "✖" if issue.severity == Severity.ERROR else "⚠",
                f"{issue.rule} · {card}" if card else issue.rule,
                issue.message,
                (
                    lambda name=card: self._set_filter(
                        lambda line: line.card.name == name, name
                    )
                )
                if card and "+" not in card
                else None,
            )
        self._clear(self.weakness_box)
        if not report.weaknesses:
            self._row(
                self.weakness_box,
                1,
                "✔",
                "Aucune faiblesse détectée",
                "Les rôles et la base de mana sont dans les cibles.",
            )
        for index, weakness in enumerate(report.weaknesses, start=1):
            role = weakness.role
            self._row(
                self.weakness_box,
                index,
                LEVEL_ICONS[weakness.level],
                weakness.title,
                weakness.detail,
                (lambda r=role: self._filter_role(r)) if role else None,
            )

    def _render_combos(self, report: AnalysisReport) -> None:
        table = self.combo_table
        table.delete(*table.get_children())
        self.combo_links.clear()
        names = self._card_names[table]
        names.clear()
        combos = report.combos
        if combos is None:
            return
        rows = [("Inclus", combo) for combo in combos.included]
        rows += [
            ("Manque : " + ", ".join(combo.missing), combo)
            for combo in combos.almost_included[:40]
        ]
        for index, (status, combo) in enumerate(rows):
            allowed = combo_bracket_text(combo, complete=status == "Inclus")
            item = table.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    status,
                    " + ".join(combo.cards),
                    ", ".join(combo.results[:3]),
                    allowed,
                ),
            )
            self.combo_links[item] = combo.url
            names[(item, "")] = combo.cards

    def _render_swaps(self, base: AnalysisReport) -> None:
        table = self.swap_table
        table.delete(*table.get_children())
        names = self._card_names[table]
        names.clear()
        for index, swap in enumerate(base.recommendations.swaps):
            cut, add = swap.cut, swap.add
            if cut:
                names[(str(index), "#2")] = (cut.card.name,)
            if add:
                names[(str(index), "#4")] = (add.card.name,)
            mark = "☑" if index in self.model.simulated else "☐"
            table.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    mark,
                    f"{cut.card.name} ({_mv(cut.card.cmc)})" if cut else "—",
                    cut.reasons[0] if cut else "Ajout pour atteindre 100 cartes",
                    f"{add.card.name} ({_mv(add.card.cmc)})" if add else "—",
                    " · ".join(add.reasons) if add else "Retrait sans remplacement",
                ),
            )
        count = len(self.model.simulated)
        self.simulation_label.configure(
            text=f"{count} échange(s) simulé(s)" if count else "Aucune simulation"
        )

    def _suggestion_values(self, item: Suggestion, *, price: bool) -> tuple[str, ...]:
        values = (
            item.card.name,
            _mv(item.card.cmc),
            _roles_text(item.roles),
            _percent(item.inclusion),
            "—" if item.synergy is None else f"{item.synergy:+.0%}",
        )
        cost = item.card.price
        extra = (("—" if cost is None else f"{cost:.2f} €"),) if price else ()
        return (*values, *extra, " · ".join(item.reasons))

    def _render_suggestions(self, base: AnalysisReport) -> None:
        for table, items, price in (
            (self.cut_table, base.recommendations.cuts, False),
            (self.add_table, base.recommendations.adds, True),
        ):
            table.delete(*table.get_children())
            names = self._card_names[table]
            names.clear()
            for index, item in enumerate(items):
                names[(str(index), "")] = (item.card.name,)
                table.insert(
                    "",
                    "end",
                    iid=str(index),
                    values=self._suggestion_values(item, price=price),
                )

    def _fill_cards(self) -> None:
        report = self.model.report
        table = self.card_table
        table.delete(*table.get_children())
        names = self._card_names[table]
        names.clear()
        if report is None:
            return
        role_label = self.role_choice.get()
        role = next((r for r in Role if ROLE_LABELS[r] == role_label), None)
        needle = self.search.get().strip().casefold()
        active = [
            text
            for text in (
                self.filter_label,
                role_label if role is not None else "",
                f"« {self.search.get().strip()} »" if needle else "",
            )
            if text
        ]
        total = sum(line.quantity for line in report.lines)
        shown = 0
        for index, line in enumerate(self._sorted_lines(report.lines)):
            if role is not None and role not in line.roles:
                continue
            if needle and needle not in line.card.name.casefold():
                continue
            if self.card_filter is not None and not self.card_filter(line):
                continue
            card = line.card
            shown += line.quantity
            names[(str(index), "")] = (card.name,)
            category = game_changer_category(card)
            name = (
                card.name
                + (" ★" if line.commander else "")
                + (" (GC)" if category else "")
            )
            table.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    name,
                    line.quantity,
                    TYPE_LABELS.get(card.primary_type, card.primary_type),
                    _mv(card.cmc),
                    _roles_text(line.roles),
                    "—" if card.is_land else f"{line.playability:.0%}",
                    "—" if line.synergy is None else f"{line.synergy:+.0%}",
                    _percent(line.inclusion),
                    "—" if card.price is None else f"{card.price:.2f} €",
                ),
            )
        if active:
            self.filter_text.set(
                f"Filtre actif : {' · '.join(active)} — {shown} cartes sur {total}"
            )
            self.filter_status.configure(style="FilterActive.TLabel")
        else:
            self.filter_text.set(f"{total} cartes")
            self.filter_status.configure(style="SurfaceMuted.TLabel")

    @staticmethod
    def _sorted_lines(lines_: Sequence[CardLine]) -> list[CardLine]:
        return sorted(
            lines_,
            key=lambda line: (
                not line.commander,
                line.card.is_land,
                line.card.cmc,
                line.card.name,
            ),
        )
