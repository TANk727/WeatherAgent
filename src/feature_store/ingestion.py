"""Resumable upload of the two historical reference datasets.

The server is the record of progress: each run reads what is stored, uploads
only the rows that are missing, and reads again to verify. Stored rows are
never rewritten; a stored row that differs from the local one stops the run.
"""

from __future__ import annotations

import csv
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from src.data.backfill import VALID_RANGES
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import BY_NAME, FeatureGroup, deduplicate

# ingested_at records when a row was built, so it differs between runs.
IGNORE = ("ingested_at",)
FINISHED_STATES = {"FINISHED", "FAILED", "KILLED", "FRAMEWORK_FAILURE",
                   "APP_MASTER_START_FAILED", "INITIALIZATION_FAILED"}

# The CAMS archive's publication times are not verified. 24 h is a cautious
# estimate, always flagged; it must not be read as observed availability.
CAMS_DELAY_ESTIMATE = timedelta(hours=24)


class IngestionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Dataset:
    spec: FeatureGroup
    csv_name: str
    measures: dict[str, str]  # CSV column -> feature group column
    units: dict[str, str]
    delay: timedelta
    data_type: str
    description: str
    descriptions: dict[str, str]


_MICRO = "μg/m³"
_CAMS_MEASURES = {
    "us_aqi": "us_aqi", "uv_index": "uv_index", "pm2_5": "pm2_5_ugm3",
    "pm10": "pm10_ugm3", "nitrogen_dioxide": "no2_ugm3",
    "sulphur_dioxide": "so2_ugm3", "carbon_monoxide": "co_ugm3", "ozone": "o3_ugm3",
}
_CAMS_DESCRIPTIONS = {
    **{k: wr.DESCRIPTIONS[k] for k in ("city", "event_time", "source", "ingested_at")},
    "us_aqi": "US EPA AQI 0-500 from modelled concentrations",
    "uv_index": "UV index (dimensionless)",
    **{c: f"micrograms per cubic metre, modelled ({n})"
       for n, c in _CAMS_MEASURES.items() if c.endswith("_ugm3")},
    "available_at": "estimated UTC time readable: event_time + 24 h, unverified",
    "available_at_estimated": "true: CAMS publication time is not verified",
    "data_type": "modelled: CAMS global model output, not a measurement",
}

WEATHER = Dataset(
    wr.GROUP, "era5_weather_hourly.csv", wr.MEASURES, wr.EXPECTED_UNITS,
    wr.ERA5_DELAY, "reanalysis", wr.GROUP_DESCRIPTION, wr.DESCRIPTIONS,
)
AIR_QUALITY = Dataset(
    BY_NAME["air_quality_reference_hourly"], "cams_air_quality_hourly.csv",
    _CAMS_MEASURES,
    {"us_aqi": "USAQI", "uv_index": "",
     **{n: _MICRO for n, c in _CAMS_MEASURES.items() if c.endswith("_ugm3")}},
    CAMS_DELAY_ESTIMATE, "modelled",
    "Hourly CAMS global model air quality for Karachi via Open-Meteo "
    "(CC BY 4.0). Contains Copernicus Atmosphere Monitoring Service "
    "information. Not measurements. UTC.",
    _CAMS_DESCRIPTIONS,
)
DATASETS = (WEATHER, AIR_QUALITY)


def load_rows(dataset: Dataset, path: Path, units: dict[str, str],
              ingested_at: datetime) -> list[dict]:
    """Every row of the CSV, validated. Nothing is filled, dropped or altered."""
    for name, unit in dataset.units.items():
        if units.get(name) != unit:
            raise wr.SchemaError(f"{name}: unit is {units.get(name)!r}, expected {unit!r}")
    rows = []
    with open(path, encoding="utf-8", newline="") as handle:
        for line in csv.DictReader(handle):
            when = datetime.fromisoformat(line["time_utc"].replace("Z", "+00:00"))
            if any(line[name] == "" for name in dataset.measures):
                raise wr.SchemaError(f"missing value at {when.isoformat()}")
            rows.append({
                "city": wr.CITY,
                **{col: float(line[name]) for name, col in dataset.measures.items()},
                "event_time": when,
                "available_at": when + dataset.delay,
                "available_at_estimated": True,
                "source": line["source"],
                "data_type": line["data_type"],
                "ingested_at": ingested_at,
            })
    validate(dataset, rows)
    return rows


