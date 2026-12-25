"""Naive baselines and their scores on the chronological validation folds.

- seasonal_naive: the reference value 24 h before the target hour.
- persistence: the newest reference value published at T.
- gfs_forecast: the archived forecast published at T (weather only).

Reference values are not published at once (ERA5 6 days, CAMS 24 h, both
estimates), so seasonal_naive cannot be run live: its value at target - 24 h is
published after T for every horizon. It is an offline diagnostic.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.data.forecast_gap import MIN_WIND_FOR_DIRECTION, WET_MM
from src.data.splits import VALIDATION_FOLDS
from src.forecasting import dataset, features

CONTINUOUS = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
              "wind_speed_ms", "us_aqi", "uv_index")
SEASONAL_HOURS = 24
DELAY_HOURS = {name: int(delay / features.HOUR) for name, delay in dataset.LABEL_DELAY.items()}


def reference_table(era5: pd.DataFrame, cams: pd.DataFrame) -> pd.DataFrame:
    """Hourly reference values on one gap-free UTC grid."""
    weather = era5[list(features.WEATHER_VARS)].rename(columns=features.WEATHER_VARS)
    table = weather.join(dataset.air_inputs(cams)[list(dataset.AIR_TARGETS)], how="outer")
    return table.reindex(pd.date_range(table.index.min(), table.index.max(), freq="h"))


def published_by(moment: pd.DatetimeIndex, issue: pd.DatetimeIndex, name: str) -> bool:
    """True if the value at every `moment` could be read at its issue time."""
    return bool((moment + features.HOUR * DELAY_HOURS[name] <= issue).all())


def angle_error(a, b):
    """Signed smallest angle from b to a, degrees."""
    return (a - b + 180) % 360 - 180


def regression_scores(predicted: np.ndarray, actual: np.ndarray) -> dict:
    keep = ~(np.isnan(predicted) | np.isnan(actual))
    error, actual = predicted[keep] - actual[keep], actual[keep]
    if not len(error):
        return {"n": 0}
    total = ((actual - actual.mean()) ** 2).sum()
    return {"n": len(error), "mae": float(np.abs(error).mean()),
            "rmse": float(np.sqrt((error ** 2).mean())),
            "r2": float(1 - (error ** 2).sum() / total) if total > 0 else np.nan}


def direction_scores(predicted, actual, actual_speed) -> dict:
    """Circular errors, only where the reference wind is not near calm."""
    keep = ~(np.isnan(predicted) | np.isnan(actual)) & (actual_speed >= MIN_WIND_FOR_DIRECTION)
    error = angle_error(predicted[keep], actual[keep])
    if not len(error):
        return {"n": 0}
    return {"n": len(error), "mae": float(np.abs(error).mean()),
            "rmse": float(np.sqrt((error ** 2).mean()))}


def rain_scores(predicted_mm, actual_mm) -> dict:
    """A baseline gives a yes/no forecast, so Brier equals its error rate."""
    keep = ~(np.isnan(predicted_mm) | np.isnan(actual_mm))
    p, a = predicted_mm[keep] >= WET_MM, actual_mm[keep] >= WET_MM
    if not len(a):
        return {"n": 0}
    hits, said, wet = int((p & a).sum()), int(p.sum()), int(a.sum())
    precision = hits / said if said else np.nan
    recall = hits / wet if wet else np.nan
    f1 = 2 * hits / (said + wet) if said + wet else np.nan
    return {"n": len(a), "precision": precision, "recall": recall, "f1": f1,
            "brier": float(((p.astype(float) - a) ** 2).mean()), "wet_hours": wet}


def forecast_columns(horizon: pd.DataFrame) -> pd.DataFrame:
    """The raw forecast as predictions, with direction rebuilt from u and v."""
    out = horizon[["issue_time", "horizon_h"]].copy()
    for name in ("temperature_c", "relative_humidity_pct", "precipitation_mm", "wind_speed_ms"):
        out[name] = horizon[f"fc_{name}"].astype("float64")
    u, v = horizon["fc_wind_u_ms"], horizon["fc_wind_v_ms"]
    out["wind_direction_deg"] = np.rad2deg(np.arctan2(-u, -v)).astype("float64") % 360
    return out.set_index(["horizon_h", "issue_time"]).sort_index()


def evaluate(reference: pd.DataFrame, forecast: pd.DataFrame | None = None,
             folds=VALIDATION_FOLDS) -> pd.DataFrame:
    """One row per baseline, metric, fold ('all' pools them) and horizon."""
    rows = []
    for h in features.HORIZONS:
        parts: dict = {}
        for fold, start, end in folds:
            issue = pd.date_range(start, end - features.HOUR * (h + 1), freq="h")
            target = issue + features.HOUR * h
            actual = reference.reindex(target)
            sources = {"seasonal_naive": {
                name: reference[name].reindex(target - features.HOUR * SEASONAL_HOURS).to_numpy()
                for name in reference.columns}}
            sources["persistence"] = {
                name: reference[name].reindex(
                    issue - features.HOUR * DELAY_HOURS.get(name, DELAY_HOURS["temperature_c"])
                ).to_numpy()
                for name in reference.columns}
            if forecast is not None:
                predicted = forecast.loc[h].reindex(issue)
                sources["gfs_forecast"] = {
                    name: predicted[name].to_numpy() for name in predicted.columns}
            for baseline, values in sources.items():
                truth = {name: actual[name].to_numpy() for name in reference.columns}
                for label in (fold, "all"):
                    store = parts.setdefault((baseline, label), {"p": [], "a": []})
                    store["p"].append(values)
                    store["a"].append(truth)
        for (baseline, fold), store in parts.items():
            def joined(side, name):
                return np.concatenate([item[name] for item in store[side]])

            scores = {}
            for name in CONTINUOUS:
                if name in store["p"][0]:
                    scores[name] = regression_scores(joined("p", name), joined("a", name))
            scores["wind_direction_deg"] = direction_scores(
                joined("p", "wind_direction_deg"), joined("a", "wind_direction_deg"),
                joined("a", "wind_speed_ms"))
            scores["rain_occurrence"] = rain_scores(
                joined("p", "precipitation_mm"), joined("a", "precipitation_mm"))
            rows += [{"baseline": baseline, "metric": metric, "fold": fold, "horizon_h": h,
                      **values} for metric, values in scores.items()]
    return pd.DataFrame(rows)
