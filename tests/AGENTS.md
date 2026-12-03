# Test rules

- Test view behavior headlessly with `pytest-qt` and `qtbot`; assert visible behavior and ViewModel-to-View synchronization.
- Keep core tests focused on real domain rules; do not over-mock core objects or logic.
- Use temporary paths and deterministic fakes for infrastructure. Tests must not require live network access or user data.
- Keep tests independent, reproducible, and named `test_*.py`.