def validate(dataset: Dataset, rows: list[dict]) -> None:
    if not rows:
        raise wr.SchemaError("no rows")
    schema = dataset.spec.schema
    for row in rows:
        if set(row) != set(schema):
            raise wr.SchemaError(f"columns differ: {sorted(set(row) ^ set(schema))}")
        for name, kind in schema.items():
            if not wr._type_ok(row[name], kind):
                raise wr.SchemaError(f"{name}: {row[name]!r} is not a valid {kind}")
        for name, column in dataset.measures.items():
            low, high = VALID_RANGES.get(name) or (0, float("inf"))
            if not low <= row[column] <= high:
                raise wr.SchemaError(f"{column}: {row[column]} outside {low}..{high}")
        if row["data_type"] != dataset.data_type:
            raise wr.SchemaError(f"expected only {dataset.data_type} rows")
    if len(deduplicate(rows, dataset.spec)) != len(rows):
        raise wr.SchemaError("duplicate primary key and event time")
    times = [row["event_time"] for row in rows]
    if any(b - a != timedelta(hours=1) for a, b in zip(times, times[1:])):
        raise wr.SchemaError("rows are not consecutive hours")


def plan(dataset: Dataset, local: list[dict], remote: list[dict]) -> list[dict]:
    """Rows still to upload. Raises rather than overwrite or ignore a conflict."""
    stored = {wr._utc(row["event_time"]) for row in remote}
    if len(stored) != len(remote):
        raise IngestionError("remote group holds duplicate event times")
    local_times = {row["event_time"] for row in local}
    if stored - local_times:
        raise IngestionError(f"{len(stored - local_times)} remote rows are not in the local file")
    overlap = [row for row in local if row["event_time"] in stored]
    problems = wr.compare(overlap, remote, dataset.spec, IGNORE)
    if problems:
        raise IngestionError(f"stored rows differ from local, not overwriting: {problems[:3]}")
    return [row for row in local if row["event_time"] not in stored]


def executions(group) -> list:
    return list(group.materialization_job.get_executions() or [])


def wait_for_jobs(group, sleep: Callable, polls: int = 60) -> None:
    for _ in range(polls):
        if all(e.state in FINISHED_STATES for e in executions(group)):
            return
        sleep(15)
    raise IngestionError("a materialization job is still running; run again later")


def read_remote(group, existed: bool, sleep: Callable,
                since: datetime | None = None) -> list[dict]:
    """Stored rows, optionally only from `since` (event_time) onwards.

    A read error is raised, never treated as an empty group.
    """
    if not existed:
        return []
    wait_for_jobs(group, sleep)
    if not any(e.final_status == "SUCCEEDED" for e in executions(group)):
        return []  # nothing has ever been written offline
    query = group if since is None else group.filter(group.get_feature("event_time") >= since)
    return query.read().to_dict("records")


def write_options() -> dict:
    return {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}


def insert(group, dataset: Dataset, rows: list[dict]) -> None:
    group.insert(wr.to_frame(rows, dataset.spec), operation="upsert",
                 wait=True, write_options=write_options())


def ingest(dataset: Dataset, store, feature_class, local: list[dict],
           attempts: int = 3, sleep: Callable = time.sleep,
           log: Callable = print) -> dict:
    """Upload what is missing in one batch (one job), then verify."""
    uploaded, inserts, last_error = 0, 0, None
    # Hours after the local file were appended by the daily refresh.
    newest = max(row["event_time"] for row in local)
    for attempt in range(1, attempts + 1):
        group, existed = wr.get_or_create_group(
            store, feature_class, dataset.spec, dataset.description, dataset.descriptions
        )
        remote = [r for r in read_remote(group, existed, sleep)
                  if wr._utc(r["event_time"]) <= newest]
        missing = plan(dataset, local, remote)
        if not missing:
            return {"group": group, "remote": remote, "uploaded": uploaded,
                    "inserts": inserts, "already_stored": len(local) - uploaded}
        if attempt == attempts:
            break
        log(f"{dataset.spec.name}: {len(remote)} stored, uploading {len(missing)}")
        try:
            inserts += 1
            insert(group, dataset, missing)
            uploaded = len(missing) if not uploaded else uploaded
        except Exception as exc:  # SDK raises many types
            last_error = type(exc).__name__
            log(f"{dataset.spec.name}: insert failed ({last_error}), checking before retry")
            sleep(30 * attempt)
    raise IngestionError(
        f"{dataset.spec.name}: rows still missing after {inserts} inserts"
        + (f" (last error {last_error})" if last_error else "")
    )


def summarise(dataset: Dataset, local: list[dict], remote: list[dict]) -> dict:
    times = [wr._utc(row["event_time"]) for row in remote]
    columns = [c for c in dataset.measures.values()]
    nulls = {
        name: sum(1 for r in remote if r.get(name) is None or r.get(name) != r.get(name))
        for name in dataset.spec.schema
    }
    return {
        "expected": len(local),
        "remote_rows": len(remote),
        "remote_unique": len(set(times)),
        "earliest": min(times).isoformat() if times else None,
        "latest": max(times).isoformat() if times else None,
        "missing_values": {k: v for k, v in nulls.items() if v},
        "differences": wr.compare(local, remote, dataset.spec, IGNORE)[:10],
        "zeros": {c: n for c in columns
                  if (n := sum(1 for r in remote if r[c] == 0))},
    }
