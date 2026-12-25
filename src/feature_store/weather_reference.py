"""Build, validate and write rows of `weather_reference_hourly` (ERA5).

Writes from Windows: the group is a Hudi stream group, so the SDK sends rows to
Kafka and a job on Hopsworks writes the offline table. The SDK switches Kafka
hostname checking off when the server leaves the setting empty, so
WRITE_OPTIONS turns it back on; every insert must use it.
"""

from __future__ import annotations

import csv
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.data.backfill import VALID_RANGES
from src.feature_store.schemas import BY_NAME, deduplicate

GROUP = BY_NAME["weather_reference_hourly"]
CITY = "karachi"
ERA5_DELAY = timedelta(days=6)  # conservative reading of "about 5-6 days"

# CSV column -> feature group column
MEASURES = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "relative_humidity_pct",
    "precipitation": "precipitation_mm",
    "wind_speed_10m": "wind_speed_ms",
    "wind_direction_10m": "wind_direction_deg",
}
EXPECTED_UNITS = {
    "temperature_2m": "°C", "relative_humidity_2m": "%", "precipitation": "mm",
    "wind_speed_10m": "m/s", "wind_direction_10m": "°",
}
DESCRIPTIONS = {
    "city": "location identifier; Karachi, requested at 24.8607 N 67.0011 E",
    "temperature_c": "degrees Celsius, value at event_time",
    "relative_humidity_pct": "percent, value at event_time",
    "precipitation_mm": "millimetres, total of the hour ending at event_time",
    "wind_speed_ms": "metres per second at 10 m",
    "wind_direction_deg": "degrees the wind comes from, at 10 m",
    "event_time": "UTC hour of the value",
    "available_at": "UTC time the value could first be read",
    "available_at_estimated": "true when available_at is an estimate",
    "source": "dataset the row came from",
    "data_type": "reanalysis: modelled reference, not a measurement",
    "ingested_at": "UTC time the row was built for upload",
}
GROUP_DESCRIPTION = (
    "Hourly ERA5 reanalysis for Karachi via Open-Meteo (CC BY 4.0). Contains "
    "Copernicus Climate Change Service information. UTC."
)

WRITE_OPTIONS = {
    "kafka_producer_config": {
        "ssl.endpoint.identification.algorithm": "https",
        "enable.ssl.certificate.verification": True,
    }
}


class SchemaError(ValueError):
    pass


def check_units(units: dict[str, str]) -> None:
    for name, unit in EXPECTED_UNITS.items():
        if units.get(name) != unit:
            raise SchemaError(f"{name}: unit is {units.get(name)!r}, expected {unit!r}")


def build_rows(path: Path, start: datetime, hours: int, ingested_at: datetime) -> list[dict]:
    """Take `hours` consecutive rows from the ERA5 CSV, starting at `start`."""
    wanted = [start + timedelta(hours=i) for i in range(hours)]
    by_time = {}
    with open(path, encoding="utf-8", newline="") as handle:
        for line in csv.DictReader(handle):
            time = datetime.fromisoformat(line["time_utc"].replace("Z", "+00:00"))
            if time in wanted:
                by_time[time] = line
    missing = [t for t in wanted if t not in by_time]
    if missing:
        raise SchemaError(f"{len(missing)} requested hours are not in the dataset")
    rows = []
    for time in wanted:
        line = by_time[time]
        if any(line[name] == "" for name in MEASURES):
            raise SchemaError(f"missing value at {time.isoformat()}")
        rows.append(
            {
                "city": CITY,
                **{column: float(line[name]) for name, column in MEASURES.items()},
                "event_time": time,
                "available_at": time + ERA5_DELAY,
                "available_at_estimated": True,
                "source": line["source"],
                "data_type": line["data_type"],
                "ingested_at": ingested_at,
            }
        )
    return rows


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "double":
        return type(value) is float and math.isfinite(value)
    if kind == "string":
        return type(value) is str and value != ""
    if kind == "boolean":
        return type(value) is bool
    if kind == "timestamp":
        return isinstance(value, datetime) and value.utcoffset() == timedelta(0)
    raise SchemaError(f"unhandled type {kind}")


