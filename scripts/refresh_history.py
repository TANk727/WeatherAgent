"""Daily ERA5 and CAMS increment. Stored rows are never overwritten.

    python scripts/refresh_history.py --dry-run   # read and compare only
    python scripts/refresh_history.py             # append new hours and verify

Exit codes: 0 done, 1 a dataset failed, 2 a credential is missing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import ConfigError, load_settings, redact  # noqa: E402
from src.feature_store import connection, ingestion, refresh  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        connection.require_configuration(settings)
    except (ConfigError, connection.NotConfigured) as exc:
        print(f"Configuration error: {exc}")
        return 2

    def say(text: str) -> None:
        print(redact(str(text), settings.secrets()), flush=True)

    try:
        project = connection.connect(settings)
        from hsfs.feature import Feature

        store = project.get_feature_store()
    except Exception as exc:
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:300]}")
        return 1

    failed, summary = False, []
    for dataset in ingestion.DATASETS:  # one failure does not stop the other
        name = dataset.spec.name
        try:
            result = refresh.refresh(dataset, store, Feature, settings, write=not args.dry_run)
            line = f"{name}: {json.dumps(result)}"
            if result["revised_hours"] and os.environ.get("GITHUB_ACTIONS"):
                say(f"::warning::{name}: {result['revised_hours']} stored hours were revised "
                    "by the provider and were not overwritten")
        except Exception as exc:
            failed, line = True, f"{name}: FAIL: {type(exc).__name__}: {str(exc)[:300]}"
        say(line)
        summary.append(line)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n\n".join(redact(s, settings.secrets()) for s in summary) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
