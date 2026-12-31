"""Everything the dashboard component shows, as one JSON-safe dict.

`build` is pure: a snapshot (`src/dashboard/snapshot.py`) and a time go in. All
formatting that carries meaning (rounding, units, Karachi time, categories)
happens here, so the browser only lays it out. Every string is HTML-escaped on
the way out, because the browser writes these strings into markup.
"""

from __future__ import annotations

import html

import pandas as pd

from src.agents.alerts import heat_index_f
from src.dashboard import data

AUDIENCES = {"general": "Everyone", "sensitive": "Sensitive groups", "outdoor": "Outdoor workers"}
NAMES = {"forecast": "The forecast", "runs": "The list of runs",
         "states": "Alerts and the report", "calls": "The LLM call log",
         "drift": "The drift checks", "scores": "Live scores"}
KEYS = {  # metric -> short key used by the frontend
    "temperature_c": "temp", "relative_humidity_pct": "hum", "wind_speed_ms": "wind",
    "wind_direction_deg": "dir", "us_aqi": "aqi", "uv_index": "uv",
    "rain_probability": "rain", "rainfall_mm": "mm",
}
AQI_BANDS = ((50, "Good"), (100, "Moderate"), (150, "Unhealthy for sensitive groups"),
             (200, "Unhealthy"), (300, "Very unhealthy"), (500, "Hazardous"))
UV_BANDS = ((2, "Low"), (5, "Moderate"), (7, "High"), (10, "Very high"))  # WHO
SIGNALS = {
    "temperature_2m_d1": "Temperature input (GFS)",
    "relative_humidity_2m_d1": "Humidity input (GFS)",
    "wind_speed_10m_d1": "Wind input (GFS)", "us_aqi": "US AQI", "uv_index": "UV index",
    "temperature_c": "Temperature forecast", "relative_humidity_pct": "Humidity forecast",
    "wind_speed_ms": "Wind speed forecast", "wind_direction_deg": "Wind direction forecast",
    "rain_probability": "Rain probability forecast", "rainfall_mm": "Rainfall forecast",
}
SHAP = {  # explanation target -> (name, unit of the SHAP value, forecast it belongs to)
    "temperature_c": ("Temperature", "°C", "temp"),
    "relative_humidity_pct": ("Humidity", "percentage points", "hum"),
    "wind_speed_ms": ("Wind speed", "m/s", "wind"),
    "wind_u_ms": ("East-west wind", "m/s", "wind"),
    "wind_v_ms": ("North-south wind", "m/s", "wind"),
    "us_aqi": ("US AQI", "AQI points", "aqi"),
    "uv_index": ("UV index", "UV index points", "uv"),
    "rain_occurrence": ("Rain probability (experimental)", "probability, 0 to 1", "rain"),
    "precipitation_mm": ("Rainfall amount (failed its check)", "mm", "rain"),
}
DISCLOSURE = ("The 2026 errors belong to the frozen models, on data that had already been "
              "inspected. The models running now were refitted on more data and have no holdout "
              "score.")
FAMILIES = {"random_forest": "Random Forest", "lstm": "LSTM", "sarimax": "SARIMAX"}
ALERT_METRICS = {  # hazard -> (name, forecast column, unit)
    "uv": ("UV index", "uv_index", ""), "wind": ("wind speed", "wind_speed_ms", " m/s"),
    "air_quality": ("US AQI", "us_aqi", ""), "heat": ("heat index", None, " °F"),
}
BASELINES = {"Always zero": "an always-zero forecast", "Climatology": "climatology",
             "Persistence": "persistence", "GFS": "GFS"}
REPORT_DUE = pd.Timedelta(hours=26)  # a daily report, plus late runs
CALLS_WITH_TEXT = 25  # prompts are long and the payload is sent on every refresh


def _long(moment) -> str:
    at = data.local(moment)
    return f"{at:%A} {at.day} {at:%B}, {at:%H:%M}"


def _number(value: float, digits: int) -> str:
    return f"{value:.{digits}f}"


def _three(value: float) -> str:
    return f"{value:#.3g}".rstrip(".")


def _band(value: float, bands: tuple, last: str) -> str:
    return next((name for top, name in bands if round(value) <= top), last)


