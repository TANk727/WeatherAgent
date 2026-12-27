"""Run the whole agent graph once.

    python scripts/run_agents.py                 # dry run: nothing is stored or sent
    python scripts/run_agents.py --store         # keep ledger, alert state, reports
    python scripts/run_agents.py --offline       # last verified or pinned bundle
    python scripts/run_agents.py --remote        # keep state, ledger and logs in Hopsworks
    python scripts/run_agents.py --remote --outbox FILE   # carry unsent rows in FILE
    python scripts/run_agents.py --llm           # word alerts and reports with Groq

Notifications are always a dry run. Exit codes: 0 done, 1 a step failed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import graph, llm, remote, runtime, scoring, training  # noqa: E402
from src.agents.store import Store  # noqa: E402
from src.config import load_settings  # noqa: E402


def _warn(text: str) -> None:
    print(("::warning::" if os.environ.get("GITHUB_ACTIONS") else "") + text)


def _summary(text: str) -> None:
    """Live scores, on the run page in GitHub or in the console."""
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"### Live forecast scores\n\n{text}\n")
    else:
        print(f"\nlive scores:\n{text}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--store", "--remote", "--offline", "--llm"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--start-training", action="store_true",
                        help="with --remote, on GitHub: drift may start the training workflow")
    parser.add_argument("--outbox", type=Path, help="with --remote, for cloud machines")
    args = parser.parse_args(argv)
    if (args.outbox or args.start_training) and not args.remote:
        parser.error("--outbox and --start-training need --remote")
    settings = load_settings()
    write = args.store or args.remote
    store = Store(runtime.REMOTE_STATE if args.remote else
                  runtime.STATE if write else ":memory:")
    try:
        deps = graph.Deps(*runtime.providers(settings, args.offline), store, write=write,
                          secrets=settings.secrets(), actuals=runtime.local_actuals)
        if args.llm:
            try:
                config = llm.load_config()
                deps.llm = llm.Recorder(llm.groq_client(settings, config), config["models"],
                                        settings.secrets())
            except llm.Unavailable as exc:  # the fixed text is enough to go on
                _warn(f"LLM off: {exc}")
        if args.start_training:
            deps.start_training = training.github_starter()
        if args.remote:
            far = runtime.Hopsworks(settings)
            deps.restore, deps.sync, deps.flush, deps.actuals = (
                far.restore, far.sync_ledger, far.flush, far.actuals)
        if args.outbox and (carried := remote.import_outbox(store, args.outbox)):
            print(f"outbox: {carried} unsent rows from an earlier run")
        state = graph.run(deps)
    finally:
        if args.outbox and (left := remote.export_outbox(store, args.outbox)):
            print(f"outbox: {left} rows kept for the next run")
        store.close()
    if state.get("complete"):
        print("this hour is already complete: nothing to do")
        return 0
    result = state.get("forecast", {})
    print(f"forecast {result.get('status')}: {len(result.get('rows', []))} values")
    for warning in (result.get("forecast") or {}).get("warnings", []):
        _warn(warning)
    print("ledger:", state.get("ledger"), "uploaded:", state.get("saved"))
    print(f"alerts: {len(state.get('changes', []))} changes; "
          f"{len(state.get('messages', []))} messages (dry run, none sent)")
    for message in state.get("messages", []):
        print(f"  [{message['audience']}] {message['subject']}: {message['body']}")
    if made := state.get("report"):
        print(f"\nreport ({made['trigger']}, {made['generator']}):\n{made['text']}")
    if watched := state.get("drift"):
        print(f"\ndrift: {watched['counts']}; scored {watched['scored']} forecasts; "
              f"action: {watched['action']} {watched['reasons']}")
        if watched["action"] != "none":
            _warn(f"drift: {watched['action']}: {', '.join(watched['reasons'])}")
        _summary(scoring.markdown(watched["board"], watched["coverage"]))
    for call in deps.llm.calls if deps.llm else []:  # kept only in a dry run
        print(f"LLM {call['agent']} {call['model']}: {call['status']} "
              f"{call['latency_ms']} ms {call['error_message']}")
    for error in state["errors"]:
        _warn(f"ERROR {error['agent']}: {error['error']}: {error['message']}")
    return 1 if state["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
