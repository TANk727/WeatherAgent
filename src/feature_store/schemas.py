"""Proposed feature group schemas. Declarations only: nothing is created remotely.

Every group has `event_time` (UTC) plus the common metadata columns. Hopsworks
adds event_time to the offline primary key and overwrites by primary key
online, so event_time must never change once a row is written.

`available_at` is when the value could first have been read. Point-in-time
selection must filter on it (available_at <= issue time); a fixed time buffer
is not enough.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

# name -> type
COMMON = {
    "event_time": "timestamp",
    "available_at": "timestamp",
    "available_at_estimated": "boolean",
    "source": "string",
    "data_type": "string",  # reanalysis, modelled, measured, forecast, derived
    "ingested_at": "timestamp",
}

WEATHER = {
    "temperature_c": "double",
    "relative_humidity_pct": "double",
    "precipitation_mm": "double",
    "wind_speed_ms": "double",
    "wind_direction_deg": "double",
}
POLLUTANTS = {
    f"{name}_ugm3": "double"
    for name in ("pm2_5", "pm10", "no2", "so2", "co", "o3")
}


@dataclass(frozen=True)
class FeatureGroup:
    name: str
    version: int
    primary_key: tuple[str, ...]
    columns: dict[str, str]
    covers: str
    online: bool = False  # offline only unless the app needs low latency

    @property
    def schema(self) -> dict[str, str]:
        return {**self.columns, **COMMON}


GROUPS = (
    FeatureGroup(
        "weather_reference_hourly", 1, ("city", "event_time"),
        {"city": "string", **WEATHER},
        "Historical weather (ERA5 reanalysis)",
    ),
    FeatureGroup(
        "air_quality_reference_hourly", 1, ("city", "event_time"),
        {"city": "string", "us_aqi": "double", "uv_index": "double", **POLLUTANTS},
        "Historical and recent CAMS modelled air quality",
    ),
    FeatureGroup(
        "live_modelled_conditions", 1, ("city", "provider", "event_time"),
        {"city": "string", "provider": "string", **WEATHER,
         "openweather_aqi_1to5": "int", "us_aqi": "double",
         "uv_index": "double", **POLLUTANTS},
        "Live modelled weather and air quality (OpenWeather, Open-Meteo)",
    ),
    FeatureGroup(
        "station_measurements", 1, ("station_id", "event_time"),
        {"station_id": "string", "us_aqi": "double", "pm2_5_us_aqi": "double",
         "pm10_us_aqi": "double", "pm2_5_ugm3": "double"},
        "Measured station readings (needs provider permission to store AQICN)",
    ),
    FeatureGroup(
        "forecast_inputs_hourly", 1, ("city", "model", "lead_day", "event_time"),
        {"city": "string", "model": "string", "lead_day": "int", **WEATHER},
        "Archived and live forecast inputs; event_time is the valid time",
    ),
    FeatureGroup(
        "engineered_features", 1,
        ("city", "feature_set", "horizon_h", "event_time"),
        {"city": "string", "feature_set": "string", "horizon_h": "int",
         "target_time": "timestamp", "features_json": "string"},
        "Model inputs per issue time (event_time) and horizon 1-24",
    ),
    FeatureGroup(
        "forecast_ledger", 1, ("forecast_id",),
        {"forecast_id": "string", "model_name": "string", "model_version": "int",
         "metric": "string", "horizon_h": "int", "target_time": "timestamp",
         "predicted": "double", "actual": "double", "actual_source": "string",
         "scored_at": "timestamp"},
        "Every forecast, later completed with its reference value",
    ),
    FeatureGroup(
        "agent_events", 1, ("event_id",),
        {"event_id": "string", "agent": "string", "action": "string",
         "status": "string", "latency_ms": "int", "error_type": "string",
         "error_message": "string"},
        "Agent call and failure logs (status distinguishes them)",
    ),
    FeatureGroup(
        "drift_metrics", 1, ("model_version", "feature", "metric", "event_time"),
        {"model_version": "int", "feature": "string", "metric": "string",
         "value": "double", "threshold": "double", "breached": "boolean"},
        "Drift logs; event_time is the end of the window",
    ),
)
BY_NAME = {group.name: group for group in GROUPS}


def forecast_id(model_name: str, model_version: int, issued: datetime,
                target: datetime, metric: str) -> str:
    """Deterministic, so re-running a forecast job updates instead of adding."""
    if issued.utcoffset() is None or target.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    text = "|".join(
        (model_name, str(model_version), str(int(issued.timestamp())),
         str(int(target.timestamp())), metric)
    )
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def deduplicate(rows: list[dict], group: FeatureGroup) -> list[dict]:
    """Keep the latest row per primary key and event time before an insert."""
    keys = dict.fromkeys((*group.primary_key, "event_time"))
    latest: dict[tuple, dict] = {}
    for row in rows:
        if any(row.get(k) is None for k in keys):
            raise ValueError(f"{group.name}: a key column is missing")
        latest[tuple(row[k] for k in keys)] = row
    return list(latest.values())
