"""Local inference with a refitted champion bundle.

    bundle = Bundle.load(folder)
    result = bundle.forecast(weather, air, issue_time)

`weather` and `air` have the shape `live_inputs.load_live` returns. Nothing is
filled: an input outside physical limits counts as missing, and a value whose
inputs are missing is reported as unavailable instead of being forecast.
Bundle files are only those this project wrote: joblib files can run code.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from src.data.forecast_gap import MIN_WIND_FOR_DIRECTION
from src.forecasting import features, forest, lstm

FOREST_MAX_SAMPLES = 100_000
# Frozen in docs/evaluation_freeze.json.
CHAMPIONS = {
    "temperature_c": "random_forest", "rain_occurrence": "random_forest",
    "uv_index": "random_forest", "relative_humidity_pct": "lstm", "precipitation_mm": "lstm",
    "wind_speed_ms": "lstm", "wind_u_ms": "lstm", "wind_v_ms": "lstm", "us_aqi": "lstm",
}
# output name -> (models needed, unit, limits, source that must be complete)
OUTPUTS = {
    "temperature_c": (("temperature_c",), "degC", (-10, 55), "weather"),
    "relative_humidity_pct": (("relative_humidity_pct",), "%", (0, 100), "weather"),
    "rainfall_mm": (("precipitation_mm",), "mm in the hour ending at target_time", (0, 200),
                    "weather"),
    "rain_probability": (("rain_occurrence",), "0-1, hour with 0.1 mm or more", (0, 1),
                         "weather"),
    "wind_speed_ms": (("wind_speed_ms",), "m/s", (0, 60), "weather"),
    "wind_direction_deg": (("wind_u_ms", "wind_v_ms"), "degrees the wind comes from", (0, 360),
                           "weather"),
    "us_aqi": (("us_aqi",), "US EPA AQI, modelled (CAMS)", (0, 500), "air"),
    "uv_index": (("uv_index",), "UV index, modelled (CAMS)", (0, 20), "air"),
}
EXPERIMENTAL = ("rainfall_mm", "rain_probability")
INPUT_LIMITS = {"temperature_2m": (-10, 55), "relative_humidity_2m": (0, 100),
                "precipitation": (0, 200), "wind_speed_10m": (0, 60),
                "wind_direction_10m": (0, 360), "us_aqi": (0, 1000), "uv_index": (0, 20)}
MAX_MISSING_SHARE = 0.10  # of the 48 sequence hours
MAX_EMPTY_FEATURES = 0.25  # of a forest's selected features
STALE_AFTER = pd.Timedelta(hours=2)
OLD_MODEL_AFTER = pd.Timedelta(days=30)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_table(frame: pd.DataFrame, label: str) -> None:
    index = frame.index
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        raise ValueError(f"{label}: timestamps must be timezone-aware")
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError(f"{label}: timestamps must be unique and in order")
    if (index != index.floor("h")).any():
        raise ValueError(f"{label}: timestamps must be whole hours")


def _within_limits(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Impossible or non-finite inputs become missing; returns how many."""
    out, rejected = frame.copy(), 0
    for column in out.columns:
        base = column.rsplit("_d", 1)[0] if column.endswith(("_d1", "_d2")) else column
        low, high = INPUT_LIMITS.get(base, (0, np.inf))
        bad = out[column].notna() & ~(out[column].between(low, high) & np.isfinite(out[column]))
        rejected += int(bad.sum())
        out.loc[bad, column] = np.nan
    return out, rejected


