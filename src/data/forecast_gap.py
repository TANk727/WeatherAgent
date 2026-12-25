"""How far archived forecasts are from ERA5 at each lead time.

This measures disagreement between two model products. It does not show which
one is closer to the real weather.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

from src.data.backfill import Source
from src.data.openmeteo import FORECAST_MODELS, LEAD_DAYS, WEATHER_UNITS, lead_name

FORECAST_SOURCES = tuple(
    Source(
        name=f"forecast_{model}",
        api=f"forecast_{model}",
        data_type="archived_forecast",
        product=f"Open-Meteo Previous Runs API, model {model}",
        attribution="Weather data by Open-Meteo.com (CC BY 4.0).",
        live_equivalent=f"Open-Meteo Forecast API with models={model}.",
        trim_incomplete=False,
    )
    for model in FORECAST_MODELS
)

WET_MM = 0.1
# Direction is meaningless in near-calm air.
MIN_WIND_FOR_DIRECTION = 1.5
MONSOON_MONTHS = ("06", "07", "08", "09")


def load_series(path: Path) -> dict[str, dict[str, float | None]]:
    """Read a processed CSV into {time_utc: {variable: value or None}}."""
    with path.open(encoding="utf-8", newline="") as handle:
        return {
            row["time_utc"]: {
                key: float(value) if value else None
                for key, value in row.items()
                if key not in ("time_utc", "time_karachi", "source", "data_type")
            }
            for row in csv.DictReader(handle)
        }


def direction_difference(a: float, b: float) -> float:
    """Signed smallest angle from b to a, in degrees."""
    return (a - b + 180) % 360 - 180


def error_stats(pairs: list[tuple[float, float]]) -> dict:
    """pairs are (forecast, reference)."""
    n = len(pairs)
    if not n:
        return {"n": 0}
    errors = [f - r for f, r in pairs]
    mean_f = sum(f for f, _ in pairs) / n
    mean_r = sum(r for _, r in pairs) / n
    cov = sum((f - mean_f) * (r - mean_r) for f, r in pairs)
    spread = math.sqrt(
        sum((f - mean_f) ** 2 for f, _ in pairs)
        * sum((r - mean_r) ** 2 for _, r in pairs)
    )
    return {
        "n": n,
        "bias": round(sum(errors) / n, 3),
        "mae": round(sum(map(abs, errors)) / n, 3),
        "rmse": round(math.sqrt(sum(e * e for e in errors) / n), 3),
        "correlation": round(cov / spread, 3) if spread else None,
    }


def direction_stats(pairs: list[tuple[float, float]]) -> dict:
    if not pairs:
        return {"n": 0}
    errors = [abs(direction_difference(f, r)) for f, r in pairs]
    return {"n": len(errors), "mae": round(sum(errors) / len(errors), 1)}


def rain_stats(pairs: list[tuple[float, float]]) -> dict:
    hits = sum(f >= WET_MM and r >= WET_MM for f, r in pairs)
    misses = sum(f < WET_MM <= r for f, r in pairs)
    false = sum(r < WET_MM <= f for f, r in pairs)
    return {
        "n": len(pairs),
        "forecast_mm": round(sum(f for f, _ in pairs), 1),
        "era5_mm": round(sum(r for _, r in pairs), 1),
        "era5_wet_hours": hits + misses,
        "share_of_era5_wet_hours_forecast": (
            round(hits / (hits + misses), 3) if hits + misses else None
        ),
        "share_of_forecast_wet_hours_dry_in_era5": (
            round(false / (hits + false), 3) if hits + false else None
        ),
    }


def compare(forecast: dict, reference: dict, lead: int, keep=lambda stamp: True) -> dict:
    """Statistics for one model and lead over timestamps present in both."""
    stamps = [t for t in reference if t in forecast and keep(t)]
    result = {}
    for variable in WEATHER_UNITS:
        column = lead_name(variable, lead)
        pairs = [
            (forecast[t][column], reference[t][variable], t)
            for t in stamps
            if forecast[t].get(column) is not None and reference[t][variable] is not None
        ]
        values = [(f, r) for f, r, _ in pairs]
        if variable == "wind_direction_10m":
            stats = direction_stats(
                [
                    (f, r)
                    for f, r, t in pairs
                    if reference[t]["wind_speed_10m"] >= MIN_WIND_FOR_DIRECTION
                ]
            )
        elif variable == "precipitation":
            stats = rain_stats(values)
        else:
            stats = error_stats(values)
        stats["coverage_percent"] = round(100 * len(pairs) / len(stamps), 2) if stamps else 0.0
        result[variable] = stats
    return result


def gap_report(forecasts: dict[str, dict], reference: dict) -> dict:
    """forecasts maps model name to its series."""
    slices = {
        "all": lambda t: True,
        "monsoon": lambda t: t[5:7] in MONSOON_MONTHS,
        "other_months": lambda t: t[5:7] not in MONSOON_MONTHS,
        **{year: (lambda t, y=year: t[:4] == y) for year in sorted({t[:4] for t in reference})},
    }
    return {
        model: {
            f"lead_day{lead}": {
                name: compare(series, reference, lead, keep)
                for name, keep in slices.items()
            }
            for lead in LEAD_DAYS
        }
        for model, series in forecasts.items()
    }
