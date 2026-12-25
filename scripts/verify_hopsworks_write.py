"""Controlled write test: 24 ERA5 rows into weather_reference_hourly v1.

    python scripts/verify_hopsworks_write.py            # local validation only
    python scripts/verify_hopsworks_write.py --write    # create/insert/verify

--write inserts the rows, reads them back, inserts them again and checks that
no duplicates appeared. It never deletes anything.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import load_settings, redact  # noqa: E402
from src.feature_store import weather_reference as wr  # noqa: E402
from src.feature_store.connection import HopsworksError, connect  # noqa: E402

CSV = ROOT / "data" / "processed" / "era5_weather_hourly.csv"
REPORT = ROOT / "data" / "processed" / "hopsworks_write_report.json"
START = datetime(2025, 6, 28, tzinfo=timezone.utc)  # includes heavy rain
HOURS = 24


def read_back(group, expected: int, attempts: int = 6) -> list[dict]:
    for attempt in range(attempts):
        try:
            rows = group.read().to_dict("records")
            if len(rows) >= expected:
                return rows
        except Exception:
            if attempt == attempts - 1:
                raise
        time.sleep(20)
    return rows


def job_states(group) -> list[str]:
    try:
        return [
            f"{e.state}/{e.final_status}"
            for e in group.materialization_job.get_executions()
        ]
    except Exception as exc:
        return [f"unavailable: {type(exc).__name__}"]


def commits(group) -> list[dict]:
    try:
        return list(group.commit_details().values())
    except Exception as exc:
        return [{"unavailable": type(exc).__name__}]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    meta = json.loads(CSV.with_suffix(".meta.json").read_text(encoding="utf-8"))
    wr.check_units(meta["units"])
    now = datetime.now(timezone.utc).replace(microsecond=0)
    rows = wr.build_rows(CSV, START, HOURS, now)
    wr.validate_rows(rows, HOURS)
    print(f"local rows valid: {len(rows)}, {rows[0]['event_time']} to {rows[-1]['event_time']}")
    if not args.write:
        print("No network used. Add --write to create the group and insert.")
        return 0

    settings = load_settings()

    def say(text: str) -> None:
        print(redact(text, settings.secrets()), flush=True)

    try:
        project = connect(settings)
        from hsfs.feature import Feature

        store = project.get_feature_store()
        group, existed = wr.get_or_create_group(store, Feature)
        say(f"group {wr.GROUP.name} v{wr.GROUP.version}: {'exists' if existed else 'new'}")
        report = {"existed": existed, "rows_local": len(rows)}
        for label in ("first", "second"):
            wr.insert_rows(group, rows)
            stored = read_back(group, HOURS)
            problems = wr.compare(rows, stored)
            report[label] = {"rows_read": len(stored), "problems": problems[:10]}
            say(f"{label} insert: read {len(stored)} rows, {len(problems)} differences")
            for problem in problems[:10]:
                say(f"  {problem}")
            if problems:
                break
        report["time_travel_format"] = group.time_travel_format
        report["online_enabled"] = group.online_enabled
        report["job_executions"] = job_states(group)
        report["commits"] = commits(group)
    except (HopsworksError, wr.SchemaError) as exc:
        say(f"FAIL: {exc}")
        return 1
    except Exception as exc:  # SDK raises many types
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:400]}")
        return 1

    REPORT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    say(f"jobs: {report['job_executions']}")
    say(f"commits: {report['commits']}")
    ok = all(report.get(k, {}).get("problems") == [] for k in ("first", "second"))
    say("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
