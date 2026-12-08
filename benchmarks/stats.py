"""Order statistics of benchmark samples."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

# p99 of fewer samples is the maximum under another name.
P99_MIN_SAMPLES = 100


@dataclass(frozen=True, slots=True)
class Summary:
    count: int
    median: float
    p95: float
    p99: float | None
    min: float
    max: float
    mean: float

    def as_json(self) -> dict[str, float | int | None]:
        return {
            "count": self.count,
            "median": self.median,
            "p95": self.p95,
            "p99": self.p99,
            "min": self.min,
            "max": self.max,
            "mean": self.mean,
        }


def percentile(ordered: Sequence[float], fraction: float) -> float:
    """Linear interpolation between the closest ranks (``ordered`` is sorted)."""
    if not ordered:
        raise ValueError("percentile of no samples")
    position = (len(ordered) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summarize(samples: Sequence[float]) -> Summary:
    ordered = sorted(samples)
    return Summary(
        count=len(ordered),
        median=percentile(ordered, 0.5),
        p95=percentile(ordered, 0.95),
        p99=percentile(ordered, 0.99) if len(ordered) >= P99_MIN_SAMPLES else None,
        min=ordered[0],
        max=ordered[-1],
        mean=statistics.fmean(ordered),
    )
