"""Child process of the startup scenario: one cold start of the application.

Prints one JSON line as soon as the window is usable, then closes. Run by
``benchmarks.scenarios.startup`` in a fresh interpreter, so that module
imports are really measured.
"""

from __future__ import annotations

import time

STARTED_NS = time.perf_counter_ns()

import json  # noqa: E402 - imported after the clock starts, on purpose.
import sys  # noqa: E402
import tkinter as tk  # noqa: E402

_NS_PER_MS = 1_000_000


def _count_widgets(root: tk.Misc) -> int:
    pending: list[tk.Misc] = [root]
    count = 0
    while pending:
        widget = pending.pop()
        count += 1
        pending.extend(widget.winfo_children())
    return count


def main() -> int:
    import_start = time.perf_counter_ns()
    import gui

    imported = time.perf_counter_ns()
    root = tk.Tk()
    data_dir = gui.DATA_DIR_OVERRIDE
    session = None if data_dir is None else data_dir / "last-deck.json"
    app = gui.DeckPrintApp(root, session_path=session)
    built = time.perf_counter_ns()
    root.deiconify()
    while not root.winfo_viewable():
        root.update()
    # Usable: shown, laid out and painted, with no pending idle work.
    root.update()
    root.update_idletasks()
    shown = time.perf_counter_ns()
    report = {
        "python_to_probe_ms": (import_start - STARTED_NS) / _NS_PER_MS,
        "import_gui_ms": (imported - import_start) / _NS_PER_MS,
        "construct_ms": (built - imported) / _NS_PER_MS,
        "first_display_ms": (shown - built) / _NS_PER_MS,
        "in_process_total_ms": (shown - STARTED_NS) / _NS_PER_MS,
        "tk_widgets": _count_widgets(root),
        "modules": len(sys.modules),
    }
    print(json.dumps(report), flush=True)
    app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
