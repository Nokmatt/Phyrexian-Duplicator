# Python and test checklist

Use the project's target versions and architecture as the baseline. Check changed APIs against the oldest supported interpreter and any newer version that the patch relies on. Look up the versioned reference when behavior changed across releases.

- Trace public signatures and call paths, especially positional and keyword callers, flags, serialized data, return types, optional values and exception contracts. Verify empty, zero, duplicate and malformed inputs, retries and partial failures. Check invariants, ordering, and whether cache keys distinguish language, identity and version.
- Follow values across unions, containers, narrowing, callbacks and protocols. Check `None`, variance and overly broad exceptions or casts against actual callers. Start from project typing rules and separate a typing regression from an established, documented exception.
- Confirm version-specific hazards. Python 3.13 removed modules such as `cgi`, `imghdr` and `audioop`. Annotations change evaluation across 3.13 and 3.14, so check runtime introspection. Python 3.15 removes legacy `Loader.load_module()` and `PurePath.is_reserved()`; use the release notes for other removals.
- Examine ownership of sockets, files, locks, worker threads and tasks. Check for sync I/O or waits in async paths, tasks lost on cancellation, swallowed `CancelledError`, un-awaited operations, shared-state races, lock order and teardown. Check timeouts, backpressure, failure propagation and whether retries duplicate side effects.
- Evaluate scaling on realistic input. Flag unbounded work, repeated I/O, or allocations only when a reachable workload and impact support it. Verify atomic writes, compatibility of persisted data and migration/retry behavior if changed. Check observable errors without leaking private data.
- Review changed dependency ranges, markers, the build backend, lock consistency, package resources and entry points. Read release notes for a changed dependency when the choice matters.

## Desktop paths

Determine whether the change touches the legacy Tkinter entry point or the PySide6 layers. Consult `src/app/views/AGENTS.md` where applicable. Trace model-to-view updates and worker-to-UI delivery. Check Tk callbacks and Qt thread affinity, QObject parentage/signal cleanup, stale callbacks after a view is destroyed, modal focus and queue backlogs. Inspect close/cancel behavior, keyboard controls and state when recycled controls are rebound. Use the existing layer boundaries.

## Tests

Check that tests reach real entry points and would fail for the regression. Seek a small test for each material missing boundary, preferably an observable assertion. Prefer deterministic local fixtures, separated infra adapters and appropriate unit or integration coverage. Consider failure/timeout, cancellation, restart, repeated actions and preservation of old data where relevant. Avoid demanding mocks, coverage thresholds or new dependencies without a demonstrated need.
