"""Download Karachi hourly history (ERA5 weather, CAMS air quality).

    python scripts/backfill_history.py --dry-run            # request budget only
    python scripts/backfill_history.py --months 2024-08     # validate a sample
    python scripts/backfill_history.py                      # full, resumable

Free Open-Meteo endpoints only (non-commercial use). If Python rejects a valid
certificate on Windows, set CA_BUNDLE_FILE. Exit codes: 0 done, 1 failed
(run again to resume), 2 configuration problem.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import ConfigError, load_settings  # noqa: E402
from src.data.backfill import (  # noqa: E402
    SOURCES,
    START_DATE,
    Backfill,
    BackfillError,
    call_weight,
    month_chunks,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, default=START_DATE)
    parser.add_argument("--end", type=date.fromisoformat, help="default: yesterday UTC")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--months", help="only cache and check these, e.g. 2024-01,2024-08")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="ignore the cache")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2

    job = Backfill(settings, args.data_dir, refresh=args.refresh, log=print)
    end = min(args.end or job.latest_possible_day(), job.latest_possible_day())
    chunks = month_chunks(args.start, end)
    if args.months:
        wanted = set(args.months.split(","))
        chunks = [c for c in chunks if c[0] in wanted]

    if args.dry_run:
        weighted = sum(
            call_weight(len(s.units), (last - first).days + 1)
            for s in SOURCES
            for _, first, last in chunks
        )
        print(
            f"{args.start} to {end}: {len(chunks) * len(SOURCES)} requests, "
            f"about {weighted:.0f} weighted calls (free limit 10,000/day, 600/min)"
        )
        return 0

    report: dict = {"sources": []}
    status = 0
    for source in SOURCES:
        try:
            if args.months:
                for label, first, last in chunks:
                    payload = job.fetch_month(source, label, first, last)
                    hourly = payload["hourly"]
                    nulls = {v: hourly[v].count(None) for v in source.units}
                    wet = sum((x or 0) > 0 for x in hourly.get("precipitation", []))
                    print(
                        f"OK {source.name} {label}: {len(hourly['time'])} hours, "
                        f"nulls={sum(nulls.values())}"
                        + (f", rain hours={wet}" if "precipitation" in nulls else "")
                    )
            else:
                report["sources"].append(job.run_source(source, args.start, end))
        except BackfillError as exc:
            print(f"FAIL {exc}")
            status = 1

    report.update(
        http_requests=job.requests,
        weighted_calls=round(job.weighted_calls, 1),
        cache_hits=job.cache_hits,
    )
    print(
        f"requests={job.requests} weighted={job.weighted_calls:.1f} "
        f"cache_hits={job.cache_hits}"
    )
    if not args.months and status == 0:
        path = args.data_dir / "processed" / "backfill_report.json"
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
    return status


if __name__ == "__main__":
    sys.exit(main())