def _notices(found: dict | None, load_failed: bool) -> list[dict]:
    if found is None:
        return [{"level": "error",
                 "text": "The data could not be read just now. Try again in a few minutes."}]
    out = []
    if load_failed:
        out.append({"level": "warning", "text": "New data could not be read just now. Showing "
                    f"what was read at {data.clock(found['read_at'])}."})
    for name, label in NAMES.items():
        part = found["parts"].get(name)
        if part is None:
            out.append({"level": "error", "text": f"{label} could not be read just now."})
        elif part["as_of"] != found["read_at"]:
            out.append({"level": "warning", "text": f"{label} could not be updated. Showing what "
                        f"was read at {data.clock(part['as_of'])}."})
    return out


def _forecast(forecast: dict | None, now) -> dict | None:
    frame = data.hours(forecast)
    if frame.empty:
        return None
    issued = pd.Timestamp(forecast["issued"])
    series = {}
    for metric, key in KEYS.items():
        digits = data.METRICS[metric][2]
        values = [None if pd.isna(v) else float(v) for v in frame[metric]]
        series[key] = {"values": values,
                       "text": [None if v is None else _number(v, digits) for v in values]}
    series["aqi"]["band"] = [None if v is None else
                             next((i for i, (top, _) in enumerate(AQI_BANDS) if round(v) <= top), 5)
                             for v in series["aqi"]["values"]]
    series["uv"]["band"] = [None if v is None else _band(v, UV_BANDS, "Extreme")
                            for v in series["uv"]["values"]]
    calm = [bool(c) for c in frame["calm"]]
    series["dir"]["from"] = [None if v is None or still else data.compass(v)
                             for v, still in zip(series["dir"]["values"], calm)]
    # A total over some of the hours would read as the total for all of them.
    total = frame["rainfall_mm"].sum(min_count=len(frame))
    return {
        "issued": _long(issued), "issued_short": data.clock(issued),
        "version": forecast["version"],
        "age_hours": int(round((now - issued) / pd.Timedelta(hours=1))),
        "stale": bool(now - issued > data.STALE_AFTER),
        "hours": [{"time": data.clock(t), "hour": int(data.local(t).hour)} for t in frame.index],
        "series": series, "calm": calm,
        "rain_total": None if pd.isna(total) else _number(total, 1),
    }


def _latest(alert: dict, frame: pd.DataFrame, issued, now) -> str | None:
    """What the newest forecast says for the rest of an alert's period. The alert
    keeps the values of the run that recorded it, so the two can differ."""
    if frame.empty or alert["hazard"] not in ALERT_METRICS:
        return None
    name, column, unit = ALERT_METRICS[alert["hazard"]]
    rest = frame[(frame.index > now) & (frame.index < pd.Timestamp(alert["expires_at"]))]
    if column:
        values = rest[column].dropna()
    else:
        values = rest[["temperature_c", "relative_humidity_pct"]].dropna().apply(
            lambda r: heat_index_f(r.iloc[0], r.iloc[1]), axis=1)
    head = f"Latest forecast, issued {data.clock(issued)}"
    if values.empty:
        return f"{head}, has no {name} value for the rest of this period."
    at = values.idxmax()
    return (f"{head}: for the rest of this period, {name} peaks at {values[at]:.1f}{unit}, "
            f"{data.clock(at)}.")


def _alerts(states: list[dict] | None, forecast: dict | None, raw: dict | None, now) -> dict:
    state = next(iter(states or []), None)
    frame = data.hours(raw)
    items = [{"severity": a["severity"],
              "title": f"{AUDIENCES[a['audience']]}: {data.hazard(a['hazard'])} {a['severity']}",
              "from": data.clock(a["start"]), "to": data.clock(a["expires_at"]),
              "recorded": data.clock(a.get("updated_at") or state["event_time"]),
              "text": data.alert_text(a),
              "latest": _latest(a, frame, raw["issued"], now) if forecast else None}
             for a in data.active_alerts(state, now)]
    return {"known": states is not None, "saved": state is not None,
            "checked": bool(state and forecast and not forecast["stale"]), "items": items}


