"""Run the whole agent graph once.

    python scripts/run_agents.py                 # dry run: nothing is stored or sent
    python scripts/run_agents.py --store         # keep ledger, alert state, reports
    python scripts/run_agents.py --offline       # last verified or pinned bundle
    python scripts/run_agents.py --remote        # keep state, ledger and logs in Hopsworks
    python scripts/run_agents.py --llm           # reword the report with Groq

Notifications are always a dry run. Exit codes: 0 done, 1 a step failed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import graph, llm, report, runtime  # noqa: E402
from src.agents.store import Store  # noqa: E402
from src.config import load_settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--store", "--remote", "--offline", "--llm"):
        parser.add_argument(flag, action="store_true")
    args = parser.parse_args(argv)
    settings = load_settings()
    write = args.store or args.remote
    store = Store(runtime.REMOTE_STATE if args.remote else
                  runtime.STATE if write else ":memory:")
    try:
        deps = graph.Deps(*runtime.providers(settings, args.offline), store, write=write,
                          secrets=settings.secrets(), actuals=runtime.local_actuals)
        if args.llm:
            deps.llm = llm.Recorder(report.groq_client(settings), "weather_report",
                                    os.environ["GROQ_MODEL"], report.SYSTEM, settings.secrets())
        if args.remote:
            far = runtime.Hopsworks(settings)
            deps.restore, deps.sync, deps.flush, deps.actuals = (
                far.restore, far.sync_ledger, far.flush, far.actuals)
        state = graph.run(deps)
    finally:
        store.close()
    result = state.get("forecast", {})
    print(f"forecast {result.get('status')}: {len(result.get('rows', []))} values")
    print("ledger:", state.get("ledger"))
    print(f"alerts: {len(state.get('changes', []))} changes; "
          f"{len(state.get('messages', []))} messages (dry run, none sent)")
    for message in state.get("messages", []):
        print(f"  [{message['audience']}] {message['subject']}")
    if made := state.get("report"):
        print(f"\nreport ({made['trigger']}, {made['generator']}):\n{made['text']}")
    if watched := state.get("drift"):
        print(f"\ndrift: {watched['counts']}; scored {watched['scored']} forecasts; "
              f"retrain recommended: {watched['retrain_recommended']} {watched['reasons']}")
    for error in state["errors"]:
        print(f"ERROR {error['agent']}: {error['error']}: {error['message']}")
    return 1 if state["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
