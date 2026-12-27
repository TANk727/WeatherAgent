"""Run the Forecast Agent once and record the result in the forecast ledger.

    python scripts/run_forecast.py                # dry run: nothing is written
    python scripts/run_forecast.py --store        # local ledger only
    python scripts/run_forecast.py --remote       # local ledger, then Hopsworks
    python scripts/run_forecast.py --offline      # last verified or pinned bundle

Exit codes: 0 done, 1 unavailable or a write failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import forecast, runtime  # noqa: E402
from src.agents.store import Store  # noqa: E402
from src.config import load_settings, redact  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", action="store_true")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    settings = load_settings()
    result = forecast.run(*runtime.providers(settings, args.offline))
    print(f"forecast {result['status']}: {len(result['rows'])} values"
          + (f" ({result['reason']}: {result['error_type']})" if result["reason"] else ""))
    for warning in (result["forecast"] or {}).get("warnings", []):
        print("  warning:", warning)
    if not result["rows"]:
        return 1
    if not (args.store or args.remote):
        print("dry run: nothing written")
        return 0
    store = Store(runtime.REMOTE_STATE if args.remote else runtime.STATE)
    try:
        print("local ledger:", json.dumps(store.add_forecasts(result["rows"])))
        if args.remote:
            print("remote ledger:", json.dumps(runtime.Hopsworks(settings).sync_ledger(store)))
    except Exception as exc:  # rows stay pending for the next run
        print(f"FAIL: ledger: {type(exc).__name__}: {redact(str(exc), settings.secrets())[:200]}")
        return 1
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
