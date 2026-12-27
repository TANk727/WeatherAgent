"""Write the public snapshot the dashboard reads. Reads Hopsworks, changes nothing.

    python scripts/dashboard_snapshot.py snapshot.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.agents.runtime import Hopsworks
from src.config import load_settings
from src.dashboard import data, snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    settings = load_settings()
    try:
        previous = data.load(data.PUBLIC)
    except Exception as exc:  # the first run has none
        print(f"no earlier snapshot: {type(exc).__name__}")
        previous = None
    text = snapshot.dump(snapshot.build(Hopsworks(settings).store, previous), settings)
    args.file.write_text(text, encoding="utf-8")
    print(f"snapshot: {len(text)} characters")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
