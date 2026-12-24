"""Integrity checks on the processed hourly CSVs. Nothing is modified."""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.data.backfill import KARACHI, VALID_RANGES

META_COLUMNS = ("time_utc", "time_karachi", "source", "data_type")
# Zero is a normal value for these. For the others it is suspicious, though
# not proof of a missing value, so it is flagged and kept.
ZERO_IS_NORMAL = {"precipitation", "uv_index", "wind_speed_10m", "wind_direction_10m"}


def parse_utc(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def check_rows(rows: list[dict[str, str]]) -> dict:
    times = [parse_utc(r["time_utc"]) for r in rows]
    unique = sorted(set(times))
    hour = timedelta(hours=1)
    gaps = sum(int((b - a) / hour) - 1 for a, b in zip(unique, unique[1:]) if b - a > hour)
    wrong_local = sum(
        datetime.fromisoformat(r["time_karachi"]) != t
        or datetime.fromisoformat(r["time_karachi"]).utcoffset() != KARACHI.utcoffset(None)
        for r, t in zip(rows, times)
    )
    variables = [c for c in rows[0] if c not in META_COLUMNS]
    stats = {}
    for name in variables:
        base = name.split("_previous_day")[0]
        low, high = VALID_RANGES.get(base, (0, float("inf")))
        values = [float(r[name]) for r in rows if r[name] != ""]
        zeros = sum(v == 0 for v in values)
        stats[name] = {
            "missing": len(rows) - len(values),
            "out_of_range": sum(not low <= v <= high for v in values),
            "zeros": zeros,
            "suspicious_zeros": 0 if base in ZERO_IS_NORMAL else zeros,
        }
    return {
        "rows": len(rows),
        "earliest_utc": rows[0]["time_utc"] if rows else None,
        "latest_utc": rows[-1]["time_utc"] if rows else None,
        "duplicate_timestamps": len(times) - len(unique),
        "missing_hours": gaps,
        "out_of_order": sum(b <= a for a, b in zip(times, times[1:])),
        "off_hour_timestamps": sum(t.minute != 0 or t.second != 0 for t in times),
        "karachi_time_mismatches": wrong_local,
        "sources": dict(Counter(r["source"] for r in rows)),
        "data_types": dict(Counter(r["data_type"] for r in rows)),
        "variables": stats,
    }


def validate_dataset(csv_path: Path) -> dict:
    """Checks plus metadata agreement for one processed dataset."""
    rows = read_rows(csv_path)
    report = check_rows(rows)
    meta_path = csv_path.with_name(csv_path.stem + ".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    columns = [c for c in rows[0] if c not in META_COLUMNS]
    report["units"] = meta["units"]
    report["units_cover_columns"] = sorted(meta["units"]) == sorted(columns)
    report["source_matches_file"] = list(report["sources"]) == [
        csv_path.stem.removesuffix("_hourly")
    ]
    report["written_at"] = meta["written_at"]
    return report


def common_coverage(paths: list[Path]) -> dict:
    sets = [{r["time_utc"] for r in read_rows(p)} for p in paths]
    common = set.intersection(*sets)
    return {"hours": len(common), "first": min(common), "last": max(common)}
