"""Drift Monitoring Agent. It reports; it never retrains or promotes.

Checks over the last `window_days`:
- missingness of the live inputs;
- input drift: PSI against the same season in 2024-2025;
- prediction drift: PSI of recorded forecasts against that season's values;
- performance: error of recorded forecasts whose reference value is published.
Each check says `ok`, `breach` or `insufficient_evidence`. Too little data is
never reported as either drift or health.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.agents import scoring
from src.agents.remote import common
from src.data.forecast_gap import MIN_WIND_FOR_DIRECTION, WET_MM
from src.forecasting.inference import EXPERIMENTAL

CONFIG = Path(__file__).resolve().parent.parent.parent / "config" / "drift_config.json"
REFERENCE = CONFIG.with_name("drift_reference.json")
REFERENCE_YEARS = (2024, 2025)  # 2026 is the retrospective test period
BINS = 10


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# -- distributions -----------------------------------------------------------
def season(month: int) -> tuple[int, ...]:
    """The month and its two neighbours."""
    return tuple((month - 1 + step) % 12 + 1 for step in (-1, 0, 1))


def distribution(values: np.ndarray) -> dict:
    edges = np.unique(np.quantile(values, np.linspace(0, 1, BINS + 1))[1:-1])
    return {"edges": [round(float(e), 4) for e in edges],
            "shares": [round(float(s), 6) for s in _shares(values, edges)],
            "n": int(len(values))}


def _shares(values: np.ndarray, edges) -> np.ndarray:
    counts = np.bincount(np.searchsorted(edges, values, side="right"), minlength=len(edges) + 1)
    return counts / max(len(values), 1)


def psi(reference: dict, values: np.ndarray) -> float:
    """Population stability index. Empty bins are floored so it stays finite."""
    expected = np.maximum(np.asarray(reference["shares"]), 1e-3)
    actual = np.maximum(_shares(values, reference["edges"]), 1e-3)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def build_reference(series: dict[str, pd.Series], config: dict) -> dict:
    """Per variable and month: the seasonal distribution, and a threshold taken
    from how much one year's windows already differ from the other year."""
    out = {"years": list(REFERENCE_YEARS), "variables": {}}
    for name, values in series.items():
        values = values[values.index.year.isin(REFERENCE_YEARS)].dropna()
        months = {}
        for month in range(1, 13):
            near = values[values.index.month.isin(season(month))]
            months[str(month)] = distribution(near.to_numpy())
        between = []
        for year, other in (REFERENCE_YEARS, REFERENCE_YEARS[::-1]):
            base = values[values.index.year == other]
            by_month = {m: distribution(base[base.index.month.isin(season(m))].to_numpy())
                        for m in range(1, 13)}
            for _, week in values[values.index.year == year].resample(f"{config['window_days']}D"):
                if len(week) >= config["min_samples"]:
                    between.append(psi(by_month[week.index[-1].month], week.to_numpy()))
        threshold = max(config["psi_floor"],
                        float(np.quantile(between, config["psi_quantile"])))
        out["variables"][name] = {"months": months, "threshold": round(threshold, 3),
                                  "calibration_windows": len(between)}
    return out


# -- checks ------------------------------------------------------------------
def _check(name: str, n: int, needed: int, value=None, threshold=None, detail: str = "") -> dict:
    status = ("insufficient_evidence" if n < needed or value is None
              else "breach" if value > threshold else "ok")
    return {"check": name, "status": status, "n": n, "needed": needed,
            "value": None if status == "insufficient_evidence" else round(value, 4),
            "threshold": threshold, "detail": detail}


def _window(series: pd.Series, end: pd.Timestamp, days: int) -> pd.Series:
    return series[(series.index > end - pd.Timedelta(days=days)) & (series.index <= end)]