class Bundle:
    def __init__(self, manifest: dict, models: dict):
        self.manifest, self.models = manifest, models

    @classmethod
    def load(cls, folder: Path) -> "Bundle":
        """Every file must match the hash in the manifest before it is opened."""
        folder = Path(folder)
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if set(manifest["models"]) != set(CHAMPIONS):
            raise ValueError("the bundle does not hold the champion set")
        for name, entry in manifest["models"].items():
            checks = [(entry["file"], entry["sha256"])]
            if entry["family"] == "lstm":
                checks.append((entry["scaler_file"], entry["scaler_sha256"]))
            for file, expected in checks:
                if digest(folder / file) != expected:
                    raise ValueError(f"{file} does not match the manifest")
            # A promoted challenger may come from the other served family.
            if entry["family"] not in ("random_forest", "lstm"):
                raise ValueError(f"{name}: not a family this bundle serves")
        models = {}
        for name, entry in manifest["models"].items():
            path = folder / entry["file"]
            if entry["family"] == "random_forest":
                models[name] = (forest.load(path), entry["features"])
            else:
                import torch

                meta = json.loads((folder / entry["scaler_file"]).read_text(encoding="utf-8"))
                net = lstm.build(len(meta["scaler"]["horizon"][0]), meta["config"]["hidden"])
                net.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
                net.eval()
                models[name] = (net, meta)
        return cls(manifest, models)

    def _forest(self, name, table: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        model, columns = self.models[name]
        absent = [c for c in columns if c not in table]
        if absent:
            raise ValueError(f"{name}: features not available: {absent[:3]}")
        x = table[columns].to_numpy("float32")
        usable = np.isnan(x).mean(axis=1) <= MAX_EMPTY_FEATURES
        return forest.predict(name, model, x).astype("float64"), usable

    def _lstm(self, name, issue: pd.DataFrame, horizon: pd.DataFrame) -> np.ndarray:
        import torch

        net, meta = self.models[name]
        scaler = meta["scaler"]
        known = horizon[meta["horizon"][:-1]].to_numpy("float32")
        lead = (np.arange(1, 25) / lstm.HORIZONS).astype("float32")[:, None]
        sequence = lstm.scaled(issue[meta["sequence"]].to_numpy("float32"), scaler["sequence"])
        known = lstm.scaled(np.concatenate([known, lead], axis=1), scaler["horizon"])
        with torch.no_grad():
            value = net(torch.from_numpy(sequence[None]), torch.from_numpy(known[None]))[0]
            if name == "precipitation_mm":
                value = torch.nn.functional.softplus(value)
            elif name == "rain_occurrence":
                value = torch.sigmoid(value)
        mean, std = scaler["target"]
        return value.numpy().astype("float64") * std + mean

    def forecast(self, weather: pd.DataFrame, air: pd.DataFrame, issue_time,
                 now=None) -> dict:
        """All outputs for T+1..T+24, each with a status, plus provenance."""
        moment = pd.Timestamp(issue_time)
        now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
        if moment.tzinfo is None or moment != moment.floor("h"):
            raise ValueError("issue time must be a timezone-aware whole hour")
        moment = moment.tz_convert("UTC")
        if moment > now:
            raise ValueError("issue time is in the future")
        _check_table(weather, "weather")
        _check_table(air, "air")
        weather, bad_weather = _within_limits(weather)
        air, bad_air = _within_limits(air)

        hours = pd.date_range(end=moment, periods=lstm.STEPS, freq="h")
        issue = features.issue_features(weather, air, hours)
        horizon = features.horizon_features(weather, pd.DatetimeIndex([moment]))
        table = features.model_table(issue.iloc[[-1]], horizon)

        complete, warnings = {}, []
        for source, flag in (("weather", "wx_missing_lag_0h"), ("air", "aq24_missing_lag_0h")):
            missing = issue[flag].to_numpy()
            complete[source] = bool(missing[-1] == 0 and missing.mean() <= MAX_MISSING_SHARE)
            if not complete[source]:
                warnings.append(f"{source} inputs incomplete: {int(missing.sum())} of "
                                f"{lstm.STEPS} hours missing")
        if bad_weather or bad_air:
            warnings.append(f"{bad_weather + bad_air} input values outside limits were ignored")
        cutoff = pd.Timestamp(self.manifest["cutoff"])
        stale = bool(now - moment >= STALE_AFTER)
        if stale:
            warnings.append(f"stale: issue time is {(now - moment) / features.HOUR:.0f} h old")
        if moment - cutoff > OLD_MODEL_AFTER:
            warnings.append(f"models are {(moment - cutoff).days} days old")
        if moment < cutoff:
            warnings.append("models were trained on data after this issue time")

        raw, usable = {}, {}
        for name, entry in self.manifest["models"].items():
            if entry["family"] == "random_forest":
                raw[name], usable[name] = self._forest(name, table)
            else:
                raw[name] = self._lstm(name, issue, horizon)
                usable[name] = np.ones(24, bool)

        has_forecast = horizon["fc_missing"].to_numpy() == 0
        values, statuses = {}, {}
        for output, (needed, _, (low, high), source) in OUTPUTS.items():
            if output == "wind_direction_deg":
                value = forest.direction_from(raw["wind_u_ms"], raw["wind_v_ms"])
            else:
                value = raw[needed[0]]
            ok = has_forecast & complete[source] & np.isfinite(value)
            for name in needed:
                ok &= usable[name]
            clipped = np.clip(value, low, high)
            other = "air" if source == "weather" else "weather"
            status = np.full(24, "experimental" if output in EXPERIMENTAL else "ok", dtype=object)
            if not complete[other] and output not in EXPERIMENTAL:
                status[:] = "degraded"
            status[~np.isclose(clipped, value)] = "clipped"
            values[output], statuses[output] = np.where(ok, clipped, np.nan), np.where(
                ok, status, "unavailable")
        calm = values["wind_speed_ms"] < MIN_WIND_FOR_DIRECTION
        statuses["wind_direction_deg"][
            calm & (statuses["wind_direction_deg"] != "unavailable")] = "uncertain_low_wind"

        rows = []
        for i in range(24):
            rows.append({
                "horizon_h": i + 1,
                "target_time": (moment + features.HOUR * (i + 1)).isoformat(),
                "gfs_lead_day": int(horizon["fc_lead_day"].iloc[i]),
                "values": {o: {"value": None if np.isnan(values[o][i])
                               else round(float(values[o][i]), 4),
                               "status": str(statuses[o][i])} for o in OUTPUTS},
            })
        unavailable = sum(v["status"] == "unavailable" for r in rows for v in r["values"].values())
        state = ("unavailable" if unavailable == 24 * len(OUTPUTS)
                 else "degraded" if unavailable or stale or not all(complete.values()) else "ok")
        if unavailable:
            warnings.append(f"{unavailable} of {24 * len(OUTPUTS)} values unavailable")
        return {
            "issue_time": moment.isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": state, "stale": stale, "warnings": warnings,
            "units": {o: spec[1] for o, spec in OUTPUTS.items()},
            "experimental": list(EXPERIMENTAL),
            "notice": "Rainfall outputs are experimental and unsuitable for warnings. "
                      "Air quality and UV are modelled (CAMS), not station measurements.",
            "provenance": {
                "bundle": self.manifest["version"], "training_cutoff": self.manifest["cutoff"],
                "inputs": "Open-Meteo gfs_seamless previous-day runs; CAMS global",
                "newest_air_hour_used": (moment - features.HOUR
                                         * features.AIR_DELAY_HOURS).isoformat(),
                "models": {n: {"family": e["family"], "sha256": e["sha256"],
                               "last_label": e["last_label"]}
                           for n, e in self.manifest["models"].items()},
            },
            "forecasts": rows,
        }