def validate_rows(rows: list[dict], expected: int) -> None:
    if len(rows) != expected:
        raise SchemaError(f"expected {expected} rows, got {len(rows)}")
    schema = GROUP.schema
    for row in rows:
        if set(row) != set(schema):
            raise SchemaError(f"columns differ: {sorted(set(row) ^ set(schema))}")
        for name, kind in schema.items():
            if not _type_ok(row[name], kind):
                raise SchemaError(f"{name}: {row[name]!r} is not a valid {kind}")
        for name, column in MEASURES.items():
            low, high = VALID_RANGES[name]
            if not low <= row[column] <= high:
                raise SchemaError(f"{column}: {row[column]} outside {low}..{high}")
        if row["data_type"] != "reanalysis":
            raise SchemaError("only reanalysis rows belong in this group")
        if row["available_at"] <= row["event_time"]:
            raise SchemaError("available_at must be after event_time")
    if len(deduplicate(rows, GROUP)) != len(rows):
        raise SchemaError("duplicate primary key and event time")
    times = [row["event_time"] for row in rows]
    if any(b - a != timedelta(hours=1) for a, b in zip(times, times[1:])):
        raise SchemaError("rows are not consecutive hours")


def to_frame(rows: list[dict], group=GROUP):
    import pandas as pd

    frame = pd.DataFrame(rows, columns=list(group.schema))
    for name, kind in group.schema.items():
        if kind == "timestamp":
            frame[name] = pd.to_datetime(frame[name], utc=True).astype("datetime64[us, UTC]")
    return frame


def features(feature_class, spec=GROUP, descriptions=DESCRIPTIONS) -> list:
    return [
        feature_class(name=name, type=kind, description=descriptions[name])
        for name, kind in spec.schema.items()
    ]


def get_or_create_group(
    feature_store, feature_class, spec=GROUP,
    description=GROUP_DESCRIPTION, descriptions=DESCRIPTIONS,
):
    """Return (group, existed). Refuses to reuse a group with a different shape."""
    listed = feature_store.get_feature_groups() or []
    for entry in listed:
        if getattr(entry, "name", None) == spec.name and entry.version == spec.version:
            # Listed entries carry no columns or key; fetch the full group.
            group = feature_store.get_feature_group(spec.name, version=spec.version)
            actual = {f.name: f.type for f in group.features}
            if actual != spec.schema:
                raise SchemaError("existing group has a different schema; not changing it")
            if list(group.primary_key) != list(spec.primary_key) or group.online_enabled:
                raise SchemaError("existing group has a different key or is online")
            return group, True
    group = feature_store.create_feature_group(
        name=spec.name,
        version=spec.version,
        description=description,
        primary_key=list(spec.primary_key),
        event_time="event_time",
        online_enabled=False,
        time_travel_format="HUDI",
        statistics_config=False,
        features=features(feature_class, spec, descriptions),
    )
    return group, False


def insert_rows(group, rows: list[dict]):
    """Upsert, waiting for the offline job. Same rows again update, not append."""
    validate_rows(rows, len(rows))
    options = {k: dict(v) for k, v in WRITE_OPTIONS.items()}
    return group.insert(to_frame(rows), operation="upsert", wait=True, write_options=options)


def compare(
    expected: list[dict], actual: list[dict], spec=GROUP, ignore: tuple[str, ...] = ()
) -> list[str]:
    """Differences between local rows and rows read back, matched by time."""
    problems = []
    if len(actual) != len(expected):
        problems.append(f"row count {len(actual)}, expected {len(expected)}")
    by_time = {_utc(row["event_time"]): row for row in actual}
    if len(by_time) != len(actual):
        problems.append("duplicate event times")
    for row in expected:
        other = by_time.get(row["event_time"])
        if other is None:
            problems.append(f"missing {row['event_time'].isoformat()}")
            continue
        for name, kind in spec.schema.items():
            if name in ignore:
                continue
            a, b = row[name], other.get(name)
            if kind == "double":
                same = b is not None and math.isclose(a, float(b), abs_tol=1e-9)
            elif kind == "timestamp":
                same = b is not None and _utc(b) == a
            else:
                same = a == b
            if not same:
                problems.append(f"{name} at {row['event_time'].isoformat()}: {a!r} != {b!r}")
    return problems


def _utc(value: datetime) -> datetime:
    # The query service returns UTC timestamps without a timezone.
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