def input_checks(inputs: pd.DataFrame | None, reference: dict, config: dict, now) -> list[dict]:
    end, days, needed = pd.Timestamp(now).floor("h"), config["window_days"], config["min_samples"]
    checks = []
    for name in config["inputs"]:
        present = (pd.Series(dtype="float64") if inputs is None or name not in inputs
                   else _window(inputs[name], end, days).dropna())
        if inputs is None:
            checks.append(_check(f"missing:{name}", 0, days * 24))
        else:
            share = 1 - len(present) / (days * 24)
            checks.append(_check(f"missing:{name}", days * 24, days * 24, share,
                                 config["max_missing_share"]))
        ref = reference["variables"][name]
        value = (psi(ref["months"][str(end.month)], present.to_numpy())
                 if len(present) >= needed else None)
        checks.append(_check(f"input:{name}", len(present), needed, value, ref["threshold"]))
    return checks


def prediction_checks(ledger: list[dict], reference: dict, config: dict, now) -> list[dict]:
    end, needed = pd.Timestamp(now).floor("h"), config["min_samples"]
    checks = []
    for metric in config["predictions"]:
        latest = {}  # newest issue per forecast hour, so no hour counts twice
        for row in ledger:  # ordered by issue time
            if row["metric"] == metric and row["status"] in ("ok", "degraded"):
                latest[pd.Timestamp(row["target_time"])] = row["predicted"]
        values = _window(pd.Series(latest, dtype="float64"), end, config["window_days"]) \
            if latest else pd.Series(dtype="float64")
        ref = reference["variables"][metric]
        value = (psi(ref["months"][str(end.month)], values.to_numpy())
                 if len(values) >= needed else None)
        checks.append(_check(f"prediction:{metric}", len(values), needed, value,
                             ref["threshold"]))
    return checks


def score(ledger: list[dict], actuals: pd.DataFrame, now, source: str) -> list[dict]:
    """`forecast_scores` rows for forecasts whose reference value was readable at
    `now`, matched on the target hour and metric.

    `actuals` is indexed by UTC hour; each value column `x` comes with
    `x_available_at`. ERA5 is about 6 days late and CAMS about 24 h, so recent
    forecasts stay unscored. The baseline is the reference value 24 hours before
    the target hour: a yardstick, as it was not published at issue time.
    """
    now = pd.Timestamp(now)
    if not ledger or actuals.empty:
        return []
    table = pd.DataFrame(ledger)
    when = pd.DatetimeIndex(pd.to_datetime(table["target_time"], utc=True, format="ISO8601"))
    made = pd.DatetimeIndex(pd.to_datetime(table["available_at"], utc=True, format="ISO8601"))
    early = made < when  # one made after its own hour is not a forecast
    speed = (actuals["wind_speed_ms"].reindex(when).to_numpy("float64")
             if "wind_speed_ms" in actuals else np.full(len(table), np.nan))
    actual, error, baseline, baseline_error = np.full((4, len(table)), np.nan)
    predicted = table["predicted"].to_numpy("float64")
    for metric in table["metric"].unique():
        column = {"rainfall_mm": "precipitation_mm",
                  "rain_probability": "precipitation_mm"}.get(metric, metric)
        if column not in actuals.columns:
            continue
        readable = actuals[f"{column}_available_at"].reindex(when) <= now
        use = (table["metric"] == metric).to_numpy() & early & readable.to_numpy()
        value = actuals[column].reindex(when).to_numpy("float64")
        before = actuals[column].reindex(when - pd.Timedelta(days=1)).to_numpy("float64")
        if metric == "rain_probability":
            value, before = (np.where(np.isnan(x), np.nan, x >= WET_MM) for x in (value, before))
        elif metric == "wind_direction_deg":
            use &= speed >= MIN_WIND_FOR_DIRECTION
        for guess, into in ((predicted, error), (before, baseline_error)):
            gap = np.abs(guess - value)
            if metric == "wind_direction_deg":
                gap = np.abs((guess - value + 180) % 360 - 180)
            into[use] = (gap ** 2 if metric == "rain_probability" else gap)[use]
        actual[use], baseline[use] = value[use], before[use]
    keep = np.isfinite(error)
    out = table.loc[keep, ["forecast_id", "city", "model_name", "model_version", "model_family",
                           "metric", "horizon_h", "target_time", "predicted"]]
    return out.assign(
        issue_time=table.loc[keep, "event_time"], actual=actual[keep], error=error[keep],
        baseline=baseline[keep], baseline_error=baseline_error[keep],
        experimental=out["metric"].isin(EXPERIMENTAL),
        **{**common(now, source), "event_time": out["target_time"]}).to_dict("records")


