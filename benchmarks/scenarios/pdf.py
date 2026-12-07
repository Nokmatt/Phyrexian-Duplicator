"""Scenario 6: the PDF of a prepared 100-card deck, through « Générer ».

The application starts its generator process exactly as for a user. The
deck's images are already in the preview cache after the preparation, so
the generator copies them instead of downloading. Measured: the time from
the click to the finished PDF, the generator's peak memory (its process
tree), the interface's Python peak (tracemalloc), the file size and pages.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import tkinter as tk
import tracemalloc
from pathlib import Path
from typing import cast

import gui
from benchmarks.app_driver import AppHandle, attr, running_app
from benchmarks.fakes import CardWorld, offline
from benchmarks.harness import Context
from benchmarks.jsontypes import JsonValue
from benchmarks.memory import tree_peak_mb

_NS_PER_MS = 1_000_000
_PAGE = re.compile(rb"/Type\s*/Page[^s]")


def _export_running(handle: AppHandle) -> bool:
    return (
        attr(handle.app, "export_cancel") is not None
        or attr(handle.app, "process") is not None
    )


def one_export(context: Context, handle: AppHandle, downloads: Path) -> None:
    shutil.rmtree(gui.WORK_DIR / "images", ignore_errors=True)
    shutil.rmtree(downloads, ignore_errors=True)
    downloads.mkdir(parents=True, exist_ok=True)
    peak = [0.0]

    def finished() -> bool:
        process = cast(subprocess.Popen[str] | None, attr(handle.app, "process"))
        if process is not None and process.poll() is None:
            peak[0] = max(peak[0], tree_peak_mb(process.pid))
        return not _export_running(handle)

    tracemalloc.start()
    try:
        start = time.perf_counter_ns()
        sync_ms = handle.pump.timed_action("générer", handle.app.generate)
        if not _export_running(handle):
            raise RuntimeError("« Générer » n’a pas démarré l’export")
        activity = handle.pump.run_until(finished, timeout_s=900, what="export PDF")
        elapsed = (time.perf_counter_ns() - start) / _NS_PER_MS
        _current, gui_peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    pdf = cast(Path | None, attr(handle.app, "last_pdf"))
    if pdf is None or not pdf.is_file():
        log = cast(tk.Text, attr(handle.app, "log")).get("end-40l", "end")
        raise RuntimeError(f"aucun PDF produit : {log[-1500:]}")
    data = pdf.read_bytes()
    context.add("export_ms", elapsed)
    context.add("export.ui_busy_ms", sync_ms + activity.busy_ms)
    context.add("export.ui_longest_event_ms", activity.longest_ms)
    context.add("generator_peak_mb", peak[0])
    context.add("gui_tracemalloc_peak_mb", gui_peak / 2**20)
    context.add("pdf_size_kb", len(data) / 1024)
    context.add("pdf_pages", len(_PAGE.findall(data)))
    context.collect_blocks(handle.monitor)


class PdfScenario:
    name = "pdf"
    title = "PDF d’un deck de 100 cartes : durée, mémoire maximale, taille"

    def run(self, context: Context) -> None:
        count = context.size(100, 9)
        world = CardWorld()
        downloads = context.isolation.downloads
        with offline(
            gui.generator, world, latency_ms=context.options.latency_ms
        ) as state:
            with running_app() as handle:
                handle.prepare(world.decklist(count))
                handle.app.output_dir.set(str(downloads))
                handle.monitor.take()
                for _ in context.rounds():
                    one_export(context, handle, downloads)
                    handle.background_idle("après export")
                context.info["deck"] = f"{count} cartes distinctes"
                context.info["note"] = (
                    "peak memory of the generator = sum of the peak working sets of "
                    "its process tree (a venv python.exe starts the real interpreter)"
                )
                if state.network.unexpected:
                    context.info["unexpected_requests"] = list[JsonValue](
                        state.network.unexpected[:20]
                    )
