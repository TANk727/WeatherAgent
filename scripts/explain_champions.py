"""Explain the champion models with SHAP. Trains nothing, uploads nothing.

    python scripts/explain_champions.py            # overall: docs/explanations.json, chart
    python scripts/explain_champions.py --live     # the forecast for the current hour

The overall run needs the local feature tables; it also writes the background
cases the live run uses.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.eda import svg
from src.forecasting import explain, features, inference, lstm

ROOT = Path(__file__).resolve().parent.parent
TABLES = ROOT / "data" / "processed" / "features"
SUMMARY = ROOT / "docs" / "explanations.json"
CHART = ROOT / "docs" / "figures" / "shap_importance.svg"
LIVE = ROOT / "data" / "processed" / "explanations" / "latest.json"
STEP_HOURS = 221  # 5 more than whole days, so the cases cover every hour of the day
CASES, BACKGROUND_CASES, OVERALL_PERMUTATIONS = 39, 24, 10
CHARTED = {"temperature_c": "Temperature (C)", "relative_humidity_pct": "Humidity (%)",
           "wind_speed_ms": "Wind speed (m/s)", "us_aqi": "US AQI, modelled",
           "uv_index": "UV index, modelled", "rain_occurrence": "Rain probability, experimental"}


def cases(issue: pd.DataFrame, horizon: pd.DataFrame, first_back: int, step: int, count: int):
    """`count` positions going back from the newest row, with complete inputs only."""
    flags = issue[["wx_missing_lag_0h", "aq24_missing_lag_0h"]].max(axis=1).to_numpy()
    bad = horizon["fc_missing"].to_numpy().reshape(-1, lstm.HORIZONS).max(axis=1)
    chosen = [p for p in range(len(issue) - 1 - first_back, lstm.STEPS + 200, -step)[:count]
              if flags[p - lstm.STEPS + 1:p + 1].max() == 0 and bad[p] == 0]
    return np.array(chosen)


def overall(bundle) -> dict:
    issue = pd.read_parquet(TABLES / "issue_features.parquet")
    horizon = pd.read_parquet(TABLES / "horizon_features.parquet")
    times = issue.index
    if not pd.DatetimeIndex(horizon["issue_time"][::lstm.HORIZONS]).equals(times):
        raise ValueError("the feature tables do not match")
    hourly = issue[list(lstm.SEQUENCE)].to_numpy("float32")
    known_columns = next(m[1]["horizon"] for n, m in bundle.models.items()
                         if bundle.manifest["models"][n]["family"] == "lstm")

    def rows(position: int) -> pd.DataFrame:
        return horizon.iloc[position * lstm.HORIZONS:(position + 1) * lstm.HORIZONS]

    def known(position: int) -> np.ndarray:
        return explain.horizon_array(rows(position), known_columns)

    back = cases(issue, horizon, 100, 365 * 24 // BACKGROUND_CASES + 1, BACKGROUND_CASES)
    background = lstm.windows(hourly, back), np.stack([known(p) for p in back])
    np.savez_compressed(explain.BACKGROUND, sequence=background[0], known=background[1],
                        sequence_columns=np.array(lstm.SEQUENCE),
                        issue_times=np.array([times[p].isoformat() for p in back]))

    chosen = cases(issue, horizon, 0, STEP_HOURS, CASES)
    table = features.model_table(issue.iloc[np.sort(chosen)],
                                 pd.concat([rows(p) for p in np.sort(chosen)]))
    models = {}
    for name, (model, detail) in bundle.models.items():
        started = time.time()
        family = bundle.manifest["models"][name]["family"]
        if family == "random_forest":
            # Every other hour ahead keeps the run short.
            found = explain.explain_forest(name, model, detail,
                                           table[detail].to_numpy("float32")[::2])
            groups, parts, base = found["groups"], found["parts"], found["base"]
        else:
            each = []
            for p in chosen:
                each.append(explain.explain_lstm(
                    name, model, detail, hourly[p - lstm.STEPS + 1:p + 1], known(p),
                    background, OVERALL_PERMUTATIONS))
            groups = each[0]["groups"]
            parts = np.concatenate([e["parts"] for e in each], axis=1)
            base = np.concatenate([e["base"] for e in each])
        size = np.abs(parts).mean(axis=1)
        order = np.argsort(-size)
        unit = next((spec[1] for spec in inference.OUTPUTS.values() if spec[0] == (name,)), "m/s")
        models[name] = {"family": family, "unit": unit, "base": round(float(base.mean()), 4),
                        "values_explained": parts.shape[1],
                        "mean_abs": {groups[i]: round(float(size[i]), 5) for i in order}}
        print(f"{name}: {time.time() - started:.0f} s, "
              f"{', '.join(list(models[name]['mean_abs'])[:3])}", flush=True)
    return {
        "note": "Mean absolute SHAP value per group of inputs, in the unit of the forecast. "
                "It shows what the model uses. It is not a cause and not a score.",
        "bundle": bundle.manifest["version"],
        "manifest_sha256": inference.digest(FOLDER / "manifest.json"),
        "cases": {"issue_times": len(chosen), "first": times[chosen.min()].isoformat(),
                  "last": times[chosen.max()].isoformat(),
                  "note": "The models were also trained on this period."},
        "models": models}


def chart(summary: dict, top: int = 6) -> str:
    """Horizontal bars, one panel and scale per model."""
    width, row, left = 440, 24, 168
    height = 40 + top * row + 16
    body = []
    for at, (name, title) in enumerate(CHARTED.items()):
        x0, y0 = 16 + (at % 2) * (width + 16), 60 + (at // 2) * height
        body.append(svg._text(x0, y0 + 16, title, 13, svg.INK, "start", "600"))
        values = list(summary["models"][name]["mean_abs"].items())[:top]
        room = width - left - 60
        for i, (group, value) in enumerate(values):
            y, length = y0 + 28 + i * row, max(room * value / values[0][1], 4)
            x = x0 + left
            body.append(svg._text(x - 8, y + 12, group, 11, svg.INK, "end"))
            body.append(f'<path d="M{x} {y}h{length - 4:.1f}q4 0 4 4v8q0 4 -4 4h-{length - 4:.1f}z" '
                        f'fill="{svg.BLUE}"/>')
            body.append(svg._text(x + length + 6, y + 12, f"{value:.2g}", 11, svg.MUTED, "start"))
        body.append(f'<line x1="{x0 + left}" x2="{x0 + left}" y1="{y0 + 24}" '
                    f'y2="{y0 + 28 + top * row - 4}" stroke="{svg.AXIS}"/>')
    return svg.document(2 * width + 48, 60 + 3 * height, "What each champion model uses most",
                        "Average size of each input group's effect on the forecast (mean absolute "
                        "SHAP value), in the unit shown. Scales differ between panels.", body)


def live(bundle) -> dict:
    from src.agents import runtime
    from src.config import load_settings

    _, load_inputs = runtime.providers(load_settings())
    weather, air = load_inputs()
    now = pd.Timestamp.now(tz="UTC")
    found = explain.explain(bundle, weather, air, now.floor("h"), explain.load_background(),
                            now=now)
    for entry in found["models"].values():
        for key in ("base", "parts", "forecast"):
            entry[key] = np.round(entry[key], 5).tolist()
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args(argv)
    bundle = inference.Bundle.load(FOLDER)
    if args.live:
        found = live(bundle)
        LIVE.parent.mkdir(parents=True, exist_ok=True)
        LIVE.write_text(json.dumps(found), encoding="utf-8")
        for name, entry in found["models"].items():
            parts = np.array(entry["parts"])
            hour = int(np.argmax(entry["forecast"]))
            order = np.argsort(-np.abs(parts[:, hour]))[:3]
            print(f"{name} highest at +{hour + 1} h: {entry['forecast'][hour]:.3g} = "
                  f"{entry['base'][hour]:.3g} usual, " + ", ".join(
                      f"{entry['groups'][i]} {parts[i, hour]:+.2g}" for i in order))
        return 0
    summary = overall(bundle)
    SUMMARY.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    CHART.write_text(chart(summary), encoding="utf-8")
    return 0


FOLDER = ROOT / "models" / "production" / (
    ROOT / "models" / "production" / "LATEST").read_text(encoding="utf-8").strip()

if __name__ == "__main__":
    raise SystemExit(main())
