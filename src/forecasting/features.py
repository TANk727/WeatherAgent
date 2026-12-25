"""Features shared by training and inference.

An issue time T is a whole UTC hour. Every value used for T was readable at T.
Both pipelines call `issue_features` and `horizon_features`; only the loaders
differ (`dataset.py` for history, `live_inputs.py` for live).

Inputs are two hourly UTC tables:

- `weather`: archived forecasts, columns `<variable>_d1` and `<variable>_d2`
  (Open-Meteo `previous_day1` / `previous_day2`).
- `air`: CAMS modelled values, one column per variable.

Nothing is filled or interpolated. A missing value stays NaN and is flagged.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from src.data.splits import GFS_PUBLICATION_DELAY_HOURS
from src.feature_store.ingestion import CAMS_DELAY_ESTIMATE

LAGS = (1, 3, 6, 12, 24, 48, 168)
WINDOWS = (3, 6, 12, 24, 48, 168)
CHANGES = (1, 3, 6, 24)
HORIZONS = tuple(range(1, 25))
LEADS = (1, 2)

WEATHER_VARS = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "relative_humidity_pct",
    "precipitation": "precipitation_mm",
    "wind_speed_10m": "wind_speed_ms",
    "wind_direction_10m": "wind_direction_deg",
}
AIR_VARS = {
    "us_aqi": "us_aqi", "uv_index": "uv_index", "pm2_5": "pm2_5_ugm3",
    "pm10": "pm10_ugm3", "nitrogen_dioxide": "no2_ugm3",
    "sulphur_dioxide": "so2_ugm3", "carbon_monoxide": "co_ugm3", "ozone": "o3_ugm3",
}
# Rolling statistics only where they add to the lags.
ROLLED = {
    "wx": ("temperature_c", "relative_humidity_pct", "wind_speed_ms", "wind_u_ms", "wind_v_ms"),
    "aq24": ("us_aqi", "uv_index", "pm2_5_ugm3", "pm10_ugm3", "o3_ugm3"),
}
# CAMS publication is unverified, so its newest usable hour is T minus this.
AIR_DELAY_HOURS = int(CAMS_DELAY_ESTIMATE / timedelta(hours=1))
HOUR = pd.Timedelta(hours=1)


def wind_components(speed, direction_deg):
    """u (towards east) and v (towards north) from speed and direction "from"."""
    radians = np.deg2rad(direction_deg)
    return -speed * np.sin(radians), -speed * np.cos(radians)


def _calendar(times: pd.DatetimeIndex, prefix: str) -> pd.DataFrame:
    """Cyclical hour of day and day of year, in Karachi local time."""
    local = times + pd.Timedelta(hours=5)
    hour = 2 * np.pi * local.hour.to_numpy() / 24
    day = 2 * np.pi * (local.dayofyear.to_numpy() - 1) / 365.25
    return pd.DataFrame({
        f"{prefix}_hour_sin": np.sin(hour), f"{prefix}_hour_cos": np.cos(hour),
        f"{prefix}_doy_sin": np.sin(day), f"{prefix}_doy_cos": np.cos(day),
    })


def _grid(frame: pd.DataFrame, start, end) -> pd.DataFrame:
    """Every hour present, so that a shift of k rows is a shift of k hours."""
    if frame.index.tz is None or frame.index.has_duplicates:
        raise ValueError("input times must be unique and timezone-aware")
    return frame.reindex(pd.date_range(start, end, freq="h", tz="UTC"))


def weather_state(weather: pd.DataFrame) -> pd.DataFrame:
    """The day-1 forecast for each hour: what was expected of hours up to T.

    It was published at least 17 h before its own hour, and exists both in the
    archive and live. It is a forecast, not an observation.
    """
    state = weather[[f"{name}_d1" for name in WEATHER_VARS]].copy()
    state.columns = list(WEATHER_VARS.values())
    u, v = wind_components(state["wind_speed_ms"], state.pop("wind_direction_deg"))
    state["wind_u_ms"], state["wind_v_ms"] = u, v
    return state


def _history(state: pd.DataFrame, prefix: str) -> pd.DataFrame:
    """Latest value, lags, rates of change and rolling statistics.

    Every operation looks backwards from the row's own hour.
    """
    columns = {}
    for name in state.columns:
        series = state[name]
        columns[f"{prefix}_{name}_lag_0h"] = series
        for k in LAGS:
            columns[f"{prefix}_{name}_lag_{k}h"] = series.shift(k)
        for k in CHANGES:
            columns[f"{prefix}_{name}_change_{k}h"] = (series - series.shift(k)) / k
    for name in ROLLED[prefix]:
        for window in WINDOWS:
            rolling = state[name].rolling(window, min_periods=(window + 1) // 2)
            for stat in ("mean", "std", "min", "max"):
                columns[f"{prefix}_{name}_roll_{window}h_{stat}"] = getattr(rolling, stat)()
    if "precipitation_mm" in state:
        for window in WINDOWS:
            # A partial total would understate rain, so all hours are required.
            columns[f"{prefix}_precipitation_mm_sum_{window}h"] = (
                state["precipitation_mm"].rolling(window, min_periods=window).sum())
    # Missingness: one flag per lag (all variables), and coverage per window.
    absent = state.isna().any(axis=1).astype("float64")
    for k in (0, *LAGS):
        columns[f"{prefix}_missing_lag_{k}h"] = absent.shift(k).fillna(1.0)
    for window in WINDOWS:
        columns[f"{prefix}_coverage_{window}h"] = (
            (1.0 - absent).rolling(window, min_periods=1).sum() / window)
    return pd.DataFrame(columns, index=state.index)


def issue_features(weather: pd.DataFrame, air: pd.DataFrame,
                   issue_times: pd.DatetimeIndex) -> pd.DataFrame:
    """One row per issue time T: calendar and everything known about the past.

    `wx_*` lags count back from T. `aq24_*` lags count back from T - 24 h, the
    newest CAMS hour treated as published.
    """
    start = issue_times.min() - HOUR * (max(LAGS) + max(WINDOWS) + AIR_DELAY_HOURS)
    end = issue_times.max()
    wx = _history(weather_state(_grid(weather, start, end)), "wx")
    air_grid = _grid(air, start, end)[list(AIR_VARS.values())]
    # Shifting the whole table by the delay makes row T describe hour T - 24.
    aq = _history(air_grid, "aq24").shift(AIR_DELAY_HOURS)
    flags = [c for c in aq.columns if "_missing_" in c]
    aq[flags] = aq[flags].fillna(1.0)
    calendar = _calendar(issue_times, "issue")
    calendar.index = issue_times
    out = pd.concat([calendar, wx.loc[issue_times], aq.loc[issue_times]], axis=1)
    out.index.name = "issue_time"
    return out.astype("float32")


def lead_days(issue_times: pd.DatetimeIndex, horizon: int) -> np.ndarray:
    """Freshest of previous_day1/2 published at T, per issue time."""
    target = issue_times + HOUR * horizon
    published = (target - HOUR * 24).floor("6h") + HOUR * GFS_PUBLICATION_DELAY_HOURS
    return np.where(published <= issue_times, 1, 2)


def horizon_features(weather: pd.DataFrame,
                     issue_times: pd.DatetimeIndex) -> pd.DataFrame:
    """One row per (T, h) for h = 1..24: the forecast for T+h published by T."""
    start = issue_times.min() - HOUR * 24
    grid = _grid(weather, start, issue_times.max() + HOUR * max(HORIZONS))
    columns = {f"{name}_d{d}": grid[f"{name}_d{d}"].to_numpy(dtype="float64")
               for name in WEATHER_VARS for d in LEADS}
    past_rain = grid["precipitation_d1"]
    now = grid.index.get_indexer(issue_times)
    temperature_now = columns["temperature_2m_d1"][now]
    total = np.zeros(len(issue_times))
    parts = []
    for h in HORIZONS:
        lead = lead_days(issue_times, h)
        values = {
            short: np.where(lead == 1, columns[f"{name}_d1"][now + h],
                            columns[f"{name}_d2"][now + h])
            for name, short in WEATHER_VARS.items()
        }
        u, v = wind_components(values["wind_speed_ms"], values.pop("wind_direction_deg"))
        total = total + values["precipitation_mm"]  # NaN once any hour is missing
        # The 24 h ending at T+h: hours up to T from the state, later ones above.
        before = (past_rain.rolling(24 - h, min_periods=24 - h).sum().to_numpy()[now]
                  if h < 24 else 0.0)
        part = pd.DataFrame({
            "issue_time": issue_times,
            "horizon_h": np.int16(h),
            "target_time": issue_times + HOUR * h,
            **{f"fc_{short}": value for short, value in values.items()},
            "fc_wind_u_ms": u,
            "fc_wind_v_ms": v,
            "fc_temperature_change_c": values["temperature_c"] - temperature_now,
            "fc_precipitation_mm_sum_to_target": total,
            "fc_precipitation_mm_sum_24h_to_target": before + total,
            "fc_lead_day": lead.astype("float64"),
            "fc_missing": np.isnan(np.column_stack(list(values.values()))).any(axis=1) * 1.0,
        })
        parts.append(pd.concat([part, _calendar(issue_times + HOUR * h, "valid")], axis=1))
    out = pd.concat(parts, ignore_index=True).sort_values(
        ["issue_time", "horizon_h"], ignore_index=True)
    numbers = out.columns.difference(["issue_time", "target_time", "horizon_h"])
    return out.astype({name: "float32" for name in numbers})


def model_table(issue: pd.DataFrame, horizon: pd.DataFrame) -> pd.DataFrame:
    """Join to one row per (T, h): the model input for training and inference."""
    return horizon.merge(issue, left_on="issue_time", right_index=True,
                         how="left", validate="many_to_one")


def feature_names(issue: pd.DataFrame, horizon: pd.DataFrame) -> list[str]:
    keys = ("issue_time", "target_time")
    return [*(c for c in horizon.columns if c not in keys), *issue.columns]
