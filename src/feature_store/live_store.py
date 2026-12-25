"""Write live rows once each.

A (city, provider, event_time) already stored is skipped, so `available_at`
keeps the first time the value was seen.
"""

from __future__ import annotations

import math
import time
from typing import Callable

from src.feature_store import ingestion as ing
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import deduplicate
from src.data.live import GROUP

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


def write(store, feature_class, rows: list[dict], sleep: Callable = time.sleep) -> dict:
    group, existed = wr.get_or_create_group(store, feature_class, GROUP, DESCRIPTION, DESCRIPTIONS)
    stored = ing.read_remote(group, existed, sleep)
    known = {key(row) for row in stored}
    new = [row for row in deduplicate(rows, GROUP) if key(row) not in known]
    result = {"already_stored": len(rows) - len(new), "inserted": len(new),
              "total_rows": len(stored), "problems": []}
    if not new:
        return result
    options = {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}
    group.insert(to_frame(new), operation="upsert", wait=True, write_options=options)
    after = ing.read_remote(group, True, sleep)
    result.update(total_rows=len(after), problems=differences(new, after))
    return result
