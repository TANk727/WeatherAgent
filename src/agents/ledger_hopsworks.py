"""Remote copy of the forecast ledger in the `forecast_ledger` feature group.

Same conventions as the other writers: a stored forecast_id is never written
again, a failed materialization job is rerun rather than re-inserted, and a row
counts as stored only after it was read back. Rows not confirmed stay pending
in the local store and are retried by the next run.
"""

from __future__ import annotations

import time
from typing import Callable

from src.agents import remote
from src.agents.store import Store
from src.feature_store import ingestion as ing
from src.feature_store import weather_reference as wr
from src.feature_store.schemas import BY_NAME

GROUP = BY_NAME["forecast_ledger"]
DESCRIPTION = ("Karachi forecasts T+1..T+24 with model version and availability. "
               "Append-only. Forecasts, not measurements. UTC.")
DESCRIPTIONS = {
    name: {
        "event_time": "issue time of the forecast, UTC",
        "target_time": "UTC hour being forecast",
        "predicted": "forecast value in the units of the unit column",
        "available_at": "UTC time the forecast was produced",
        "status": "ok, degraded, clipped, experimental or uncertain_low_wind",
    }.get(name, name.replace("_", " "))
    for name in GROUP.schema
}


def sync(store: Store, feature_store, feature_class, sleep: Callable = time.sleep) -> dict:
    """Upload pending local rows. Raises unless every row was read back."""
    pending = store.pending()
    if not pending:
        return {"pending": 0, "inserted": 0, "already_stored": 0, "confirmed": 0}
    confirmed, inserted = remote.upload(
        pending, GROUP, feature_store, feature_class, DESCRIPTION, DESCRIPTIONS, sleep)
    store.mark_synced(confirmed)
    if len(confirmed) != len(pending):
        raise ing.IngestionError(
            f"incomplete upload: {len(pending) - len(confirmed)} ledger rows not verified")
    return {"pending": len(pending), "inserted": inserted,
            "already_stored": len(pending) - inserted, "confirmed": len(confirmed)}
