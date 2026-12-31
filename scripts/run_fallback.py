"""One hour without Hopsworks, or the upload back to it (docs/FALLBACK.md).

    python scripts/run_fallback.py FOLDER --snapshot snapshot.json [--llm]
    python scripts/run_fallback.py FOLDER --snapshot snapshot.json --missed-since 2026-12-29T03:00+00:00
    python scripts/run_fallback.py FOLDER --sync     # Hopsworks works again

FOLDER is the checkout of the private backup repository.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agents import fallback, graph, llm, runtime  # noqa: E402
from src.agents.store import Store  # noqa: E402
from src.config import load_settings, redact  # noqa: E402
from src.dashboard import data, snapshot  # noqa: E402
from src.data.live import Collector  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--snapshot", type=Path, help="run one hour and write this file")
    mode.add_argument("--sync", action="store_true")
    parser.add_argument("--missed-since", type=datetime.fromisoformat,
                        help="also read Open-Meteo hours from this UTC time")
    parser.add_argument("--llm", action="store_true")
    args = parser.parse_args(argv)
    settings = load_settings()

    def say(text: str) -> None:
        print(redact(str(text), settings.secrets()), flush=True)

    if args.sync:
        if not fallback.anything_waiting(args.folder):
            say("nothing waiting for Hopsworks")
            return 0
        from hsfs.feature import Feature

        say(f"uploaded: {fallback.sync(args.folder, runtime.Hopsworks(settings), Feature)}")
        return 0

    # The registry cannot be reached: use the bundle kept in the backup.
    for name in ("production", "champion_cache"):
        if (saved := args.folder / "models" / name).is_dir():
            shutil.copytree(saved, ROOT / "models" / name, dirs_exist_ok=True)

    collector = Collector(settings)
    readings = collector.collect()
    for reading in readings:
        say(f"{reading.status:15} {reading.provider}: {reading.detail}")
    rows = [r.row for r in readings if r.row]
    if args.missed_since:
        rows += fallback.missed(settings, args.missed_since)
    say(f"readings kept: {fallback.keep(args.folder, rows, collector.now)}")

    store = Store(args.folder / "state.db")
    try:
        deps = graph.Deps(*runtime.providers(settings, offline=True), store,
                          secrets=settings.secrets(), actuals=runtime.local_actuals)
        if args.llm:
            try:
                config = llm.load_config()
                deps.llm = llm.Recorder(llm.groq_client(settings, config), config["models"],
                                        settings.secrets())
            except llm.Unavailable as exc:
                say(f"LLM off: {exc}")
        state = graph.run(deps)
        try:
            previous = data.load(data.PUBLIC)
        except Exception as exc:  # the file then holds only what is in the backup
            say(f"no earlier snapshot: {type(exc).__name__}")
            previous = None
        made = fallback.publishable(store, previous)
    finally:
        store.close()
    args.snapshot.write_text(snapshot.dump(made, settings), encoding="utf-8")
    say(f"forecast {state.get('forecast', {}).get('status')}")
    for error in state["errors"]:
        say(f"ERROR {error['agent']}: {error['error']}: {error['message']}")
    return 1 if state["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
