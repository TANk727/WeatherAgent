"""Target-specific feature subsets and memory-efficient training matrices.

Selection reads training rows only. It is a filter (no model is fitted): drop
constant columns, rank by absolute correlation with the target, then skip
columns too correlated with one already chosen.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.forecasting import dataset, features

# Direction is learned as its two components.
SELECT_TARGETS = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
                  "rain_occurrence", "wind_speed_ms", "wind_u_ms", "wind_v_ms",
                  "us_aqi", "uv_index")
SUBSET_SIZE = 40
REDUNDANT_ABOVE = 0.95
# Every 5th issue hour still covers all hours of the day.
ISSUE_STRIDE = 5
ALWAYS = ("horizon_h", "valid_hour_sin", "valid_hour_cos", "valid_doy_sin", "valid_doy_cos")
# The input that carries the target itself: its forecast, or its newest value.
OWN = {
    "temperature_c": "fc_temperature_c",
    "relative_humidity_pct": "fc_relative_humidity_pct",
    "precipitation_mm": "fc_precipitation_mm",
    "rain_occurrence": "fc_precipitation_mm",
    "wind_speed_ms": "fc_wind_speed_ms",
    "wind_u_ms": "fc_wind_u_ms",
    "wind_v_ms": "fc_wind_v_ms",
    "us_aqi": "aq24_us_aqi_lag_0h",
    "uv_index": "aq24_uv_index_lag_0h",
}


def select(table: pd.DataFrame, target: pd.Series, forced: tuple[str, ...],
           size: int = SUBSET_SIZE, limit: float = REDUNDANT_ABOVE) -> list[str]:
    """`table` holds candidate columns for training rows that have a label."""
    values = table.to_numpy(dtype="float32", copy=True)
    means = np.nan_to_num(np.nanmean(values, axis=0))
    holes = np.isnan(values)
    values[holes] = np.broadcast_to(means, values.shape)[holes]  # for ranking only
    values -= values.mean(axis=0)
    norms = np.sqrt((values * values).sum(axis=0))
    spread = table.max().to_numpy() > table.min().to_numpy()  # constant: excluded
    values[:, spread] /= norms[spread]
    y = target.to_numpy(dtype="float32")
    y = y - y.mean()
    y /= np.sqrt((y * y).sum()) or 1.0
    relevance = np.where(spread, np.abs(values.T @ y), -1.0)
    names = list(table.columns)
    chosen = [names.index(name) for name in forced if spread[names.index(name)]]
    for i in np.argsort(-relevance, kind="stable"):
        if len(chosen) >= size or relevance[i] < 0:
            break
        if i in chosen or (chosen and np.abs(values[:, chosen].T @ values[:, i]).max() > limit):
            continue
        chosen.append(int(i))
    return [names[i] for i in chosen]


def select_subsets(issue: pd.DataFrame, horizon: pd.DataFrame, targets: pd.DataFrame,
                   cutoff: pd.Timestamp) -> dict[str, list[str]]:
    """One subset per target, from rows usable to train a model at `cutoff`."""
    sampled = ((horizon["issue_time"] - horizon["issue_time"].min())
               // features.HOUR % ISSUE_STRIDE == 0).to_numpy()
    out = {}
    for name in SELECT_TARGETS:
        keep = sampled & dataset.training_mask(targets, name, cutoff).to_numpy()
        table = features.model_table(issue, horizon[keep])
        table = table.drop(columns=["issue_time", "target_time"])
        label = targets.loc[keep, f"target_{name}"].reset_index(drop=True)
        forced = (*ALWAYS, OWN[name])
        out[name] = select(table.reset_index(drop=True), label, forced)
    return out


def load_matrix(folder: Path, columns: list[str], rows: np.ndarray) -> np.ndarray:
    """float32 matrix for the chosen (T, h) rows, reading only needed columns.

    `rows` is a boolean mask over horizon_features/targets (same order).
    """
    import pyarrow.parquet as pq

    in_issue = set(pq.read_schema(folder / "issue_features.parquet").names)
    wanted_issue = [c for c in columns if c in in_issue]
    wanted_horizon = [c for c in columns if c not in in_issue]
    horizon = pd.read_parquet(folder / "horizon_features.parquet",
                              columns=["issue_time", *wanted_horizon])
    issue = pd.read_parquet(folder / "issue_features.parquet", columns=wanted_issue)
    horizon = horizon[rows]
    position = issue.index.get_indexer(pd.DatetimeIndex(horizon["issue_time"]))
    if (position < 0).any():
        raise ValueError("a horizon row has no issue row")
    out = np.empty((len(horizon), len(columns)), dtype="float32")
    for i, name in enumerate(columns):
        out[:, i] = (issue[name].to_numpy()[position] if name in in_issue
                     else horizon[name].to_numpy())
    return out
