"""Daily increment of the ERA5 and CAMS reference groups.

Downloads a short recent window into a temporary folder, appends only hours
that are not stored, and reports stored hours the provider has since revised.
Stored rows are never overwritten.
"""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from src.config import Settings
from src.data.backfill import SOURCES, Backfill
from src.data.http import Transport, urllib_transport
from src.feature_store import ingestion as ing
from src.feature_store import jobs
from src.feature_store import weather_reference as wr

OVERLAP_DAYS = 7
SOURCE_FOR = {
    "weather_reference_hourly": "era5_weather",
    "air_quality_reference_hourly": "cams_air_quality",
}


def download(dataset: ing.Dataset, settings: Settings, start, now: datetime,
             transport: Transport = urllib_transport,
             sleep: Callable = time.sleep) -> list[dict]:
    source = next(s for s in SOURCES if s.name == SOURCE_FOR[dataset.spec.name])
    # Only days whose estimated availability (hour + delay) has passed for CAMS;
    # ERA5 days that are not published yet are trimmed by the backfill itself.
    end = now.date() - timedelta(days=2 if dataset.data_type == "modelled" else 1)
    with tempfile.TemporaryDirectory() as folder:
        backfill = Backfill(settings, Path(folder), transport=transport,
                            sleep=sleep, now=now, refresh=True)
        backfill.run_source(source, start, end)
        path = backfill.processed_dir / f"{source.name}_hourly.csv"
        meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        return ing.load_rows(dataset, path, meta["units"], now)


def revisions(dataset: ing.Dataset, fetched: list[dict], stored: dict) -> dict:
    """Hours whose provider values now differ from what is stored."""
    hours, largest = [], {}
    for row in fetched:
        old = stored.get(row["event_time"])
        if old is None:
            continue
        changed = False
        for column in dataset.measures.values():
            gap = abs(row[column] - float(old[column]))
            if not gap <= 1e-9:
                changed = True
                largest[column] = max(largest.get(column, 0), round(gap, 4))
        if changed:
            hours.append(row["event_time"].isoformat())
    return {"revised_hours": len(hours), "first": hours[:1], "last": hours[-1:],
            "largest_change": largest}


def refresh(dataset: ing.Dataset, store, feature_class, settings: Settings,
            now: datetime | None = None, write: bool = True,
            fetch: Callable = download, sleep: Callable = time.sleep) -> dict:
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    group, existed = wr.get_or_create_group(
        store, feature_class, dataset.spec, dataset.description, dataset.descriptions)
    if write:  # a dry run changes nothing, so it does not rerun jobs either
        jobs.recover(group, existed, sleep)
    stored = {wr._utc(r["event_time"]): r for r in ing.read_remote(group, existed, sleep)}
    if not stored:
        raise ing.IngestionError("no stored history; run the full upload first")
    latest = max(stored)
    fetched = fetch(dataset, settings, latest.date() - timedelta(days=OVERLAP_DAYS), now)
    new = [row for row in fetched if row["event_time"] not in stored]
    result = {"latest_before": latest.isoformat(), "new_rows": len(new),
              **revisions(dataset, fetched, stored), "written": False}
    if new and write:
        def present() -> bool:
            found = {wr._utc(r["event_time"]) for r in ing.read_remote(group, True, sleep)}
            return all(row["event_time"] in found for row in new)

        jobs.insert(group, wr.to_frame(new, dataset.spec), ing.write_options(), sleep, present)
        after = {wr._utc(r["event_time"]): r for r in ing.read_remote(group, True, sleep)}
        problems = wr.compare(
            new, [after[r["event_time"]] for r in new if r["event_time"] in after],
            dataset.spec, ing.IGNORE)
        if problems or len(after) != len(stored) + len(new):
            raise ing.IngestionError(f"verification failed: {problems[:3]}")
        result.update(written=True, total_rows=len(after))
    return result
