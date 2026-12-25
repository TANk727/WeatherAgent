"""One live ingestion run. Safe to repeat.

    python scripts/ingest_live.py --dry-run   # providers only, nothing stored
    python scripts/ingest_live.py             # store new readings and verify

Exit codes: 0 stored (some providers may have warnings), 1 nothing usable or
Hopsworks failed, 2 a credential is missing.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import ConfigError, load_settings, redact  # noqa: E402
from src.data.live import Collector  # noqa: E402
from src.feature_store import connection, live_store  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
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

    readings = Collector(settings).collect()
    for reading in readings:
        say(f"{reading.status:15} {reading.provider}: {reading.detail}", reading.status != "ok")
    rows = [r.row for r in readings if r.row]
    unconfigured = any(r.status == "not_configured" for r in readings)
    if not rows:
        say("no usable readings")
        return 2 if unconfigured else 1
    if args.dry_run:
        say(f"dry run: {len(rows)} rows ready, nothing stored")
        return 2 if unconfigured else 0
    try:
        project = connection.connect(settings)
        from hsfs.feature import Feature

        result = live_store.write(project.get_feature_store(), Feature, rows)
    except Exception as exc:  # SDK raises many types
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    say(f"inserted={result['inserted']} already_stored={result['already_stored']} "
        f"total_rows={result['total_rows']} differences={len(result['problems'])}")
    for problem in result["problems"][:10]:
        say(problem, warning=True)
    if result["problems"]:
        return 1
    return 2 if unconfigured else 0


if __name__ == "__main__":
    sys.exit(main())
