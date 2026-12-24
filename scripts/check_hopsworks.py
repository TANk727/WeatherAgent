"""Read-only Hopsworks connectivity check.

    python scripts/check_hopsworks.py

Creates and uploads nothing. Exit codes: 0 all checks passed, 1 a check
failed, 2 not configured or SDK not installed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import ConfigError, load_settings, redact  # noqa: E402
from src.feature_store.connection import diagnose  # noqa: E402


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}")
        return 2
    checks = diagnose(settings)
    for check in checks:
        print(redact(f"{check.status:8} {check.name}: {check.detail}", settings.secrets()))
    if any(c.status == "FAIL" for c in checks):
        return 1
    if checks[0].status == "SKIPPED":
        print("\nSee docs/HOPSWORKS_SETUP.md. Never paste the key into chat.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
