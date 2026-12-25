"""Upload the ERA5 and CAMS history to their two reference feature groups.

    python scripts/ingest_history.py            # local validation only
    python scripts/ingest_history.py --write    # upload what is missing, verify

Safe to run again: stored rows are not re-uploaded and nothing is deleted.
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
from src.feature_store import ingestion as ing  # noqa: E402
from src.feature_store.connection import connect  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
REPORT = PROCESSED / "ingestion_report.json"


def load_local(ingested_at: datetime) -> dict:
    local = {}
    for dataset in ing.DATASETS:
        path = PROCESSED / dataset.csv_name
        meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        local[dataset.spec.name] = ing.load_rows(dataset, path, meta["units"], ingested_at)
    return local


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    local = load_local(datetime.now(timezone.utc).replace(microsecond=0))
    for name, rows in local.items():
        print(f"{name}: {len(rows)} valid rows, {rows[0]['event_time']} to {rows[-1]['event_time']}")
    if not args.write:
        print("No network used. Add --write to upload.")
        return 0

    settings = load_settings()

    def say(text: str) -> None:
        print(redact(str(text), settings.secrets()), flush=True)

    report = {}
    try:
        project = connect(settings)
        from hsfs.feature import Feature

        store = project.get_feature_store()
        for dataset in ing.DATASETS:
            name = dataset.spec.name
            started = time.monotonic()
            result = ing.ingest(dataset, store, Feature, local[name], log=say)
            group = result["group"]
            summary = ing.summarise(dataset, local[name], result["remote"])
            summary.update(
                uploaded=result["uploaded"],
                inserts=result["inserts"],
                seconds=round(time.monotonic() - started),
                jobs=[f"{e.state}/{e.final_status}" for e in ing.executions(group)],
                commits=list(group.commit_details().values()),
                types={f.name: f.type for f in group.features},
                location=group.location,
            )
            summary["schema_matches"] = summary["types"] == dataset.spec.schema
            report[name] = summary
            REPORT.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            say(f"{name}: " + json.dumps(
                {k: v for k, v in summary.items() if k not in ("types", "location")}, default=str))
    except Exception as exc:  # stop: do not continue to the next dataset
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:400]}")
        return 1

    ok = all(
        r["remote_rows"] == r["remote_unique"] == r["expected"]
        and not r["differences"] and not r["missing_values"] and r["schema_matches"]
        for r in report.values()
    )
    say("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
