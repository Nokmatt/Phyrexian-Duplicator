"""State of the « Analyser » tab: loading, report, target bracket and swaps.

Network work runs on an executor; the view polls :meth:`poll` from its own
thread and reads the state. Changing the target bracket or the simulated swaps
recomputes the report locally, without any request.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import cast

from ..core.deck_analysis.analysis import AnalysisReport, analyze, combos_after
from ..core.deck_analysis.models import Deck, DeckEntry, OracleCard
from ..core.deck_analysis.ports import (
    CardImageSource,
    CardQuery,
    ComboReport,
    ComboSource,
    CommanderStats,
    CommanderStatsSource,
    OracleRepository,
)
from ..core.deck_analysis.recommendations import Swap
from ..infra.json_http import SourceUnavailable

COMMANDER_BOARDS = {"commander", "commanders"}
COMPANION_BOARDS = {"companion", "companions"}
MAX_CANDIDATES = 150
ANALYSIS_STEPS = 5


@dataclass(frozen=True, slots=True)
class DeckLine:
    """One line of the prepared deck."""

    name: str
    quantity: int
    board: str = "mainboard"
    scryfall_id: str | None = None
    label: str = ""
    """The name the prepared deck shows (it may be localized)."""


def _scryfall_id(item: Mapping[str, object]) -> str | None:
    """The Scryfall id of the selected printing, or of any Scryfall candidate."""
    selected = item.get("selected")
    raw = item.get("candidates")
    pool: list[object] = [
        selected,
        *(cast(list[object], raw) if isinstance(raw, list) else []),
    ]
    for value in pool:
        if isinstance(value, dict):
            printing = cast(dict[str, object], value)
            card_id = printing.get("id")
            if printing.get("scryfall_uri") and isinstance(card_id, str):
                return card_id
    return None


def _english_name(item: Mapping[str, object], fallback: str) -> str:
    selected = item.get("selected")
    if isinstance(selected, dict):
        printing = cast(dict[str, object], selected)
        for key in ("oracleName", "name"):
            name = printing.get(key)
            if (
                isinstance(name, str)
                and name
                and (key == "oracleName" or printing.get("scryfall_uri"))
            ):
                return name
    return fallback


def deck_lines(items: Iterable[Mapping[str, object]]) -> list[DeckLine]:
    """Deck lines from the prepared card items of the legacy window."""
    lines: list[DeckLine] = []
    for item in items:
        name, quantity = item.get("name"), item.get("quantity")
        if item.get("kind", "card") != "card" or not isinstance(name, str):
            continue
        if type(quantity) is not int or quantity <= 0:
            continue
        board = str(item.get("board") or "mainboard").casefold()
        english = _english_name(item, name)
        lines.append(DeckLine(english, quantity, board, _scryfall_id(item), name))
    return lines


class State(StrEnum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class AnalysisInputs:
    deck: Deck
    stats: CommanderStats | None
    combos: ComboReport | None
    candidates: dict[str, OracleCard]
    notices: tuple[str, ...]
    origins: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    """Prepared-deck name of each card, keyed by its casefolded Oracle name."""


@dataclass(slots=True)
class Services:
    oracle: OracleRepository
    stats: CommanderStatsSource
    combos: ComboSource
    images: CardImageSource | None = None


def build_deck(lines: Sequence[DeckLine], found: Mapping[str, OracleCard]) -> Deck:
    groups: dict[str, list[DeckEntry]] = {"commander": [], "companion": [], "main": []}
    unresolved: list[str] = []
    for line in lines:
        card = found.get(line.name.casefold())
        if card is None:
            unresolved.append(line.name)
            continue
        group = (
            "commander"
            if line.board in COMMANDER_BOARDS
            else "companion"
            if line.board in COMPANION_BOARDS
            else "main"
        )
        groups[group].append(DeckEntry(card=card, quantity=line.quantity))
    return Deck(
        commanders=tuple(groups["commander"]),
        main=tuple(groups["main"]),
        companions=tuple(groups["companion"]),
        unresolved=tuple(unresolved),
    )


def gather(
    services: Services, lines: Sequence[DeckLine], progress: list[str] | None = None
) -> AnalysisInputs:
    """Every outside datum the analysis needs; a failing source only adds a notice."""
    steps = progress if progress is not None else []
    notices: list[str] = []
    steps.append(f"Lecture des cartes du deck (Scryfall) · {len(lines)} entrées…")
    found = services.oracle.resolve(
        [CardQuery(line.name, line.scryfall_id) for line in lines]
    )
    deck = build_deck(lines, found)
    commanders = [entry.card.name for entry in deck.commanders]
    main = [entry.card.name for entry in deck.main]
    stats: CommanderStats | None = None
    combos: ComboReport | None = None
    candidates: dict[str, OracleCard] = {}
    steps.append("Statistiques du commandant et synergies (EDHREC)…")
    try:
        stats = services.stats.commander_stats(commanders)
        if stats is None and commanders:
            notices.append(
                "EDHREC ne connaît pas ce commandant : pas de suggestions d'ajout."
            )
    except SourceUnavailable as error:
        notices.append(str(error))
    steps.append("Recherche des combos (Commander Spellbook)…")
    try:
        combos = services.combos.find_combos(commanders, main)
    except SourceUnavailable as error:
        notices.append(str(error))
    if stats is not None:
        present = deck.names()
        ranked = sorted(
            (card for card in stats.cards if card.name.casefold() not in present),
            key=lambda card: card.synergy + card.inclusion,
            reverse=True,
        )[:MAX_CANDIDATES]
        steps.append(
            f"Lecture des cartes suggérées (Scryfall) · {len(ranked)} suggestions…"
        )
        try:
            candidates = services.oracle.resolve(
                [CardQuery(card.name) for card in ranked]
            )
        except SourceUnavailable as error:
            notices.append(str(error))
    else:
        steps.append("Suggestions : aucune statistique EDHREC disponible.")
    origins = {
        card.name.casefold(): line.label or line.name
        for line in lines
        if (card := found.get(line.name.casefold())) is not None
    }
    return AnalysisInputs(deck, stats, combos, candidates, tuple(notices), origins)


def load_analysis(
    services: Services,
    lines: Sequence[DeckLine],
    progress: list[str],
    budget: float | None,
) -> tuple[AnalysisInputs, AnalysisReport]:
    """Gather sources and compute the initial report entirely off the UI thread."""
    inputs = gather(services, lines, progress)
    progress.append("Calcul de la légalité, du mana, du bracket et des améliorations…")
    report = analyze(
        inputs.deck, stats=inputs.stats, combos=inputs.combos,
        candidates=inputs.candidates, target_bracket=3, budget=budget,
    )
    # The initial target follows the suggested bracket, as in later recomputes.
    if report.bracket.suggested != report.target_bracket:
        report = analyze(
            inputs.deck, stats=inputs.stats, combos=inputs.combos,
            candidates=inputs.candidates, target_bracket=report.bracket.suggested,
            budget=budget,
        )
    return inputs, report


@dataclass(slots=True)
class DeckAnalysisViewModel:
    services: Services
    executor: Executor = field(
        default_factory=lambda: ThreadPoolExecutor(1, "analysis")
    )
    state: State = State.IDLE
    error: str = ""
    progress: list[str] = field(default_factory=lambda: list[str]())
    inputs: AnalysisInputs | None = None
    base: AnalysisReport | None = None
    report: AnalysisReport | None = None
    target_bracket: int | None = None
    budget: float | None = None
    simulated: set[int] = field(default_factory=lambda: set[int]())
    _future: Future[tuple[AnalysisInputs, AnalysisReport]] | None = None
    _lines: tuple[DeckLine, ...] = ()
    image_executor: Executor = field(
        default_factory=lambda: ThreadPoolExecutor(2, "card-images")
    )
    _images: dict[str, Future[Path | None]] = field(
        default_factory=lambda: dict[str, Future[Path | None]]()
    )

    def start(self, lines: Sequence[DeckLine]) -> None:
        """Analyze the deck, unless the same deck is already analyzed or loading."""
        key = tuple(lines)
        if key == self._lines and self.state in {State.LOADING, State.READY}:
            return
        self._lines = key
        if self._future is not None:
            self._future.cancel()
        self.state, self.error = State.LOADING, ""
        self.progress = []
        if not lines:
            self.state, self.error = State.ERROR, "Préparez d'abord un deck à analyser."
            return
        self._future = self.executor.submit(
            load_analysis, self.services, key, self.progress, self.budget
        )

    def refresh(self) -> None:
        """Analyze the same deck again (the caches still answer for fresh data)."""
        lines, self._lines = self._lines, ()
        self.start(lines)

    def poll(self) -> bool:
        """Take a finished job into account; True when the state changed."""
        future = self._future
        if future is None or not future.done():
            return False
        self._future = None
        if future.cancelled():
            return False
        try:
            inputs, report = future.result()
        except Exception as error:  # noqa: BLE001 - any failure is shown, not raised in Tk
            self.state, self.error = State.ERROR, f"Analyse impossible : {error}"
            return True
        self.inputs = inputs
        self.simulated = set()
        self.target_bracket = report.target_bracket
        self.base = self.report = report
        self.state = State.READY
        return True

    def _recompute(self) -> None:
        inputs = self.inputs
        if inputs is None:
            return
        target = self.target_bracket or 3
        base = analyze(
            inputs.deck,
            stats=inputs.stats,
            combos=inputs.combos,
            candidates=inputs.candidates,
            target_bracket=target,
            budget=self.budget,
        )
        if self.target_bracket is None:
            self.target_bracket = base.bracket.suggested
            base = analyze(
                inputs.deck,
                stats=inputs.stats,
                combos=inputs.combos,
                candidates=inputs.candidates,
                target_bracket=self.target_bracket,
                budget=self.budget,
            )
        self.base = base
        self.simulated &= set(range(len(base.recommendations.swaps)))
        self._simulate()

    def _simulate(self) -> None:
        base, inputs = self.base, self.inputs
        if base is None or inputs is None:
            return
        if not self.simulated:
            self.report = base
            return
        swaps = [base.recommendations.swaps[i] for i in sorted(self.simulated)]
        removed = frozenset(swap.cut.card.name for swap in swaps if swap.cut)
        added = tuple(swap.add.card for swap in swaps if swap.add)
        deck = base.deck.with_swaps(removed, added)
        self.report = analyze(
            deck,
            stats=inputs.stats,
            combos=combos_after(deck, inputs.combos),
            candidates=inputs.candidates,
            target_bracket=base.target_bracket,
            budget=self.budget,
        )

    def set_target_bracket(self, bracket: int) -> None:
        if bracket != self.target_bracket and 1 <= bracket <= 5:
            self.target_bracket = bracket
            self.simulated = set()
            self._recompute()

    def set_budget(self, budget: float | None) -> None:
        if budget != self.budget:
            self.budget = budget
            self.simulated = set()
            self._recompute()

    def toggle_swap(self, index: int, enabled: bool) -> None:
        if enabled:
            self.simulated.add(index)
        else:
            self.simulated.discard(index)
        self._simulate()

    def simulate_all(self, enabled: bool) -> None:
        count = len(self.base.recommendations.swaps) if self.base else 0
        self.simulated = set(range(count)) if enabled else set()
        self._simulate()

    def simulate_only(self, indices: Iterable[int]) -> None:
        """Simulate exactly the given swaps, and no other."""
        self.simulated = set(indices) & set(range(len(self.swaps)))
        self._simulate()

    @property
    def swaps(self) -> tuple[Swap, ...]:
        return self.base.recommendations.swaps if self.base else ()

    @property
    def notices(self) -> tuple[str, ...]:
        return self.inputs.notices if self.inputs else ()

    def swap_text(self) -> str:
        """The selected swaps (or all) as a decklist diff to paste elsewhere."""
        chosen = [self.swaps[i] for i in sorted(self.simulated)] or list(self.swaps)
        lines = [f"- 1 {swap.cut.card.name}" for swap in chosen if swap.cut]
        lines += [f"+ 1 {swap.add.card.name}" for swap in chosen if swap.add]
        return "\n".join(lines)

    def chosen_changes(self) -> tuple[list[str], list[str]]:
        """Names to remove and to add for the simulated swaps."""
        chosen = [self.swaps[i] for i in sorted(self.simulated)]
        origins = self.inputs.origins if self.inputs else {}
        removed = [
            origins.get(swap.cut.card.name.casefold(), swap.cut.card.name)
            for swap in chosen
            if swap.cut
        ]
        return removed, [swap.add.card.name for swap in chosen if swap.add]

    def final_list_text(self) -> str:
        """The deck after the simulated swaps, as a decklist to paste or import."""
        report = self.report
        if report is None:
            return ""
        deck = report.deck
        sections = (
            ("Commander", deck.commanders),
            ("Companion", deck.companions),
            ("Deck", deck.main),
        )
        blocks = [
            "\n".join(
                [f"// {title}"]
                + [f"{entry.quantity} {entry.card.name}" for entry in entries]
            )
            for title, entries in sections
            if entries
        ]
        return "\n\n".join(blocks)

    def card_image(self, name: str) -> Path | None:
        """The preview picture of a card once loaded; the first call loads it.

        None while it loads (see :meth:`image_pending`), when the card has no
        picture or when there is no image source.
        """
        images = self.services.images
        if images is None:
            return None
        future = self._images.get(name)
        if future is None:
            future = self.image_executor.submit(images.preview, name)
            self._images[name] = future
        if not future.done():
            return None
        try:
            return future.result()
        except Exception:  # noqa: BLE001 - a missing picture only hides the preview
            del self._images[name]
            return None

    def image_pending(self, name: str) -> bool:
        future = self._images.get(name)
        return future is not None and not future.done()

    def close(self) -> None:
        if self._future is not None:
            self._future.cancel()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.image_executor.shutdown(wait=False, cancel_futures=True)
