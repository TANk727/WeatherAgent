"""Write live rows once each.

A (city, provider, event_time) already stored is skipped, so `available_at`
keeps the first time the value was seen.

The hourly slot is the UTC clock hour of `available_at` (when this pipeline
fetched the value), not of `event_time` (the provider's own timestamp), so a
delayed observation still counts for the hour in which it was stored.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from src.feature_store import ingestion as ing
from src.feature_store import jobs
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import deduplicate
from src.data.live import CITY, GROUP, MAX_AGE
from src.data.openmeteo import FORECAST_MODELS

# Providers that must be stored for an hour to be complete. Not AQICN.
REQUIRED = frozenset({
    "openweather_current", "openweather_air_pollution", "openmeteo_cams_global",
    *(f"openmeteo_{model}" for model in FORECAST_MODELS),
})

DESCRIPTION = (
    "Current modelled weather and air quality for Karachi from OpenWeather and "
    "Open-Meteo (CC BY 4.0; contains Copernicus information). Not measurements. UTC."
)
DESCRIPTIONS = {
    name: {
        "openweather_aqi_1to5": "OpenWeather's own 1-5 scale; not the US AQI",
        "us_aqi": "US EPA AQI 0-500, modelled (CAMS)",
        "provider": "provider and product the row came from",
        "precipitation_mm": "millimetres in the preceding hour; empty if not reported",
        "event_time": "UTC time given by the provider",
        "available_at": "UTC time this pipeline first fetched the value",
    }.get(name, name.replace("_ugm3", " in micrograms per cubic metre").replace("_", " "))
    for name in GROUP.schema
}


def to_frame(rows: list[dict]):
    import pandas as pd

    frame = pd.DataFrame(rows, columns=list(GROUP.schema))
    for name, kind in GROUP.schema.items():
        if kind == "timestamp":
            frame[name] = pd.to_datetime(frame[name], utc=True).astype("datetime64[us, UTC]")
        elif kind == "double":
            frame[name] = frame[name].astype("float64")
        elif kind == "int":
            frame[name] = frame[name].astype("Int32")
    return frame


def _plain(value):
    """None for every kind of empty value the query service may return."""
    if value is None or type(value).__name__ == "NAType":
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def key(row: dict) -> tuple:
    return row["provider"], wr._utc(row["event_time"])


def differences(sent: list[dict], stored: list[dict]) -> list[str]:
    by_key = {key(row): row for row in stored}
    problems = [] if len(by_key) == len(stored) else ["duplicate keys stored"]
    for row in sent:
        other = by_key.get(key(row))
        if other is None:
            problems.append(f"{row['provider']}: not stored")
            continue
        for name, kind in GROUP.schema.items():
            a, b = row[name], _plain(other.get(name))
            if a is None or b is None:
                same = a is None and b is None
            elif kind == "timestamp":
                same = wr._utc(b) == a
            elif kind in ("double", "int"):
                same = math.isclose(a, float(b), abs_tol=1e-9)
            else:
                same = a == b
            if not same:
                problems.append(f"{row['provider']}.{name} differs")
    return problems


def slot_start(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def completed(store, now: datetime, sleep: Callable = time.sleep) -> set[str]:
    """Providers already stored in the UTC hour of `now`. Creates nothing."""
    if not any(e.name == GROUP.name and e.version == GROUP.version
               for e in store.get_feature_groups() or []):
        return set()
    group = store.get_feature_group(GROUP.name, version=GROUP.version)
    start = slot_start(now)
    # A reading older than MAX_AGE is never stored, which bounds the query.
    stored = ing.read_remote(group, True, sleep, since=start - MAX_AGE)
    return {
        row["provider"] for row in stored
        if row["city"] == CITY and row["provider"] in REQUIRED
        and start <= wr._utc(row["available_at"]) < start + timedelta(hours=1)
    }


def write(store, feature_class, rows: list[dict], sleep: Callable = time.sleep) -> dict:
    group, existed = wr.get_or_create_group(store, feature_class, GROUP, DESCRIPTION, DESCRIPTIONS)
    jobs.recover(group, existed, sleep)
    # Only rows as old as the oldest one being written can share a key with it.
    since = min(row["event_time"] for row in rows)
    stored = ing.read_remote(group, existed, sleep, since=since)
    known = {key(row) for row in stored}
    new = [row for row in deduplicate(rows, GROUP) if key(row) not in known]
    result = {"already_stored": len(rows) - len(new), "inserted": len(new),
              "rows_in_window": len(stored), "problems": []}
    if not new:
        return result
    options = {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}

    def present() -> bool:
        found = {key(row) for row in ing.read_remote(group, True, sleep, since=since)}
        return all(key(row) in found for row in new)

    jobs.insert(group, to_frame(new), options, sleep, present)
    after = ing.read_remote(group, True, sleep, since=since)
    result.update(rows_in_window=len(after), problems=differences(new, after))
    return result