def _writer(generator: str) -> str:
    if generator == "llm":
        return "Worded by an LLM and checked against the forecast."
    if "rejected" in generator:
        return ("Written by fixed rules, not an LLM, because the LLM draft failed the grounding "
                "check.")
    if "failed" in generator:
        return "Written by fixed rules, not an LLM, because the LLM call failed."
    return "Written by fixed rules, not an LLM."


def _report(states: list[dict] | None, forecast: dict | None, issued) -> dict | None:
    report = states[0].get("report") if states else None
    if not report:
        return None
    return {
        "written": _long(report["created_at"]), "written_short": data.clock(report["created_at"]),
        "llm": report["generator"] == "llm", "writer": _writer(report["generator"]),
        # A report is kept until something changes, so it can describe an earlier forecast.
        "outdated": bool(forecast and pd.Timestamp(report["created_at"]) < issued),
        "lines": [{"bullet": line.startswith("- "), "text": line.removeprefix("- ")}
                  for line in report["text"].split("\n") if line],
    }


def _runs(runs: list[dict] | None, expected: int) -> list[dict] | None:
    if runs is None:
        return None
    return [{"issued": data.clock(r["issued"]), "saved": data.clock(r["saved"]),
             "values": r["values"], "complete": r["values"] >= expected,
             "minutes": int((pd.Timestamp(r["saved"]) - pd.Timestamp(r["issued"]))
                            / pd.Timedelta(minutes=1))} for r in runs]


def _changes(states: list[dict] | None) -> list[dict] | None:
    if states is None:
        return None
    return [{"time": data.clock(s["event_time"]), "change": c["change"].capitalize(),
             "alert": data.hazard(c["key"].split(":")[0]),
             "audience": AUDIENCES.get(c["key"].split(":")[-1], c["key"].split(":")[-1]),
             "severity": c["severity"].capitalize()}
            for s in states for c in s["changes"]]


def _calls(calls: list[dict] | None) -> list[dict] | None:
    if calls is None:
        return None
    newest = sorted(calls, key=lambda c: c["event_time"], reverse=True)
    return [{"time": data.clock(c["event_time"]),
             "agent": c["agent"].replace("_", " ").capitalize(), "model": c["model"],
             "status": c["status"], "latency_ms": c["latency_ms"],
             "problem": "Failed the grounding check" if c["error_type"] == "NotGrounded"
                        else c["error_type"] or None,
             "prompt": c["prompt"] if i < CALLS_WITH_TEXT else None,
             "response": c["response"] if i < CALLS_WITH_TEXT else None}
            for i, c in enumerate(newest)]


def _drift(rows: list[dict] | None) -> dict | None:
    if rows is None:
        return None
    labels = {"ok": "Within limits", "breach": "Drift detected",
              "insufficient_evidence": "Insufficient data"}
    out = [{"type": r["drift_type"].capitalize(), "signal": SIGNALS.get(r["metric"], r["metric"]),
            # A status this page does not know is not evidence of drift.
            "status": r["status"] if r["status"] in labels else "unavailable",
            "label": "Over the missing-data limit" if r["status"] == "breach"
                     and r["drift_type"] == "missing data"
                     else labels.get(r["status"], "Unavailable"),
            "score": None if r["score"] is None else f"{r['score']:.4g}",
            "limit": None if r["threshold"] is None else f"{r['threshold']:.4g}",
            "samples": r["samples"], "action": str(r["action"] or "none").capitalize(),
            "checked": data.clock(r["event_time"])} for r in rows]
    counts = {key: sum(r["status"] == status for r in out) for key, status in
              (("ok", "ok"), ("breach", "breach"), ("waiting", "insufficient_evidence"),
               ("unavailable", "unavailable"))}
    words = (("breach", "with drift detected"), ("ok", "within limits"),
             ("waiting", "awaiting data"), ("unavailable", "unavailable"))
    return {"rows": out, **counts,
            "summary": ", ".join(f"{counts[k]} {w}" for k, w in words if counts[k])}


