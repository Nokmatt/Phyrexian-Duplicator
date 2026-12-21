"""Real analysis milestones remain visible while sources or calculation wait."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from app.core.deck_analysis.analysis import AnalysisReport
from app.core.deck_analysis.models import Deck, OracleCard
from app.core.deck_analysis.ports import CardQuery, ComboReport, CommanderStats
from app.infra.json_http import SourceUnavailable
from app.viewmodels import deck_analysis_vm as vm
from app.viewmodels.deck_analysis_vm import (
    ANALYSIS_STEPS,
    DeckAnalysisViewModel,
    Services,
    State,
    load_analysis,
)
from deck_analysis_tab import DeckAnalysisTab
from tests.test_deck_analysis_sources import (
    Combos,
    FakeOracle,
    FakeStats,
    lines,
    oracle,
)
from tests.test_deck_analysis_tab import PALETTE, wait_ready


class Gate:
    """Block a worker until the test has inspected the live UI, without sleeps."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def wait(self) -> None:
        self.entered.set()
        assert self.release.wait(10), "The test did not release the analysis worker"


def until(root: tk.Tk, ready: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not ready():
        assert time.monotonic() < deadline, "Analysis feedback did not update"
        root.update()
        time.sleep(0.01)
    root.update()


def test_progress_follows_all_sources_and_calculation_without_blocking_tk() -> None:
    gates = [Gate() for _ in range(ANALYSIS_STEPS)]
    backend = oracle()
    main_thread = threading.get_ident()

    class WaitingOracle(FakeOracle):
        calls = 0

        def resolve(self, queries: Sequence[CardQuery]) -> dict[str, OracleCard]:
            gates[0 if self.calls % 2 == 0 else 3].wait()
            self.calls += 1
            return super().resolve(queries)

    class WaitingStats(FakeStats):
        def commander_stats(self, commanders: Sequence[str]) -> CommanderStats | None:
            gates[1].wait()
            return super().commander_stats(commanders)

    class WaitingCombos(Combos):
        def find_combos(
            self, commanders: Sequence[str], main: Sequence[str],
        ) -> ComboReport | None:
            gates[2].wait()
            return super().find_combos(commanders, main)

    actual_analyze = vm.analyze

    def calculate(deck: Deck, **options: object) -> AnalysisReport:
        assert threading.get_ident() != main_thread
        gates[4].wait()
        # Forward the original typed keyword arguments through a mock side effect.
        return actual_analyze(deck, **options)  # pyright: ignore[reportArgumentType] -- options originate unchanged from analyze's typed call sites

    model = DeckAnalysisViewModel(Services(
        WaitingOracle(tuple(backend.cards.values())), WaitingStats(), WaitingCombos(),
    ))
    root = tk.Tk()
    root.geometry("1400x900")
    stages = ("cartes du deck", "EDHREC", "Spellbook", "suggestions", "Calcul")
    with patch.object(vm, "analyze", side_effect=calculate):
        try:
            tab = DeckAnalysisTab(
                root, dict(PALETTE), model=model, deck_lines=lines,
                is_dark=lambda: True,
            )
            tab.pack(fill="both", expand=True)
            tab.activate()
            for index, (gate, text) in enumerate(zip(gates, stages, strict=True)):
                until(root, gate.entered.is_set)
                until(root, lambda expected=text: expected in tab.progress_detail.get())
                assert model.state == State.LOADING
                assert tab.loading_frame.winfo_ismapped()
                assert f"Étape {index + 1}/5" in tab.progress_caption.get()
                assert float(tab.analysis_progress.cget("value")) == index
                assert str(tab.analyze_button.cget("state")) == "disabled"
                # A timer still runs while the worker is blocked in this phase.
                serviced: list[bool] = []
                root.after(0, serviced.append, True)
                until(root, lambda seen=serviced: bool(seen))
                gate.release.set()
            wait_ready(root, model)
            assert model.state == State.READY
            assert model.report is not None and model.report.deck.size == 100
            assert not tab.loading_frame.winfo_ismapped()
            assert float(tab.analysis_progress.cget("value")) == ANALYSIS_STEPS
            assert str(tab.analyze_button.cget("state")) == "normal"
            # Reanalyzing creates a fresh progress stream and starts at the top.
            for gate in gates:
                gate.entered.clear()
                gate.release.clear()
            tab.reanalyze()
            until(root, gates[0].entered.is_set)
            assert float(tab.analysis_progress.cget("value")) == 0
            assert "Étape 1/5" in tab.progress_caption.get()
        finally:
            for gate in gates:
                gate.release.set()
            model.executor.shutdown(wait=True)
            root.destroy()


def test_unavailable_optional_sources_still_complete_all_milestones() -> None:
    class NoStats:
        def commander_stats(self, commanders: Sequence[str]) -> CommanderStats | None:
            raise SourceUnavailable("EDHREC indisponible")

    progress: list[str] = []
    inputs, report = load_analysis(
        Services(oracle(), NoStats(), Combos()), lines(), progress, None,
    )
    assert len(progress) == ANALYSIS_STEPS
    assert "aucune statistique" in progress[3]
    assert inputs.notices == ("EDHREC indisponible",)
    assert report.deck.size == 100


@pytest.mark.parametrize("phase", ["source", "calculation"])
def test_errors_hide_loader_and_allow_retry(phase: str) -> None:
    root = tk.Tk()
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos()))
    with patch.object(
        vm, "gather" if phase == "source" else "analyze",
        side_effect=RuntimeError("failure during " + phase),
    ):
        try:
            tab = DeckAnalysisTab(
                root, dict(PALETTE), model=model, deck_lines=lines,
                is_dark=lambda: False,
            )
            tab.pack(fill="both", expand=True)
            tab.activate()
            wait_ready(root, model)
            assert model.state == State.ERROR
            assert "failure during " + phase in tab.status.get()
            assert not tab.loading_frame.winfo_ismapped()
            assert str(tab.analyze_button.cget("state")) == "normal"
        finally:
            root.destroy()


def test_initial_report_matches_existing_local_recompute() -> None:
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos()))
    try:
        model.start(lines())
        model.executor.shutdown(wait=True)
        assert model.poll()
        initial = model.report
        # Reusing the same inputs must give identical recommendations and metrics.
        model.set_budget(1.0)
        model.set_budget(None)
        assert model.report == initial
    finally:
        model.close()


def test_elapsed_time_advances_even_when_source_has_no_new_message() -> None:
    root = tk.Tk()
    executor = ThreadPoolExecutor(1)
    model = DeckAnalysisViewModel(Services(oracle(), FakeStats(), Combos()), executor)
    try:
        tab = DeckAnalysisTab(
            root, dict(PALETTE), model=model, deck_lines=lines,
            is_dark=lambda: True,
        )
        model.state = State.LOADING
        model.progress = ["Lecture des cartes (Scryfall)…"]
        with patch(
            "deck_analysis_tab.time.monotonic", side_effect=[100.0, 100.0, 165.0],
        ):
            tab.render()
            tab.render()
        assert "1 min 05 s" in tab.progress_caption.get()
        assert float(tab.analysis_progress.cget("value")) == 0
        assert "Scryfall" in tab.progress_detail.get()
    finally:
        root.destroy()
