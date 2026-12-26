"""Engineered model inputs in Hopsworks: one table per grain, no targets.

`engineered_issue_features`: one row per issue time T.
`engineered_horizon_features`: one row per (T, horizon).
`event_time` is T in both, so they join on (city, feature_set, event_time).
Targets are not stored: they are rebuilt from the reference groups.

A stored (key, T) is never rewritten. Rows are uploaded only if they are not
stored, then read back and compared.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Callable

import numpy as np
import pandas as pd

from src.feature_store import ingestion as ing
from src.feature_store import jobs
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import COMMON, FeatureGroup
from src.forecasting import features, live_inputs

CITY = wr.CITY
FEATURE_SET = "gfs_seamless_v1"  # change it when a feature changes meaning
SOURCE = "open-meteo gfs_seamless previous runs and cams_global"
# Each commit rewrites a data file and keeps the old one, so upload once a day.
BATCH_HOURS = 24
# Missing hours are rebuilt from the Open-Meteo archives, so a gap of up to a
# week (skipped or failed runs) heals by itself.
LOOKBACK_HOURS = 168
# One query over the whole horizon table exceeds the query service's deadline.
CHUNK = pd.Timedelta(days=60)
# The query service fails now and then; a read is repeated before giving up.
READ_ATTEMPTS = 3


class FeatureError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def specs() -> tuple[FeatureGroup, FeatureGroup]:
    """(issue, horizon) groups. Columns come from the feature builder itself."""
    times = pd.date_range("2025-01-01", periods=1, freq="h", tz="UTC")
    weather = pd.DataFrame(
        {f"{n}_d{d}": np.nan for n in features.WEATHER_VARS for d in features.LEADS}, index=times)
    air = pd.DataFrame({n: np.nan for n in features.AIR_VARS.values()}, index=times)
    issue = features.issue_features(weather, air, times)
    horizon = features.horizon_features(weather, times)
    values = [c for c in horizon.columns if c not in ("issue_time", "horizon_h", "target_time")]
    keys = {"city": "string", "feature_set": "string"}
    return (
        FeatureGroup(
            "engineered_issue_features", 1, ("city", "feature_set"),
            {**keys, **{c: "float" for c in issue.columns}},
            "Model inputs known at issue time (event_time)"),
        FeatureGroup(
            "engineered_horizon_features", 1, ("city", "feature_set", "horizon_h"),
            {**keys, "horizon_h": "int", "target_time": "timestamp",
             **{c: "float" for c in values}},
            "Forecast inputs per issue time (event_time) and horizon 1-24"),
    )


def _descriptions(spec: FeatureGroup) -> dict[str, str]:
    special = {
        "event_time": "issue time T, UTC",
        "available_at": "T: every input was readable then, by estimated delays",
        "target_time": "UTC hour being forecast",
        "horizon_h": "hours from T to target_time",
        "ingested_at": "UTC time the row was built",
    }
    return {name: special.get(name, name.replace("_", " ")) for name in spec.schema}


def to_frames(issue: pd.DataFrame, horizon: pd.DataFrame,
              ingested_at: datetime) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Builder output as the two groups' rows, with their exact types."""
    issue = issue.rename_axis("event_time").reset_index()
    horizon = horizon.rename(columns={"issue_time": "event_time"})
    out = []
    for spec, data in zip(specs(), (issue, horizon)):
        columns = {
            "city": CITY, "feature_set": FEATURE_SET, "available_at": data["event_time"],
            "available_at_estimated": True, "source": SOURCE, "data_type": "derived",
            "ingested_at": pd.Timestamp(ingested_at).floor("s"),
        }
        frame = data.assign(**{k: v for k, v in columns.items()})[list(spec.schema)]
        types = {name: {"float": "float32", "int": "int32",
                        "timestamp": "datetime64[us, UTC]"}.get(kind)
                 for name, kind in spec.schema.items()}
        frame = frame.astype({k: v for k, v in types.items() if v}).reset_index(drop=True)
        if frame.duplicated(_keys(spec)).any():
            raise FeatureError(f"{spec.name}: duplicate keys")
        out.append(frame)
    return out[0], out[1]


