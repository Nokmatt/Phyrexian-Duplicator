"""Entry point of the standalone executable built by PyInstaller.

The same executable serves two roles: the desktop application, and, when the
application exports a PDF, the generator child process (there is no separate
Python interpreter to run ``prototype.py`` with).
"""

import sys

from gui import GENERATE_FLAG


def run() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == GENERATE_FLAG:
        del sys.argv[1]
        # The GUI decodes the generator's progress and PDF path as UTF-8.
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
        import generator

        return generator.run_cli()
    import gui

    gui.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
