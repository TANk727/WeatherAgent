"""Alert Agent: deterministic rules over the forecast, with a lifecycle.

`evaluate` turns one forecast into hazards per audience and lists what could
not be judged. `update` compares that with the stored alerts and returns what
changed. Nothing is ever cleared, or called all clear, on missing or stale
data. Experimental outputs (rainfall) can never be used by a rule.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import pandas as pd

from src.forecasting import inference

RULES = Path(__file__).resolve().parent.parent.parent / "config" / "alert_rules.json"
# Statuses whose values may be judged. Experimental and clipped values may not.
USABLE = ("ok", "degraded", "uncertain_low_wind")
DERIVED = {"heat_index_f": ("temperature_c", "relative_humidity_pct")}
HOUR = pd.Timedelta(hours=1)
LOCAL = "Asia/Karachi"


def load_rules(path: Path = RULES) -> dict:
    rules = json.loads(Path(path).read_text(encoding="utf-8"))
    for name, hazard in rules["hazards"].items():
        needed = DERIVED.get(hazard["metric"], (hazard["metric"],))
        for metric in needed:
            if metric not in inference.OUTPUTS:
                raise ValueError(f"{name}: unknown metric {metric}")
            if metric in inference.EXPERIMENTAL:
                raise ValueError(f"{name}: experimental outputs cannot raise alerts")
        minimums = [b["min"] for b in hazard["bands"]]
        if minimums != sorted(minimums) or not hazard.get("source"):
            raise ValueError(f"{name}: bands must be ascending and cite a source")
        for band in hazard["bands"]:
            if set(band["severity"].values()) - set(rules["severities"]):
                raise ValueError(f"{name}: unknown severity")
    return rules


def heat_index_f(temperature_c: float, humidity: float) -> float:
    """NWS Rothfusz regression. It applies from about 80 F; below that the air
    temperature is returned, which is under every alert band. The NWS low and
    high humidity adjustments are not applied."""
    t = temperature_c * 9 / 5 + 32
    if t < 80:
        return t
    r = humidity
    return (-42.379 + 2.04901523 * t + 10.14333127 * r - 0.22475541 * t * r
            - 0.00683783 * t * t - 0.05481717 * r * r + 0.00122874 * t * t * r
            + 0.00085282 * t * r * r - 0.00000199 * t * t * r * r)


def _value(values: dict, metric: str) -> float | None:
    if metric in DERIVED:
        parts = [_value(values, m) for m in DERIVED[metric]]
        return None if None in parts else heat_index_f(*parts)
    entry = values.get(metric)
    if not entry or entry["status"] not in USABLE or entry["value"] is None:
        return None
    return float(entry["value"]) if math.isfinite(entry["value"]) else None


def evaluate(forecast: dict | None, rules: dict, now) -> dict:
    now = pd.Timestamp(now)
    names = list(rules["hazards"])
    if not forecast:
        return {"hazards": [], "gaps": names, "stale": True, "all_clear": False}
    stale = now - pd.Timestamp(forecast["issue_time"]) >= pd.Timedelta(
        hours=rules["stale_after_hours"])
    future = [r for r in forecast["forecasts"] if pd.Timestamp(r["target_time"]) > now]
    hazards, gaps = [], []
    for name, hazard in rules["hazards"].items():
        series = [(pd.Timestamp(r["target_time"]), _value(r["values"], hazard["metric"]))
                  for r in future]
        known = [(t, v) for t, v in series if v is not None]
        # Coverage is judged over the full 24 hours, so an old forecast is a gap.
        if len(known) < rules["min_coverage"] * 24:
            gaps.append(name)
        if stale:
            continue
        for audience in rules["audiences"]:
            reached = [b for b in hazard["bands"] if audience in b["severity"]]
            if not reached:
                continue
            hours = [(t, v) for t, v in known if v >= reached[0]["min"]]
            if not hours:
                continue
            peak_time, peak = max(hours, key=lambda pair: pair[1])
            band = [b for b in reached if peak >= b["min"]][-1]
            severity = band["severity"][audience]
            # The alert lasts for the whole episode; the text counts only the
            # hours that really reach the band it names.
            start, end = hours[0][0], hours[-1][0]
            at_band = sum(v >= band["min"] for _, v in hours)
            hazards.append({
                "key": f"{name}:{audience}", "hazard": name, "audience": audience,
                "severity": severity, "band": band["label"], "peak": round(peak, 1),
                "unit": hazard["unit"], "peak_time": peak_time.isoformat(),
                "start": start.isoformat(), "end": end.isoformat(), "hours": at_band,
                "expires_at": (end + HOUR).isoformat(), "advice": hazard["advice"][audience],
                "source": hazard["source"],
                "explanation": (
                    f"{band['label']}: forecast {name.replace('_', ' ')} reaches "
                    f"{round(peak, 1)} ({hazard['unit']}), at or above {band['min']} for "
                    f"{at_band} of the next {len(future)} hours."),
            })
    return {"hazards": hazards, "gaps": gaps, "stale": stale,
            "all_clear": not stale and not gaps and not hazards}


def delivery_id(hazard: dict, kind: str, previous: str) -> str:
    """The same for every repeat of one message, so a real notifier can refuse a
    second copy. Built on the message before it: a run repeated from the same
    stored state gives the same id, a later alert gives another."""
    day = pd.Timestamp(hazard["start"]).tz_convert(LOCAL).date().isoformat()
    text = "|".join((hazard["key"], kind, hazard["severity"], day, previous))
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def update(evaluation: dict, stored: dict[str, dict], rules: dict, now) -> tuple[dict, list[dict]]:
    """(records to save, changes to tell people about).

    `stored` is the whole alert state, so this gives the same answer after a
    restart, and running it twice on one evaluation changes nothing.
    """
    now = pd.Timestamp(now)
    rank = rules["severities"].index
    remind = pd.Timedelta(hours=rules["remind_after_hours"])
    records, changes = {}, []

    def tell(kind: str, record: dict) -> None:
        record["delivery_id"] = delivery_id(record, kind, record.get("delivery_id") or "")
        changes.append({"change": kind, **record})

    seen = set()
    for hazard in evaluation["hazards"]:
        key = hazard["key"]
        seen.add(key)
        old = stored.get(key)
        active = bool(old) and old["state"] == "active" and pd.Timestamp(old["expires_at"]) > now
        record = {**hazard, "state": "active", "updated_at": now.isoformat(),
                  "first_issued": old["first_issued"] if active else now.isoformat(),
                  "last_notified": old["last_notified"] if active else now.isoformat(),
                  "delivery_id": (old or {}).get("delivery_id", ""),
                  # What was last told to people: empty, or an LLM's wording.
                  "text": old.get("text", "") if active else ""}
        kind = None
        if not active:
            kind = "new"
        elif rank(hazard["severity"]) > rank(old["severity"]):
            kind = "escalated"
        elif now - pd.Timestamp(old["last_notified"]) >= remind:
            kind = "reminder"
        if kind:
            record["last_notified"] = now.isoformat()
            tell(kind, record)
        records[key] = record

    for key, old in stored.items():
        if key in seen or old["state"] != "active":
            continue
        if pd.Timestamp(old["expires_at"]) <= now:
            records[key] = {**old, "state": "expired", "updated_at": now.isoformat()}
        elif not evaluation["stale"] and old["hazard"] not in evaluation["gaps"]:
            records[key] = {**old, "state": "resolved", "updated_at": now.isoformat()}
            tell("resolved", records[key])
    return records, changes
