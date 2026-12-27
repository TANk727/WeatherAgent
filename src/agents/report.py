"""Weather Report Agent: a short report built only from the forecast.

The deterministic text is the report. An LLM may optionally reword it; the
result is used only if it adds no number, keeps within length and makes no
claim of certainty or safety, and the limitations are appended by code either
way. The fixed text is kept as `plain_text`. No LLM is called unless a recorder
is passed in.
"""

from __future__ import annotations

import hashlib
import re

import pandas as pd

from src.agents import alerts, llm

LOCAL = "Asia/Karachi"
COMPASS = ("north", "north-east", "east", "south-east",
           "south", "south-west", "west", "north-west")
# Changes since the last report that justify a new one.
SIGNIFICANT_TEMPERATURE_C = 3.0


def _local(moment: str) -> str:
    return pd.Timestamp(moment).tz_convert(LOCAL).strftime("%a %H:%M")


def facts(forecast: dict | None, now) -> dict:
    """Ranges over the future hours; a metric with no usable value is absent."""
    out = {"available": False, "metrics": {}, "rain_probability_max": None}
    if not forecast:
        return out
    future = [r for r in forecast["forecasts"]
              if pd.Timestamp(r["target_time"]) > pd.Timestamp(now)]
    for metric in ("temperature_c", "relative_humidity_pct", "wind_speed_ms", "us_aqi",
                   "uv_index"):
        known = [(r, alerts._value(r["values"], metric)) for r in future]
        known = [(r, v) for r, v in known if v is not None]
        if not known:
            continue
        low = min(known, key=lambda pair: pair[1])
        high = max(known, key=lambda pair: pair[1])
        entry = {"min": round(low[1], 1), "max": round(high[1], 1), "hours": len(known),
                 "min_time": low[0]["target_time"], "max_time": high[0]["target_time"]}
        if metric == "wind_speed_ms":
            direction = high[0]["values"]["wind_direction_deg"]
            if direction["status"] in ("ok", "degraded"):
                entry["from"] = COMPASS[int((direction["value"] + 22.5) // 45) % 8]
        out["metrics"][metric] = entry
    rain = [r["values"]["rain_probability"]["value"] for r in future]
    rain = [v for v in rain if v is not None]
    if rain:
        out["rain_probability_max"] = round(max(rain) * 100)
    out.update(available=bool(out["metrics"]), issue_time=forecast["issue_time"],
               period_end=future[-1]["target_time"] if future else forecast["issue_time"],
               bundle=forecast["provenance"]["bundle"])
    return out


def render(found: dict, evaluation: dict) -> tuple[str, str]:
    """(body, limitations)."""
    limitations = [
        "These are model forecasts, not measurements. Air quality and UV come from the "
        "CAMS model, not from a station.",
        "Rainfall forecasts are experimental, failed their quality check for amounts, "
        "and must not be used for decisions.",
    ]
    if not found["available"]:
        return ("Karachi: no forecast is available right now. Conditions are unknown; "
                "this is not an all-clear.", "\n".join(limitations))
    lines = [f"Karachi forecast, issued {_local(found['issue_time'])} PKT, "
             f"to {_local(found['period_end'])} PKT."]
    wording = {
        "temperature_c": ("Temperature", " C"),
        "relative_humidity_pct": ("Relative humidity", "%"),
        "wind_speed_ms": ("Wind", " m/s"),
        "us_aqi": ("US AQI (modelled)", ""),
        "uv_index": ("UV index (modelled)", ""),
    }
    for metric, (label, unit) in wording.items():
        entry = found["metrics"].get(metric)
        if not entry:
            lines.append(f"{label}: not available.")
            continue
        text = (f"{label}: {entry['min']}{unit} to {entry['max']}{unit}, highest around "
                f"{_local(entry['max_time'])}")
        if "from" in entry:
            text += f", from the {entry['from']}"
        if entry["hours"] < 24:
            text += f" (only {entry['hours']} hours available)"
        lines.append(text + ".")
    if found["rain_probability_max"] is not None:
        lines.append(f"Rain (experimental): highest hourly probability "
                     f"{found['rain_probability_max']}%.")
    if evaluation["hazards"]:
        lines.append("Alerts:")
        for h in evaluation["hazards"]:
            lines.append(f"- {h['severity']} for {llm.AUDIENCES[h['audience']]}: "
                         f"{h['explanation']} {h['advice']}")
    elif evaluation["all_clear"]:
        lines.append("No alert threshold is reached in this forecast.")
    if evaluation["gaps"] or evaluation["stale"]:
        missing = ", ".join(g.replace("_", " ") for g in evaluation["gaps"]) or "all hazards"
        lines.append(f"Could not fully check: {missing}. Missing data is not an all-clear.")
    return "\n".join(lines), "\n".join(limitations)


def trigger(found: dict, changes: list[dict], previous: list[dict], now) -> str | None:
    """Why a report is due, or None. One daily report per Karachi date."""
    day = pd.Timestamp(now).tz_convert(LOCAL).date().isoformat()
    if not any(p["local_date"] == day for p in previous):
        return "daily"
    if any(c["change"] in ("new", "escalated") for c in changes):
        return "new_alert"
    last = previous[-1]["facts"]
    if found["available"] != last["available"]:
        return "availability_changed"
    old, new = last["metrics"], found["metrics"]
    if ("temperature_c" in old and "temperature_c" in new
            and abs(new["temperature_c"]["max"] - old["temperature_c"]["max"])
            >= SIGNIFICANT_TEMPERATURE_C):
        return "significant_change"
    if "us_aqi" in old and "us_aqi" in new:
        bands = [b["min"] for b in alerts.load_rules()["hazards"]["air_quality"]["bands"]]
        level = [sum(x["us_aqi"]["max"] >= b for b in bands) for x in (old, new)]
        if level[0] != level[1]:
            return "significant_change"
    return None


SYSTEM = (
    "You are a newspaper weather writer. Rewrite this Karachi forecast as a short news-style "
    "report of one or two paragraphs in plain English. Use only the facts given and copy "
    "numbers and times exactly as written. If alerts are listed, use the word alert, and give "
    "each one's severity, hazard and audience in the words used in the forecast. If the "
    "forecast says something is not available or could not be checked, say so using the word "
    "available; otherwise do not mention missing data. Call any rain figure experimental. "
    "Never say or imply that conditions are safe or certain. No headline, lists or markup.")
MISSING = re.compile(r"\b(unavailable|missing|not available|no\b[^.]* available)\b", re.I)


def polish(body: str, evaluation: dict, recorder: llm.Recorder) -> tuple[str, str]:
    """(text, generator). Falls back to `body` if there is no usable rewording."""
    try:
        text = recorder.ask("weather_report", SYSTEM, body)
    except llm.Unavailable:
        return body, "deterministic (LLM failed)"
    keep = {h["severity"] for h in evaluation["hazards"]}
    if evaluation["hazards"]:
        keep |= {"alert"} | {h["hazard"].replace("_", " ") for h in evaluation["hazards"]}
        keep |= {llm.AUDIENCES[h["audience"]] for h in evaluation["hazards"]}
    gaps = "not available" in body or "Could not fully check" in body
    if gaps:
        keep.add("available")
    if re.search(r"\brain", text, re.I):
        keep.add("experimental")
    wrong = llm.problems(text, body, tuple(sorted(keep)))
    if not gaps and " hours available" not in body and MISSING.search(text):
        wrong.append("invented missing data")
    if wrong:
        recorder.reject("; ".join(wrong))
        return body, "deterministic (LLM rejected: " + ", ".join(wrong) + ")"
    return text, "llm"


def build(forecast: dict | None, evaluation: dict, changes: list[dict],
          previous: list[dict], now, recorder: llm.Recorder | None = None) -> dict | None:
    now = pd.Timestamp(now)
    found = facts(forecast, now)
    reason = trigger(found, changes, previous, now)
    if not reason:
        return None
    body, limitations = render(found, evaluation)
    plain, generator = body, "deterministic"
    if recorder and found["available"]:
        body, generator = polish(body, evaluation, recorder)
    day = now.tz_convert(LOCAL).date().isoformat()
    # One id per Karachi date for the daily report, so a repeat is refused.
    identity = (f"{day}|daily" if reason == "daily" else
                f"{found.get('issue_time', now.floor('h').isoformat())}|{reason}")
    return {
        "report_id": hashlib.sha256(identity.encode()).hexdigest()[:24],
        "created_at": now.isoformat(), "trigger": reason, "generator": generator,
        "local_date": day, "facts": found,
        "alerts": [h["key"] for h in evaluation["hazards"]],
        "text": f"{body}\n\n{limitations}", "plain_text": f"{plain}\n\n{limitations}",
    }
