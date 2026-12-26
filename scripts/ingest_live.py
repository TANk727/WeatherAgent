"""One live ingestion run. Safe to repeat.

    python scripts/ingest_live.py --dry-run   # providers only, nothing stored
    python scripts/ingest_live.py             # store new readings and verify
    python scripts/ingest_live.py --force     # ignore what this hour already has

Before calling providers it asks Hopsworks which of them are already stored for
the current UTC hour, and reads only the others.

Exit codes: 0 stored or already stored (some providers may have warnings),
1 nothing usable or Hopsworks failed, 2 a credential is missing.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import ConfigError, load_settings, redact  # noqa: E402
from src.data.live import Collector  # noqa: E402
from src.feature_store import connection, jobs, live_store  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        if not args.dry_run:
            connection.require_configuration(settings)
    except (ConfigError, connection.NotConfigured) as exc:
        print(f"Configuration error: {exc}")
        return 2

    def say(text: str, warning: bool = False) -> None:
        prefix = "::warning::" if warning and os.environ.get("GITHUB_ACTIONS") else ""
        print(prefix + redact(str(text), settings.secrets()), flush=True)

    collector = Collector(settings)
    project, done = None, set()
    if not (args.dry_run or args.force):
        try:
            project = connection.connect(settings)
            done = live_store.completed(project.get_feature_store(), collector.now)
        except Exception as exc:  # SDK raises many types
            say(f"hourly check failed, reading all providers: "
                f"{type(exc).__name__}: {str(exc)[:300]}", True)
    def update_features() -> bool:
        """False only if a job still fails after its reruns: the run must show it.

        Other failures are warnings; raw ingestion has already succeeded.
        """
        try:
            from hsfs.feature import Feature

            from src.feature_store import engineered

            say(engineered.update(project.get_feature_store(), Feature,
                                  settings.city_lat, settings.city_lon, now=collector.now))
        except jobs.JobFailed as exc:
            say(f"FAIL: engineered features: {exc}", True)
            return False
        except Exception as exc:  # SDK raises many types
            say(f"engineered features failed: {type(exc).__name__}: {str(exc)[:300]}", True)
        return True

    hour = f"{live_store.slot_start(collector.now):%Y-%m-%d %H}:00 UTC"
    if done >= live_store.REQUIRED:
        say(f"slot {hour} already ingested: no provider requests, no insert")
        return 0 if update_features() else 1
    if done:
        say(f"slot {hour}: already stored: {', '.join(sorted(done))}")
    readings = collector.collect(skip=done)
    for reading in readings:
        say(f"{reading.status:15} {reading.provider}: {reading.detail}", reading.status != "ok")
    rows = [r.row for r in readings if r.row]
    unconfigured = any(r.status == "not_configured" for r in readings)
    if not rows:
        say("no usable readings", bool(done))
        if unconfigured:
            return 2
        return 0 if done else 1  # a failed retry keeps the hour's earlier rows
    if args.dry_run:
        say(f"dry run: {len(rows)} rows ready, nothing stored")
        return 2 if unconfigured else 0
    try:
        project = project or connection.connect(settings)
        from hsfs.feature import Feature

        result = live_store.write(project.get_feature_store(), Feature, rows)
    except Exception as exc:  # SDK raises many types
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    say(f"inserted={result['inserted']} already_stored={result['already_stored']} "
        f"rows_in_window={result['rows_in_window']} differences={len(result['problems'])}")
    for problem in result["problems"][:10]:
        say(problem, warning=True)
    if result["problems"]:
        return 1
    if not update_features():
        return 1
    return 2 if unconfigured else 0


if __name__ == "__main__":
    sys.exit(main())
