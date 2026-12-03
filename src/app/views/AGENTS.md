# View rules

- Use PySide6 exclusively; do not add PyQt5 or PyQt6.
- Build interfaces with Qt layouts; do not use `setGeometry` for widget placement.
- Keep visual styling in external `.qss` files rather than inline widget styling.
- Keep I/O and long-running work off the UI thread; views should call viewmodels and display their state.
- Implement `closeEvent` cleanup for resources owned by a view, including workers and signal connections.
- Cover view behavior with headless `pytest-qt` tests using `qtbot`.