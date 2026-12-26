"""Training tables rebuilt from Hopsworks. No local CSV or model file is read.

Stored hours are placed on a complete hourly grid. A missing hour stays empty
and is flagged as missing; nothing is filled. Targets are rebuilt from the
reference groups, and only labels readable at `now` are kept.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from src.data.splits import TRAIN_START
from src.feature_store import engineered, ingestion
from src.feature_store.schemas import COMMON
from src.forecasting import dataset, features, lstm

HISTORY_START = pd.Timestamp("2024-01-01", tz="UTC")
# SARIMAX history exogenous values: the day-1 forecast of each hour, which the
# issue features already hold as their lag_0h columns.
HISTORY_EXOG = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
                "wind_speed_ms", "wind_u_ms", "wind_v_ms")


class DataError(RuntimeError):
    pass


@dataclass
class Frames:
    issue: pd.DataFrame  # indexed by hourly issue time
    horizon: pd.DataFrame  # (issue_time, horizon_h) in order
    targets: pd.DataFrame  # same rows as horizon
    reference: pd.DataFrame  # hourly labels, indexed by hour
    stored_hours: int

    @property
    def history_exog(self) -> pd.DataFrame:
        out = self.issue[[f"wx_{n}_lag_0h" for n in HISTORY_EXOG]]
        return out.set_axis([f"fc_{n}" for n in HISTORY_EXOG], axis=1)


def horizon_columns() -> list[str]:
    """The horizon features in the builder's order, which models depend on."""
    spec = engineered.specs()[1]
    empty = pd.DataFrame(
        np.nan, index=pd.date_range("2025-01-01", periods=1, freq="h", tz="UTC"),
        columns=[f"{n}_d{d}" for n in features.WEATHER_VARS for d in features.LEADS])
    built = features.horizon_features(empty, empty.index)
    names = [c for c in built.columns if c not in ("issue_time", "horizon_h", "target_time")]
    if not set(names) <= set(spec.schema):
        raise DataError("the stored horizon group lacks features the code builds")
    return names


def on_grid(issue: pd.DataFrame, horizon: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Every hour from the first to the last stored one, with all 24 horizons."""
    issue = issue.set_index("event_time").sort_index()
    if issue.index.has_duplicates or horizon.duplicated(["event_time", "horizon_h"]).any():
        raise DataError("duplicate stored keys")
    issue = issue.drop(columns=[c for c in ("city", "feature_set", *COMMON) if c in issue])
    times = pd.date_range(issue.index.min(), issue.index.max(), freq="h")
    issue = issue.reindex(times).astype("float32")
    issue.index.name = "issue_time"
    for column in issue.columns:
        if "_missing_" in column:
            issue[column] = issue[column].fillna(1.0)

    names = horizon_columns()
    full = pd.MultiIndex.from_product([times, features.HORIZONS],
                                      names=["event_time", "horizon_h"])
    horizon = (horizon.set_index(["event_time", "horizon_h"])[names]
               .reindex(full).reset_index())
    horizon = horizon.rename(columns={"event_time": "issue_time"})
    horizon["target_time"] = (horizon["issue_time"]
                              + pd.to_timedelta(horizon["horizon_h"], unit="h"))
    horizon["fc_missing"] = horizon["fc_missing"].fillna(1.0)
    horizon["horizon_h"] = horizon["horizon_h"].astype("int16")
    return issue, horizon[["issue_time", "horizon_h", "target_time", *names]].astype(
        {name: "float32" for name in names})


def labels(weather: pd.DataFrame, air: pd.DataFrame, now: pd.Timestamp
           ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(era5, cams) in the provider's column names, readable labels only."""
    out = []
    for frame, data, delay_of in ((weather, ingestion.WEATHER, "temperature_c"),
                                  (air, ingestion.AIR_QUALITY, "us_aqi")):
        frame = frame.copy()
        frame.index = pd.to_datetime(frame.pop("event_time"), utc=True)
        frame = frame.sort_index()
        if frame.index.has_duplicates:
            raise DataError(f"{data.spec.name}: duplicate hours")
        readable = frame.index + dataset.LABEL_DELAY[delay_of] <= now
        out.append(frame.loc[readable, list(data.measures.values())]
                   .rename(columns={v: k for k, v in data.measures.items()})
                   .astype("float64"))
    return out[0], out[1]


def build(issue: pd.DataFrame, horizon: pd.DataFrame, weather: pd.DataFrame,
          air: pd.DataFrame, now: pd.Timestamp) -> Frames:
    """Frames from the four stored tables."""
    stored = len(issue)
    issue, horizon = on_grid(issue, horizon)
    era5, cams = labels(weather, air, now)
    targets = dataset.add_targets(horizon, era5, cams)
    reference = era5.rename(columns=features.WEATHER_VARS).join(
        dataset.air_inputs(cams)[list(dataset.AIR_TARGETS)], how="outer")
    reference["wind_u_ms"], reference["wind_v_ms"] = features.wind_components(
        reference["wind_speed_ms"], reference["wind_direction_deg"])
    return Frames(issue, horizon, targets, reference, stored)


def issue_columns(forest_features: dict) -> list[str]:
    """The issue-time columns any model needs."""
    horizon = {"horizon_h", *horizon_columns()}
    wanted = dict.fromkeys(lstm.SEQUENCE)
    for names in forest_features.values():
        wanted.update(dict.fromkeys(n for n in names if n not in horizon))
    return list(wanted)


def fetch(store, forest_features: dict, now: pd.Timestamp,
          sleep: Callable = time.sleep, log: Callable = print) -> Frames:
    """Read the four groups. Creates, inserts and reruns nothing."""
    started = time.perf_counter()
    parts = []
    for spec, columns in zip(engineered.specs(), (issue_columns(forest_features),
                                                  horizon_columns())):
        group = engineered.existing(store, spec)
        if group is None:
            raise DataError(f"{spec.name} does not exist")
        keys = ["feature_set", "event_time"]
        if "horizon_h" in spec.primary_key:
            keys.append("horizon_h")
        stored = engineered.read(group, spec, True, max(HISTORY_START, pd.Timestamp(TRAIN_START)
                                 - features.HOUR * 24 * 21), now.floor("h"),
                                 [*keys, *columns], sleep)
        stored = stored[stored["feature_set"] == engineered.FEATURE_SET]
        if stored.empty:
            raise DataError(f"{spec.name}: no rows")
        parts.append(stored.drop(columns="feature_set"))
        log(f"read {spec.name}: {len(stored)} rows, {time.perf_counter() - started:.0f} s")
    for data in (ingestion.WEATHER, ingestion.AIR_QUALITY):
        group = store.get_feature_group(data.spec.name, version=data.spec.version)
        rows = pd.DataFrame(ingestion.read_remote(group, True, sleep,
                                                  HISTORY_START.to_pydatetime()))
        if rows.empty:
            raise DataError(f"{data.spec.name}: no rows")
        parts.append(rows)
        log(f"read {data.spec.name}: {len(rows)} rows, {time.perf_counter() - started:.0f} s")
    return build(*parts, now)
