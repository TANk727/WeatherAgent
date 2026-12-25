"""Small descriptive statistics, standard library only."""

from __future__ import annotations

import math
from statistics import fmean, pstdev


def quantile(ordered: list[float], q: float) -> float:
    """Linear-interpolated quantile of an already sorted list."""
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def describe(values: list[float]) -> dict:
    ordered = sorted(values)
    q1, q3 = quantile(ordered, 0.25), quantile(ordered, 0.75)
    fence = 1.5 * (q3 - q1)
    return {
        "n": len(ordered),
        "mean": fmean(ordered),
        "std": pstdev(ordered),
        "min": ordered[0],
        "p25": q1,
        "median": quantile(ordered, 0.5),
        "p75": q3,
        "p99": quantile(ordered, 0.99),
        "max": ordered[-1],
        # Flagged, never removed.
        "iqr_outliers": sum(v < q1 - fence or v > q3 + fence for v in ordered),
    }


def pearson(x: list[float], y: list[float]) -> float | None:
    mean_x, mean_y = fmean(x), fmean(y)
    top = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y))
    bottom = math.sqrt(
        sum((a - mean_x) ** 2 for a in x) * sum((b - mean_y) ** 2 for b in y)
    )
    return top / bottom if bottom else None


def autocorrelation(values: list[float], lag: int) -> float | None:
    """For an evenly spaced series without gaps."""
    return pearson(values[lag:], values[: len(values) - lag])


def circular_summary(degrees: list[float]) -> dict:
    """Mean direction and resultant length (1 = steady, 0 = no preference)."""
    s = fmean(math.sin(math.radians(d)) for d in degrees)
    c = fmean(math.cos(math.radians(d)) for d in degrees)
    return {
        "mean_direction": math.degrees(math.atan2(s, c)) % 360,
        "resultant_length": math.hypot(s, c),
    }


def sector_frequencies(degrees: list[float], sectors: int = 16) -> list[float]:
    """Share of values per compass sector, sector 0 centred on north."""
    width = 360 / sectors
    counts = [0] * sectors
    for value in degrees:
        counts[int(((value + width / 2) % 360) // width)] += 1
    return [c / len(degrees) for c in counts]


def wind_components(speed: float, direction: float) -> tuple[float, float]:
    """(u, v) from a meteorological 'coming from' direction."""
    angle = math.radians(direction)
    return -speed * math.sin(angle), -speed * math.cos(angle)
