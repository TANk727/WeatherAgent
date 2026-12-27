"""Remote copy of the forecast ledger in the `forecast_ledger` feature group.

Same conventions as the other writers: a stored forecast_id is never written
again, a failed materialization job is rerun rather than re-inserted, and a row
counts as stored only after it was read back. Rows not confirmed stay pending
in the local store and are retried by the next run.
"""

from __future__ import annotations

import time
from typing import Callable

import pandas as pd

from src.agents.store import LEDGER_COLUMNS, Store
from src.feature_store import ingestion as ing
from src.feature_store import jobs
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


def to_frame(rows: list[dict]) -> pd.DataFrame:
    frame = wr.to_frame([{k: row[k] for k in LEDGER_COLUMNS} for row in rows], GROUP)
    for name, kind in GROUP.schema.items():
        if kind == "int":
            frame[name] = frame[name].astype("int32")
        elif kind == "boolean":
            frame[name] = frame[name].astype(bool)
    return frame


def sync(store: Store, feature_store, feature_class, sleep: Callable = time.sleep) -> dict:
    """Upload pending local rows. Raises on failure; nothing is then marked."""
    pending = store.pending()
    if not pending:
        return {"pending": 0, "inserted": 0, "already_stored": 0, "confirmed": 0}
    group, existed = wr.get_or_create_group(
        feature_store, feature_class, GROUP, DESCRIPTION, DESCRIPTIONS)
    jobs.recover(group, existed, sleep)
    since = min(pd.Timestamp(row["event_time"]) for row in pending).to_pydatetime()

    def stored_ids() -> set[str]:
        return {r["forecast_id"] for r in ing.read_remote(group, True, sleep, since=since)}

    known = ({r["forecast_id"] for r in ing.read_remote(group, existed, sleep, since=since)}
             if existed else set())
    new = [row for row in pending if row["forecast_id"] not in known]
    if new:
        options = {k: dict(v) for k, v in wr.WRITE_OPTIONS.items()}
        jobs.insert(group, to_frame(new), options, sleep,
                    lambda: {r["forecast_id"] for r in new} <= stored_ids())
        known = stored_ids()
    confirmed = [r["forecast_id"] for r in pending if r["forecast_id"] in known]
    store.mark_synced(confirmed)
    if len(confirmed) != len(pending):
        raise ing.IngestionError(
            f"incomplete upload: {len(pending) - len(confirmed)} ledger rows not verified")
    return {"pending": len(pending), "inserted": len(new),
            "already_stored": len(pending) - len(new), "confirmed": len(confirmed)}
