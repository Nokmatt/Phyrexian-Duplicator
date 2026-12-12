"""Exercise the Windows release binary from a directory containing only the EXE."""

import argparse
import ctypes
from contextlib import closing
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from PIL import Image, ImageDraw
import pypdfium2


def check_window(exe: Path, env: dict[str, str]) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    ]
    with (exe.parent / "startup.log").open("w+b") as trace:
        with subprocess.Popen([exe], cwd=exe.parent, env=env, stdout=trace,
                              stderr=subprocess.STDOUT) as process:
            try:
                deadline = time.monotonic() + 40
                while process.poll() is None and time.monotonic() < deadline:
                    if hwnd := user32.FindWindowW(None, "Phyrexian Duplicator"):
                        if not user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                            raise ctypes.WinError(ctypes.get_last_error())
                        if process.wait(timeout=15) == 0:
                            return
                        break
                    time.sleep(0.1)
                trace.seek(0)
                raise RuntimeError(f"Windows GUI could not open and close: {trace.read()!r}")
            finally:
                if process.poll() is None:
                    # PyInstaller one-file mode has an extractor and an application process.
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                   cwd=exe.parent, env=env, capture_output=True, timeout=10)


def make_image(path: Path, color: str, fmt: str) -> str:
    with Image.new("RGB", (750, 1050), color) as image:
        ImageDraw.Draw(image).rectangle((25, 25, 80, 80), fill="black")
        image.save(path, format=fmt)
    return path.as_uri()


def check_export(exe: Path, env: dict[str, str]) -> None:
    root = exe.parent
    front = make_image(root / "Recto.png", "red", "PNG")
    reverse = make_image(root / "Verso.webp", "blue", "WEBP")
    token = make_image(root / "Jeton.jpg", "green", "JPEG")
    back = root / "Dos personnalisé.png"
    make_image(back, "yellow", "PNG")
    deck, choices = root / "deck.json", root / "choix.json"
    deck.write_text(json.dumps({
        "rows": [{"input_name": "Test", "quantity": 2, "board": "mainboard"}],
        "tokens": [{"name": "Treasure", "oracle_id": "treasure", "quantity": 1}],
    }), encoding="utf-8")

    def face(uri: str) -> dict[str, dict[str, str]]:
        return {"image_uris": {"png": uri}}

    choices.write_text(json.dumps({
        "card_copies": {"0": ["recto", "double"]},
        "token_copies": {"treasure": ["jeton"]},
        "printings": {
            "recto": {"id": "recto", "name": "Test", "lang": "fr", **face(front)},
            "double": {"id": "double", "name": "Test", "lang": "en",
                       "card_faces": [face(front), face(reverse)]},
            "jeton": {"id": "jeton", "name": "Treasure", "oracle_id": "treasure",
                      "lang": "en", "layout": "token", **face(token)},
        },
    }), encoding="utf-8")
    output = root / "Téléchargements" / "Deck-test.pdf"
    result = subprocess.run(
        [exe, "--generate-pdf", "--prepared-deck", deck, "--selections", choices,
         "--out", root / "work", "--pdf-path", output, "--include-tokens",
         "--duplex", "--custom-card-back", back],
        cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode or f"[PDF_PATH] {output.resolve()}" not in result.stdout:
        raise RuntimeError(f"Export failed ({result.returncode}):\n{result.stdout}")
    with pypdfium2.PdfDocument(output) as pdf:
        if len(pdf) != 2:
            raise AssertionError(f"Expected a duplex sheet, got {len(pdf)} pages")
        for page, colors in zip(pdf, [("red", "green"), ("blue", "yellow")], strict=True):
            with closing(page):
                width, height = page.get_size()
                if abs(width - 595.28) > 0.1 or abs(height - 841.89) > 0.1:
                    raise AssertionError(f"Expected A4, got {width} × {height}")
                with closing(page.render()) as bitmap:
                    with bitmap.to_pil().convert("RGB") as raster:
                        palette = raster.getcolors(raster.width * raster.height)
                assert palette is not None
                pixels = {color for _, color in palette}
                expected = {"red": (255, 0, 0), "green": (0, 128, 0),
                            "blue": (0, 0, 255), "yellow": (255, 255, 0)}
                for color in colors:
                    if not any(all(abs(a - b) <= 3 for a, b in zip(pixel, expected[color]))
                               for pixel in pixels):
                        raise AssertionError(f"Missing {color} artwork in PDF")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    source = parser.parse_args().exe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="phyrexian-standalone-") as name:
        directory = Path(name)
        exe = Path(shutil.copy2(source, directory))
        # Do not let the binary rely on Python, user caches or assets from the checkout.
        env = {key.upper(): value for key, value in os.environ.items()
               if not key.upper().startswith(("PYTHON", "TCL", "TK"))}
        env.update(PATH=str(Path(env["SYSTEMROOT"]) / "System32"),
                   PHYREXIAN_DATA_DIR=str(directory / "data"))
        check_window(exe, env)
        print("Standalone GUI: opened and closed successfully.", flush=True)
        check_export(exe, env)
        print("Standalone export: A4 duplex, per-copy editions, token and custom back verified.")


if __name__ == "__main__":
    main()
