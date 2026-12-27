"""Run the agent graph hour by hour over stored history, to check behaviour.

    python scripts/simulate_agents.py --start 2026-06-01 --days 7

Offline: the pinned local bundle and the local history files. This checks the
mechanics (duplicates, alert noise, reports, timing), not accuracy: the served
bundle was trained on these rows. Writes only to a temporary folder.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.agents import graph, runtime  # noqa: E402
from src.agents.store import Store  # noqa: E402
from src.config import load_settings  # noqa: E402
from src.forecasting import champion, dataset  # noqa: E402


def history(name: str) -> pd.DataFrame:
    frame = pd.read_csv(runtime.ROOT / "data" / "processed" / name)
    return frame.set_index(pd.to_datetime(frame["time_utc"], utc=True))


def simulate(start: str, days: int, path: Path) -> dict:
    weather = dataset.weather_inputs(history("forecast_gfs_seamless_hourly.csv"))
    air = dataset.air_inputs(history("cams_air_quality_hourly.csv"))
    resolved = champion.resolve(None, json.loads(runtime.PINS.read_text(encoding="utf-8")),
                                runtime.CACHE, runtime.BUNDLES)
    actuals = runtime.local_actuals()
    first = pd.Timestamp(start, tz="UTC")
    totals = collections.Counter()
    seconds, scored, last = [], 0, None
    moments = list(pd.date_range(first, periods=days * 24, freq="h"))
    for moment in [*moments, moments[-1]]:  # the last hour twice: a duplicate run
        def load_inputs(moment=moment):
            span = lambda t: t.loc[moment - pd.Timedelta(days=16):moment + pd.Timedelta(days=2)]
            return span(weather), span(air)

        store = Store(path)  # reopened each hour, as a fresh process would
        began = time.perf_counter()
        last = graph.run(graph.Deps(lambda: resolved, load_inputs, store,
                                    actuals=lambda: actuals), moment + pd.Timedelta(minutes=5))
        seconds.append(time.perf_counter() - began)
        totals.update(c["change"] for c in last["changes"])
        totals.update({"errors": len(last["errors"]), "reports": bool(last["report"])})
        scored += last["drift"]["scored"]
        store.close()
    store = Store(path)
    rows = store.ledger()
    out = {
        "period": f"{start} + {days} days", "runs": len(seconds),
        "ledger_rows": len(rows), "unique_ids": len({r["forecast_id"] for r in rows}),
        "duplicate_run_inserted": last["ledger"]["inserted"],
        "duplicate_run_changes": len(last["changes"]),
        "duplicate_run_report": bool(last["report"]),
        "changes_and_reports": dict(totals), "scored": len(store.scores()),
        "drift_counts": last["drift"]["counts"],
        "seconds_mean": round(sum(seconds) / len(seconds), 2),
        "seconds_max": round(max(seconds), 2),
    }
    store.close()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2026-06-01")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args(argv)
    load_settings()
    with tempfile.TemporaryDirectory() as folder:
        result = simulate(args.start, args.days, Path(folder) / "sim.db")
    print(json.dumps(result, indent=1))
    return 0 if result["ledger_rows"] == result["unique_ids"] else 1


if __name__ == "__main__":
    sys.exit(main())
