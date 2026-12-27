"""Live scores of recorded forecasts, summarised. Scoring itself is `drift.score`.

Reference values are ERA5 (weather) and CAMS (air quality, UV): both modelled,
not station measurements. ERA5 is about 6 days late and CAMS about 24 h, so a
forecast stays pending until its value is published.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BANDS = {"1-6": (1, 6), "7-12": (7, 12), "13-18": (13, 18), "19-24": (19, 24), "1-24": (1, 24)}
BASELINE = "value 24 h earlier"


def _metrics(part: pd.DataFrame, metric: str) -> dict:
    """Model and baseline on the same rows. `error` is absolute, or squared
    (Brier) for rain probability."""
    part = part[np.isfinite(part["baseline_error"])]
    out = {"rows": len(part)}
    if not len(part):
        return out
    if metric == "rain_probability":
        return {**out, "brier": round(part["error"].mean(), 4),
                "baseline_brier": round(part["baseline_error"].mean(), 4)}
    spread = ((part["actual"] - part["actual"].mean()) ** 2).sum()
    for name, column in (("", "error"), ("baseline_", "baseline_error")):
        squared = (part[column] ** 2).sum()
        out[f"{name}mae"] = round(part[column].mean(), 4)
        out[f"{name}rmse"] = round((squared / len(part)) ** 0.5, 4)
        # R2 means nothing for an angle, nor when every value is the same.
        out[f"{name}r2"] = (None if metric == "wind_direction_deg" or not spread
                            else round(1 - squared / spread, 4))
    return out


def scoreboard(scores: list[dict]) -> list[dict]:
    """One entry per model version, metric and horizon band that has scores."""
    if not scores:
        return []
    frame, out = pd.DataFrame(scores), []
    for (version, metric), group in frame.groupby(["model_version", "metric"]):
        for band, (low, high) in BANDS.items():
            part = group[group["horizon_h"].between(low, high)]
            if len(part):
                out.append({"model_version": int(version), "metric": metric, "horizons": band,
                            "experimental": bool(part["experimental"].any()),
                            **_metrics(part, metric)})
    return out


def coverage(ledger: list[dict], scored: set[str], actuals: pd.DataFrame | None, now) -> dict:
    """Per metric: scored, future, pending (value not published yet) and
    not_scorable (published, but calm wind, a gap or a late forecast)."""
    now, newest, out = pd.Timestamp(now), {}, {}
    for row in ledger:
        metric = row["metric"]
        if metric not in newest:
            column = {"rainfall_mm": "precipitation_mm",
                      "rain_probability": "precipitation_mm"}.get(metric, metric)
            newest[metric] = None
            if actuals is not None and column in actuals:
                known = actuals[column].notna() & (actuals[f"{column}_available_at"] <= now)
                newest[metric] = actuals.index[known].max() if known.any() else None
            out[metric] = dict.fromkeys(("scored", "pending", "future", "not_scorable"), 0)
        target, last = pd.Timestamp(row["target_time"]), newest[metric]
        state = ("scored" if row["forecast_id"] in scored else "future" if target > now
                 else "pending" if last is None or target > last else "not_scorable")
        out[metric][state] += 1
    return out


def markdown(board: list[dict], covered: dict) -> str:
    lines = ["| Metric | Scored | Pending label | Future | Not scorable |", "|---|---|---|---|---|"]
    lines += [f"| {m} | {c['scored']} | {c['pending']} | {c['future']} | {c['not_scorable']} |"
              for m, c in covered.items()]
    if board:
        lines += ["", f"Reference: ERA5 and CAMS (modelled). Baseline: {BASELINE}.", "",
                  "| Model version | Metric | Hours ahead | Rows | Score | Baseline |",
                  "|---|---|---|---|---|---|"]
    for b in board:
        text = [", ".join(f"{k.upper()} {b[p + k]}" for k in ("mae", "rmse", "r2", "brier")
                          if b.get(p + k) is not None) or "-" for p in ("", "baseline_")]
        name = b["metric"] + (" (experimental)" if b["experimental"] else "")
        lines.append(f"| {b['model_version']} | {name} | {b['horizons']} | {b['rows']} | "
                     f"{text[0]} | {text[1]} |")
    return "\n".join(lines)
