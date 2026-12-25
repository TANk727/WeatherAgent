"""Historical inputs, targets and chronological eligibility."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.data.forecast_gap import WET_MM
from src.data.splits import EMBARGO_HOURS, TEST_START, TRAIN_START, VALIDATION_FOLDS
from src.feature_store.ingestion import CAMS_DELAY_ESTIMATE
from src.feature_store.weather_reference import ERA5_DELAY
from src.forecasting.features import AIR_VARS, LEADS, WEATHER_VARS, wind_components

WEATHER_TARGETS = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
                   "rain_occurrence", "wind_speed_ms", "wind_direction_deg",
                   "wind_u_ms", "wind_v_ms")
AIR_TARGETS = ("us_aqi", "uv_index")
TARGETS = (*WEATHER_TARGETS, *AIR_TARGETS)
# When a label could first be read. Both delays are conservative estimates.
LABEL_DELAY = {**{t: pd.Timedelta(ERA5_DELAY) for t in WEATHER_TARGETS},
               **{t: pd.Timedelta(CAMS_DELAY_ESTIMATE) for t in AIR_TARGETS}}


def read_csv(path: Path) -> pd.DataFrame:
    """A processed CSV indexed by UTC hour. Empty cells stay NaN."""
    frame = pd.read_csv(path)
    frame.index = pd.to_datetime(frame.pop("time_utc"), utc=True)
    return frame.sort_index()


def weather_inputs(forecast: pd.DataFrame) -> pd.DataFrame:
    """previous_day1/2 columns only. Day 0 (the latest run) is never taken."""
    return pd.DataFrame({
        f"{name}_d{d}": forecast[f"{name}_previous_day{d}"]
        for name in WEATHER_VARS for d in LEADS
    })


def air_inputs(cams: pd.DataFrame) -> pd.DataFrame:
    return cams[list(AIR_VARS)].rename(columns=AIR_VARS)


def add_targets(table: pd.DataFrame, era5: pd.DataFrame, cams: pd.DataFrame) -> pd.DataFrame:
    """`target_*` columns at target_time. A missing label stays missing."""
    weather = era5[list(WEATHER_VARS)].rename(columns=WEATHER_VARS)
    rain = weather["precipitation_mm"]
    weather["rain_occurrence"] = (rain >= WET_MM).astype("float64").where(rain.notna())
    weather["wind_u_ms"], weather["wind_v_ms"] = wind_components(
        weather["wind_speed_ms"], weather["wind_direction_deg"])
    air = air_inputs(cams)[list(AIR_TARGETS)]
    out = table[["issue_time", "horizon_h", "target_time"]].copy()
    for source, names in ((weather, WEATHER_TARGETS), (air, AIR_TARGETS)):
        values = source[list(names)].reindex(pd.DatetimeIndex(out["target_time"]))
        for name in names:
            out[f"target_{name}"] = values[name].to_numpy(dtype="float32")
    return out


def split_names(issue_time: pd.Series, target_time: pd.Series) -> np.ndarray:
    """warmup, development, boundary (straddles 2026) or retrospective_test."""
    return np.select(
        [issue_time < TRAIN_START, target_time < TEST_START, issue_time >= TEST_START],
        ["warmup", "development", "retrospective_test"], "boundary")


def training_mask(targets: pd.DataFrame, name: str, cutoff) -> pd.Series:
    """Rows usable to train `name` for a model fitted at `cutoff`.

    The label exists, was readable by the cutoff, and its hour is at least
    EMBARGO_HOURS before it.
    """
    return (
        (targets["issue_time"] >= TRAIN_START)
        & targets[f"target_{name}"].notna()
        & (targets["target_time"] < cutoff - pd.Timedelta(hours=EMBARGO_HOURS))
        & (targets["target_time"] + LABEL_DELAY[name] <= cutoff)
    )


def evaluation_mask(targets: pd.DataFrame, name: str, start, end) -> pd.Series:
    """Rows issued and targeted inside [start, end) that have a label."""
    return ((targets["issue_time"] >= start) & (targets["target_time"] < end)
            & targets[f"target_{name}"].notna())


def eligibility(targets: pd.DataFrame) -> dict:
    """Row counts per target for every fold and for the final development fit."""
    report = {}
    for name in TARGETS:
        report[name] = {
            "final_fit_before_2026": int(training_mask(targets, name, TEST_START).sum()),
            "folds": {
                fold: {"train": int(training_mask(targets, name, start).sum()),
                       "validation": int(evaluation_mask(targets, name, start, end).sum())}
                for fold, start, end in VALIDATION_FOLDS
            },
        }
    return report