def _scores(board: list[dict] | None) -> dict | None:
    if board is None:
        return None
    rows = []
    for b in board:
        if b["horizons"] != "1-24" or not b["rows"]:
            continue
        brier = "brier" in b
        model = b.get("brier", b.get("mae"))
        baseline = b.get("baseline_brier", b.get("baseline_mae"))
        name, unit, _ = data.METRICS[b["metric"]]
        rows.append({
            "metric": name, "key": KEYS[b["metric"]], "version": b["model_version"],
            "measure": "Brier" if brier else "MAE", "unit": "" if brier else unit,
            "model": _three(model), "baseline": _three(baseline),
            "hours": b["rows"],
            "reduction": round((1 - model / baseline) * 100) if baseline else None,
            "better": bool(model < baseline),
        })
    scored = {r["metric"] for r in rows}
    return {"rows": rows, "waiting": [n for n, _, _ in data.METRICS.values() if n not in scored]}


def _claim(measure: str, score: float, simple: str, other: float, passed: bool) -> str:
    named = "Brier score" if measure == "Brier" else measure
    baseline = BASELINES.get(simple, simple)
    if not passed:
        return f"No lower {named} than {baseline} in the 2026 retrospective evaluation."
    return (f"{round((1 - score / other) * 100)}% lower {named} than {baseline} "
            "in the 2026 retrospective evaluation.")


def _past() -> dict:
    keys = ("temp", "hum", "wind", "dir", "aqi", "uv", "rain", "mm")  # data.PAST order
    rows = []
    for key, (metric, model, measure, score, simple, other, passed) in zip(keys, data.PAST):
        name, _, unit = metric.partition(" (")
        rows.append({"key": key, "metric": name, "unit": "" if measure == "Brier" else unit[:-1],
                     "model": model, "measure": measure, "score": _three(score),
                     "base": simple, "base_score": _three(other), "score_value": score,
                     "base_value": other, "passed": passed,
                     "reduction": round((1 - score / other) * 100) if passed else None,
                     "claim": _claim(measure, score, simple, other, passed)})
    return {"rows": rows, "note": DISCLOSURE}


def _shap(explanations: dict | None) -> list[dict]:
    models = (explanations or {}).get("models", {})
    return [{"target": target, "key": key, "name": name, "unit": unit,
             "family": FAMILIES.get(models[target].get("family"), models[target].get("family")),
             "inputs": [{"name": n, "value": v, "text": f"{v:.2g}"}
                        for n, v in list(models[target]["mean_abs"].items())[:8]]}
            for target, (name, unit, key) in SHAP.items() if target in models]


def _agents(forecast, alerts, report, runs, drift, parts, now) -> list[dict]:
    def agent(key, title, state, summary, detail):
        return {"id": key, "title": title, "state": state, "summary": summary, "detail": detail}

    latest = runs[0] if runs else None
    missing = forecast and any(v is None for key, part in forecast["series"].items()
                               if key != "mm" for v in part["values"])
    if not forecast:
        ingest = ("unavailable", "No recent forecast",
                  "The snapshot does not record ingestion itself, and no recent forecast shows "
                  "that inputs arrived.")
    elif forecast["stale"]:
        ingest = ("delayed", f"Last used {forecast['issued_short']}",
                  "Newer hourly forecasts have not arrived, so newer inputs may be missing.")
    elif missing:
        ingest = ("warn", "Some inputs missing",
                  "At least one forecast was not made because its inputs were missing.")
    else:
        ingest = ("ok", f"Used {forecast['issued_short']}",
                  "Weather and air-quality inputs reached the newest forecast.")

    if not latest:
        made = ("unavailable", "No saved run", "No forecast run was found in the last two days.")
    else:
        done = sum(r["complete"] for r in runs)
        state = ("delayed" if forecast and forecast["stale"]
                 else "ok" if latest["complete"] else "warn")
        late = "Newer hourly runs have not arrived. " if state == "delayed" else ""
        made = (state, f"Saved {latest['saved']}",
                f"{late}{done} of {len(runs)} recent runs saved every value.")

    if not alerts["saved"]:
        alert = ("unavailable", "No check saved", "No alert check was saved in the last week.")
    else:
        count = len(alerts["items"])
        summary = (f"{count} active" if count else "None active") if alerts["checked"] \
            else "Not checked recently"
        late = "" if alerts["checked"] else "Alerts are checked with each hourly forecast. "
        alert = ("ok" if alerts["checked"] else "delayed", summary,
                 f"{late}Alerts cover heat, wind, air quality and UV, not rain. Nothing is sent to "
                 "anyone yet.")

    if not report:
        written = ("unavailable", "No report", "No weather report is saved.")
    else:
        # One report a day, or on a real change, so an earlier one is normal.
        late = now - pd.Timestamp(parts["states"][0]["report"]["created_at"]) > REPORT_DUE
        state = ("delayed" if late else "earlier" if report["outdated"]
                 else "ok" if report["llm"] else "fallback")
        summary = f"Written {report['written_short']}" + (", before the latest forecast"
                                                          if report["outdated"] else "")
        written = (state, summary, report["writer"])

    if not drift or not drift["rows"]:
        check = ("unavailable", "No check saved", "No drift check was saved in the last three "
                 "weeks.")
    else:
        state = ("warn" if drift["breach"] else "ok" if drift["ok"]
                 else "waiting" if drift["waiting"] else "unavailable")
        check = (state, drift["summary"],
                 f"{drift['summary']}. A check awaiting data has not failed.")

    # A table that could not be read says nothing about what is in it.
    unread = ("unavailable", "Could not be read", "This could not be read just now.")
    if "forecast" not in parts:
        ingest = unread
    if runs is None:
        made = unread
    if not alerts["known"]:
        alert = written = unread
    if drift is None:
        check = unread

    return [agent("data", "Hourly Data Ingestion", *ingest),
            agent("forecast", "Forecast Agent", *made), agent("alert", "Alert Agent", *alert),
            agent("report", "Report Agent", *written), agent("drift", "Drift Monitor", *check)]


