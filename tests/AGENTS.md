# Test rules

- Test view behavior headlessly with `pytest-qt` and `qtbot`; assert visible behavior and ViewModel-to-View synchronization.
- Keep core tests focused on real domain rules; do not over-mock core objects or logic.
- Use temporary paths and deterministic fakes for infrastructure. Tests must not require live network access or user data.
- Keep tests independent, reproducible, and named `test_*.py`.
- `tests/fixtures/*.json` hold the PDF and on-screen image fingerprints of the current output. Rewrite them (`PD_UPDATE_FINGERPRINTS=1`, see `tests/quality_guards.py`) only for an explicitly approved output change, and commit the JSON diff with that change.
