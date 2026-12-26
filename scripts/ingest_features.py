"""Upload engineered features. Targets are never uploaded.

    python scripts/ingest_features.py                    # local check only
    python scripts/ingest_features.py --test-write       # 24 hours, twice
    python scripts/ingest_features.py --write            # history, resumable
    python scripts/ingest_features.py --update --since 2026-12-18T00  # catch up
    python scripts/ingest_features.py --verify           # read all back, compare

Run `build_features.py` first: history comes from data/processed/features/.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.config import load_settings, redact  # noqa: E402
from src.feature_store import connection, engineered  # noqa: E402
from src.feature_store import weather_reference as wr  # noqa: E402

LOCAL = ROOT / "data" / "processed" / "features"


def history_frames():
    issue = pd.read_parquet(LOCAL / "issue_features.parquet")
    horizon = pd.read_parquet(LOCAL / "horizon_features.parquet")
    stamp = datetime.fromtimestamp((LOCAL / "issue_features.parquet").stat().st_mtime,
                                   timezone.utc)
    return engineered.to_frames(issue, horizon, stamp)


def verify(store, frames) -> int:
    """Every local row against the stored one, and the stored keys for duplicates."""
    failed = 0
    for spec, frame in zip(engineered.specs(), frames):
        group = engineered.existing(store, spec)
        if group is None:
            print(f"{spec.name}: not created")
            return 1
        everything = engineered.read(group, spec, True, frame["event_time"].min(),
                                     pd.Timestamp.now(tz="UTC").floor("h"))
        # Rows added by --update are extra; ingested_at is when a row was built.
        problems = engineered.differences(frame, everything, spec, ignore=("ingested_at",))
        print(f"{spec.name}: stored={len(everything)} local={len(frame)} "
              f"duplicate_keys={int(everything.duplicated(engineered._keys(spec)).sum())} "
              f"range={everything['event_time'].min()} to {everything['event_time'].max()} "
              f"differences={problems or 0}")
        failed += bool(problems)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    for flag in ("--test-write", "--write", "--update", "--verify"):
        mode.add_argument(flag, action="store_true")
    parser.add_argument("--since", help="UTC hour for --update, e.g. 2026-12-18T00")
    args = parser.parse_args(argv)
    settings = load_settings()

    def say(text) -> None:
        print(redact(str(text), settings.secrets()), flush=True)

    frames = None if args.update else history_frames()
    if not (args.test_write or args.write or args.update or args.verify):
        for spec, frame in zip(engineered.specs(), frames):
            say(f"{spec.name}: {len(frame)} rows, {len(spec.schema)} columns, "
                f"{frame.memory_usage(deep=False).sum() / 1e6:.0f} MB in memory")
        return 0
    try:
        connection.require_configuration(settings)
        store = connection.connect(settings).get_feature_store()
        from hsfs.feature import Feature

        if args.update:
            since = pd.Timestamp(args.since, tz="UTC") if args.since else None
            say(engineered.update(store, Feature, settings.city_lat, settings.city_lon,
                                  since=since, min_hours=1))
            return 0
        if args.verify:
            return verify(store, frames)
        if args.test_write:
            end = frames[0]["event_time"].min() + pd.Timedelta(hours=23)
            frames = [f[f["event_time"] <= end] for f in frames]
        for attempt in (1, 2) if args.test_write else (1,):
            for spec, frame in zip(engineered.specs(), frames):
                result = engineered.write(store, Feature, spec, frame)
                say(f"run {attempt}: {result}")
                if result["problems"]:
                    return 1
        if args.test_write:
            # Server side: the same keys again must update, not append.
            for spec, frame in zip(engineered.specs(), frames):
                group = engineered.existing(store, spec)
                group.insert(frame, operation="upsert", wait=True, write_options={
                    k: dict(v) for k, v in wr.WRITE_OPTIONS.items()})
                after = engineered.read(group, spec, True, frame["event_time"].min(),
                                        frame["event_time"].max())
                say(f"forced reinsert {spec.name}: sent={len(frame)} stored={len(after)} "
                    f"differences={engineered.differences(frame, after, spec) or 0}")
    except Exception as exc:  # SDK raises many types
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:600]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