def _escaped(value):
    if isinstance(value, dict):
        return {k: _escaped(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_escaped(v) for v in value]
    return html.escape(value) if isinstance(value, str) else value


def valid_climate(climate) -> dict | None:
    """The climate aggregates, or None if the file is not what the page draws."""
    try:
        profiles = climate["month"]
        ok = (climate["format"] == 1 and profiles
              and all(len(climate["month"][n]) == 12 and len(climate["hour"][n]) == 24
                      and len(climate["dist"][n]["hours"]) == 20 and len(climate["acf"][n]) == 72
                      for n in profiles)
              and all(len(shares) == 16 for shares in climate["rose"].values())
              and len(climate["corr"]["matrix"]) == len(climate["corr"]["labels"])
              and all(len(row) == len(climate["corr"]["labels"]) and all(-1 <= v <= 1 for v in row)
                      for row in climate["corr"]["matrix"])
              and climate["pm"] and climate["rain"] and climate["period"]["from"]
              and climate["attribution"])
    except (KeyError, TypeError, AttributeError):
        return None
    return climate if ok else None


def build(found: dict | None, now, *, load_failed: bool = False,
          explanations: dict | None = None, climate: dict | None = None) -> dict:
    now = pd.Timestamp(now)
    parts = {n: p["value"] for n, p in (found or {}).get("parts", {}).items()}
    states = parts.get("states")
    forecast = _forecast(parts.get("forecast"), now)
    issued = pd.Timestamp(parts["forecast"]["issued"]) if forecast else None
    expected = len(data.METRICS) * 24
    alerts = _alerts(states, forecast, parts.get("forecast"), now)
    report = _report(states, forecast, issued)
    runs = _runs(parts.get("runs"), expected)
    drift = _drift(parts.get("drift"))
    return _escaped({
        "notices": _notices(found, load_failed),
        "updated": data.clock(found["read_at"]) if found else None,
        # Snapshots published before the fallback existed came from Hopsworks.
        "source": found.get("source", "Hopsworks") if found else None,
        "forecast": forecast, "forecast_known": "forecast" in parts, "alerts": alerts, "report": report, "runs": runs,
        "expected_values": expected, "changes": _changes(states), "calls": _calls(parts.get("calls")),
        "drift": drift, "scores": _scores(parts.get("scores")), "past": _past(),
        "shap": _shap(explanations), "climate": valid_climate(climate),
        "aqi_bands": [{"top": top, "name": name} for top, name in AQI_BANDS],
        "agents": _agents(forecast, alerts, report, runs, drift, parts, now),
    })