def _keys(spec: FeatureGroup) -> list[str]:
    return list(dict.fromkeys((*spec.primary_key, "event_time")))


def _utc(frame: pd.DataFrame) -> pd.DataFrame:
    """The query service returns UTC timestamps without a timezone."""
    for name in frame.columns:
        if COMMON.get(name) == "timestamp" or name == "target_time":
            frame[name] = pd.to_datetime(frame[name], utc=True).astype("datetime64[us, UTC]")
    return frame


def read(group, spec: FeatureGroup, existed: bool, since, until,
         columns: list[str] | None = None, sleep: Callable = time.sleep) -> pd.DataFrame:
    """Stored rows with since <= event_time <= until. Errors are raised."""
    empty = pd.DataFrame(columns=columns or list(spec.schema))
    if not existed:
        return empty
    ing.wait_for_jobs(group, sleep)
    if not any(e.final_status == "SUCCEEDED" for e in ing.executions(group)):
        return empty
    when = group.get_feature("event_time")
    parts, start = [], since
    while start <= until:
        end = min(start + CHUNK - features.HOUR, until)
        query = group.select(columns) if columns else group.select_all()
        query = query.filter((when >= start) & (when <= end))
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                parts.append(query.read())
                break
            except Exception:  # SDK raises many types
                if attempt == READ_ATTEMPTS:
                    raise
                sleep(30 * attempt)
        start = end + features.HOUR
    filled = [part for part in parts if len(part)]
    return _utc(pd.concat(filled, ignore_index=True)) if filled else empty


def differences(sent: pd.DataFrame, stored: pd.DataFrame, spec: FeatureGroup,
                ignore: tuple[str, ...] = ()) -> list[str]:
    """Compare every sent row with what was read back."""
    keys = _keys(spec)
    if stored.duplicated(keys).any():
        return ["duplicate keys stored"]
    merged = sent[keys].merge(stored, on=keys, how="left", indicator=True)
    missing = int((merged["_merge"] != "both").sum())
    if missing:
        return [f"{missing} rows not stored"]
    problems = []
    for name, kind in spec.schema.items():
        if name in keys or name in ignore:
            continue
        a, b = sent[name].to_numpy(), merged[name].to_numpy()
        if kind == "float":
            same = np.isclose(a.astype("float64"), b.astype("float64"),
                              rtol=1e-6, atol=1e-6, equal_nan=True)
        else:
            same = (sent[name] == merged[name]).to_numpy()
        if not same.all():
            problems.append(f"{name}: {int((~same).sum())} values differ")
    return problems


def write(store, feature_class, spec: FeatureGroup, frame: pd.DataFrame,
          sleep: Callable = time.sleep) -> dict:
    """Upload what is missing in one insert (one job), then verify it."""
    group, existed = wr.get_or_create_group(
        store, feature_class, spec, spec.covers, _descriptions(spec))
    since, until = frame["event_time"].min(), frame["event_time"].max()
    keys = _keys(spec)
    jobs.recover(group, existed, sleep)
    stored = read(group, spec, existed, since, until, keys, sleep)
    known = pd.MultiIndex.from_frame(stored[keys]) if len(stored) else None
    new = frame if known is None else frame[~pd.MultiIndex.from_frame(frame[keys]).isin(known)]
    result = {"group": spec.name, "inserted": len(new),
              "already_stored": len(frame) - len(new), "problems": []}
    if len(new):
        options = {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}

        def present() -> bool:
            found = read(group, spec, True, since, until, keys, sleep)
            sent = pd.MultiIndex.from_frame(new[keys])
            return bool(len(found)) and bool(sent.isin(pd.MultiIndex.from_frame(found[keys])).all())

        jobs.insert(group, new, options, sleep, present)
        after = read(group, spec, True, since, until, None, sleep)
        result["problems"] = differences(new.reset_index(drop=True), after, spec)
    return result


