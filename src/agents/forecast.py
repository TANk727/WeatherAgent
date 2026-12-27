"""Forecast Agent: approved champion + live inputs -> forecast and ledger rows.

It adds no modelling of its own. The bundle comes from `champion.resolve`, the
inputs from `live_inputs.load_live` and the values from `Bundle.forecast`, so
availability rules and statuses are the same as everywhere else.
"""

from __future__ import annotations

import time
from typing import Callable

import pandas as pd

from src.data.http import SourceError
from src.feature_store.schemas import forecast_id
from src.forecasting import inference, registry

CITY = "karachi"
MODEL_NAME = registry.CHAMPION_NAME
INPUT_ATTEMPTS = 3


def _failed(reason: str, error: BaseException | None = None) -> dict:
    return {"status": "unavailable", "reason": reason,
            "error_type": type(error).__name__ if error else None,
            "forecast": None, "rows": []}


def ledger_rows(result: dict, bundle, origin: dict, now: pd.Timestamp) -> list[dict]:
    """One row per value that exists. Unavailable values are not recorded, so a
    later run in the same hour can still add them."""
    issued = pd.Timestamp(result["issue_time"])
    now = now.floor("s")  # one timestamp format, so pending rows can be uploaded together
    version = int(origin["registry_version"])
    source = f"{result['provenance']['inputs']}; bundle from {origin['source']}"
    rows = []
    for forecast in result["forecasts"]:
        target = pd.Timestamp(forecast["target_time"])
        for metric, entry in forecast["values"].items():
            if entry["value"] is None:
                continue
            families = {bundle.manifest["models"][m]["family"]
                        for m in inference.OUTPUTS[metric][0]}
            rows.append({
                "forecast_id": forecast_id(MODEL_NAME, version, issued.to_pydatetime(),
                                           target.to_pydatetime(), metric),
                "city": CITY, "model_name": MODEL_NAME, "model_version": version,
                "bundle_version": bundle.manifest["version"],
                "model_family": "+".join(sorted(families)),
                "metric": metric, "horizon_h": int(forecast["horizon_h"]),
                "target_time": target.isoformat(), "predicted": float(entry["value"]),
                "unit": result["units"][metric], "status": entry["status"],
                "event_time": issued.isoformat(), "available_at": now.isoformat(),
                "available_at_estimated": False, "source": source,
                "data_type": "forecast", "ingested_at": now.isoformat(),
            })
    return rows


def run(resolve: Callable, load_inputs: Callable, now=None,
        sleep: Callable = time.sleep) -> dict:
    """`resolve()` -> (bundle, origin); `load_inputs()` -> (weather, air).

    Never raises for an outage: the result says what is unavailable and why.
    """
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    try:
        bundle, origin = resolve()
    except Exception as exc:
        return _failed("no verified champion bundle", exc)
    for attempt in range(1, INPUT_ATTEMPTS + 1):
        try:
            weather, air = load_inputs()
            break
        except (SourceError, ValueError, KeyError, OSError) as exc:
            if attempt == INPUT_ATTEMPTS:
                return _failed("live inputs could not be read", exc)
            sleep(5 * attempt)
    try:
        result = bundle.forecast(weather, air, now.floor("h"), now=now)
    except Exception as exc:
        return _failed("inference failed", exc)
    result["champion"] = origin
    if origin.get("failures"):
        result["warnings"].append(
            f"champion from {origin['source']}, not checked against the registry")
    return {"status": result["status"], "reason": None, "error_type": None,
            "forecast": result, "rows": ledger_rows(result, bundle, origin, now)}