def performance_checks(scores: list[dict], config: dict, now) -> list[dict]:
    """The newest `window_days` of *scored* hours, however late the labels are."""
    needed = config["performance_min_samples"]
    frame = pd.DataFrame(scores, columns=["metric", "target_time", "error"])
    checks = []
    for metric, expected in config["reference_error"].items():
        part = frame[frame["metric"] == metric]
        hours = pd.Series(dtype="float64")
        if len(part):
            hours = part.groupby(pd.to_datetime(part["target_time"], utc=True))["error"].mean()
            hours = _window(hours, hours.index.max(), config["window_days"])
        value = float(hours.mean()) if len(hours) >= needed else None
        if len(hours) and pd.Timestamp(now) - hours.index.max() > pd.Timedelta(
                days=config["max_label_age_days"]):
            value = None  # old errors say nothing about the model today
        checks.append(_check(f"performance:{metric}", len(hours), needed, value,
                             round(expected * config["max_error_ratio"], 4),
                             f"2025 validation error {expected}"))
    return checks


def recommend(checks: list[dict], history: list[dict], window_end: str) -> dict:
    """Retraining is suggested for a performance breach, or for input drift that
    was also there in the previous monitored window. It is never started here."""
    previous_end = max((h["window_end"] for h in history if h["window_end"] < window_end),
                       default=None)
    before = {h["check"] for h in history
              if h["window_end"] == previous_end and h["status"] == "breach"}
    reasons = [c["check"] for c in checks if c["status"] == "breach"
               and (c["check"].startswith("performance:")
                    or (c["check"].startswith("input:") and c["check"] in before))]
    return {"retrain_recommended": bool(reasons), "reasons": reasons}


def monitor(store, inputs: pd.DataFrame | None, reference: dict, config: dict, now,
            actuals: pd.DataFrame | None = None, source: str = "reference",
            write: bool = True) -> dict:
    now = pd.Timestamp(now)
    since = (now - pd.Timedelta(days=60)).isoformat()
    ledger = store.ledger("target_time >= ?", (since,))
    recorded = ledger  # every model version is scored
    scored = {r["forecast_id"]: r for r in store.scores(since)}
    open_rows = [r for r in recorded if r["forecast_id"] not in scored]
    fresh = [] if actuals is None else score(open_rows, actuals, now, source)
    scored |= {r["forecast_id"]: r for r in fresh}
    # The checks use only the model now in use: a new champion must not inherit
    # the errors of the old one.
    version = ledger[-1]["model_version"] if ledger else 0
    ledger = [r for r in ledger if r["model_version"] == version]
    if write:
        store.add_scores(fresh)
    known = [r for r in scored.values() if r["model_version"] == version]
    checks = (input_checks(inputs, reference, config, now)
              + prediction_checks(ledger, reference, config, now)
              + performance_checks(known, config, now))
    window_end = now.date().isoformat()
    advice = recommend(checks, store.drift_history(), window_end)
    if write:
        store.add_drift(window_end, checks)
    counts = {s: sum(c["status"] == s for c in checks)
              for s in ("ok", "breach", "insufficient_evidence")}
    return {"window_end": window_end, "counts": counts, "checks": checks,
            "scored": len(fresh), "board": scoring.scoreboard(list(scored.values())),
            "coverage": scoring.coverage(recorded, set(scored), actuals, now), "model_version": version, **advice}