def existing(store, spec: FeatureGroup):
    """The group if it has been created, else None. Creates nothing."""
    if any(e.name == spec.name and e.version == spec.version
           for e in store.get_feature_groups() or []):
        return store.get_feature_group(spec.name, version=spec.version)
    return None


def missing_hours(store, since: pd.Timestamp, until: pd.Timestamp,
                  sleep: Callable = time.sleep) -> pd.DatetimeIndex | None:
    """Hours lacking an issue row or any of the 24 horizon rows.

    None if the groups do not exist: the history upload creates them.
    """
    wanted = pd.date_range(since, until, freq="h")
    complete = set(wanted)
    for spec, rows in zip(specs(), (1, len(features.HORIZONS))):
        group = existing(store, spec)
        if group is None:
            return None
        stored = read(group, spec, True, since, until, _keys(spec), sleep)
        stored = stored[stored["feature_set"] == FEATURE_SET]
        counts = stored["event_time"].value_counts()
        complete &= set(counts[counts >= rows].index)
    return wanted[~wanted.isin(list(complete))]


def usable_hours(issue: pd.DataFrame, horizon: pd.DataFrame) -> pd.DatetimeIndex:
    """Hours whose newest inputs all arrived. Others are retried later, not stored."""
    fine = issue[(issue["wx_missing_lag_0h"] == 0) & (issue["aq24_missing_lag_0h"] == 0)].index
    complete = horizon.groupby("issue_time")["fc_missing"].max() == 0
    return fine.intersection(complete[complete].index)


def update(store, feature_class, lat: float, lon: float, now: datetime | None = None,
           since: pd.Timestamp | None = None, load: Callable = live_inputs.load_live,
           sleep: Callable = time.sleep, min_hours: int = BATCH_HOURS) -> str:
    """Build and store the hours missing up to the current one. Returns a summary.

    Nothing is uploaded until `min_hours` hours are missing. Nothing is kept on
    the machine in between: the batch is rebuilt from the provider archives,
    each hour using only what was published by its own issue time.
    """
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    until = now.floor("h")
    since = since if since is not None else until - features.HOUR * (LOOKBACK_HOURS - 1)
    hours = missing_hours(store, since, until, sleep)
    if hours is None:
        return "engineered groups not created; run scripts/ingest_features.py"
    if not len(hours):
        return f"engineered features up to date to {until:%Y-%m-%d %H}:00 UTC"
    if len(hours) < min_hours:
        return f"engineered features: {len(hours)} hours pending, uploaded at {min_hours}"
    past = live_inputs.PAST_DAYS + (until - hours.min()).days + 1
    weather, air = load(lat, lon, past_days=past)
    issue = features.issue_features(weather, air, hours)
    horizon = features.horizon_features(weather, hours)
    good = usable_hours(issue, horizon)
    skipped = len(hours) - len(good)
    if not len(good):
        return f"engineered features: {skipped} hours lack current inputs; nothing stored"
    frames = to_frames(issue.loc[good], horizon[horizon["issue_time"].isin(good)], now)
    results, errors = [], []
    for spec, frame in zip(specs(), frames):
        # One group failing must not leave the other unwritten.
        try:
            results.append(write(store, feature_class, spec, frame, sleep))
        except jobs.JobFailed:
            raise
        except Exception as exc:  # SDK raises many types
            errors.append(f"{spec.name}: {type(exc).__name__}: {str(exc)[:200]}")
    if errors:
        raise FeatureError(f"upload not verified: {'; '.join(errors)}")
    problems = [p for r in results for p in r["problems"]]
    if problems:
        raise FeatureError(f"read-back differs: {problems[:3]}")
    unfinished = missing_hours(store, since, until, sleep).intersection(good)
    if len(unfinished):
        raise FeatureError(f"incomplete upload: {len(unfinished)} hours still lack rows, "
                           f"first {unfinished.min():%Y-%m-%d %H}:00 UTC")
    return (f"engineered features: {results[0]['inserted']} issue rows, "
            f"{results[1]['inserted']} horizon rows added, {skipped} hours skipped")
