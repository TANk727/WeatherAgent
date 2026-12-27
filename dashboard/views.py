"""The four pages. Each names what is missing instead of hiding it."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from src.agents import scoring
from src.config import load_settings
from src.dashboard import data

AUDIENCES = {"general": "Everyone", "sensitive": "Sensitive groups", "outdoor": "Outdoor workers"}
BOXES = {"severe": (st.error, ":material/emergency_home:"),
         "warning": (st.warning, ":material/warning:"),
         "advisory": (st.info, ":material/info:")}
HEIGHT = 170


@st.cache_resource
def _kept() -> dict:
    return {}  # the last good read of each table


@st.cache_data(ttl=600, show_spinner="Reading the latest forecast from Hopsworks (about 20 s)")
def _load() -> dict:
    return data.load(load_settings())


def loaded() -> dict:
    """The tables; a table that cannot be read now is shown from the last good
    read of this server, with a note."""
    kept = _kept()
    try:
        found = _load()
    except Exception as exc:  # no connection at all
        found = {"tables": {}, "errors": {n: type(exc).__name__ for n in data.DAYS},
                 "read_at": pd.Timestamp.now(tz="UTC")}
    kept.update({n: (rows, found["read_at"]) for n, rows in found["tables"].items()})
    tables = dict(found["tables"])
    for name in found["errors"]:
        if name in kept:
            tables[name] = kept[name][0]
            st.warning(f"{_plain(name)} could not be read just now. Showing what was read at "
                       f"{data.clock(kept[name][1])}.")
        else:
            st.error(f"{_plain(name)} could not be read just now. Try again in a few minutes.")
    return {"tables": tables, "missing": {n for n in found["errors"] if n not in tables}}


def _plain(table: str) -> str:
    return {"forecast_ledger": "The forecast", "agent_state": "Alerts and the report",
            "agent_call_log": "The LLM call log", "drift_log": "The drift log",
            "forecast_scores": "Live scores"}[table]


def _blue() -> str:
    return "#338ced" if st.context.theme.type == "dark" else "#257de0"


def _escape(text: str) -> str:
    for mark in "\\`*_$[]#<>~:":
        text = text.replace(mark, "\\" + mark)
    return text


# -- forecast ----------------------------------------------------------------
def _line(frame: pd.DataFrame, column: str, domain: list, limit: tuple | None = None,
          arrows: bool = False):
    name, unit, digits = data.METRICS[column]
    table = pd.DataFrame({"time": [data.local(t) for t in frame.index],
                          "value": frame[column].to_numpy(),
                          "from": [data.compass(d) if pd.notna(d) else ""
                                   for d in frame["wind_direction_deg"]],
                          "turn": (frame["wind_direction_deg"].to_numpy() + 180) % 360,
                          "calm": frame["calm"].to_numpy()})
    x = alt.X("time:T", title=None, axis=alt.Axis(format="%H:%M", tickCount=5, grid=False))
    y = alt.Y("value:Q", title=None, scale=alt.Scale(domain=domain, nice=True),
              axis=alt.Axis(tickCount=4))
    tips = [alt.Tooltip("time:T", title="Time (PKT)", format="%a %H:%M"),
            alt.Tooltip("value:Q", title=f"{name} {unit}".strip(), format=f".{digits}f")]
    if arrows:
        tips.append(alt.Tooltip("from:N", title="From the"))
    near = alt.selection_point(nearest=True, on="pointerover", fields=["time"], empty=False)
    base = alt.Chart(table).encode(x=x)
    layers = [base.mark_line(strokeWidth=2, color=_blue()).encode(y=y),
              base.mark_point(size=70, filled=True, color=_blue()).encode(
                  y=y, tooltip=tips, opacity=alt.condition(near, alt.value(1), alt.value(0))
              ).add_params(near)]
    if limit:
        value, label = limit
        rule = alt.Chart(pd.DataFrame({"value": [value], "label": [label]})).encode(y="value:Q")
        layers += [rule.mark_rule(strokeDash=[4, 4], color="#888888"),
                   rule.mark_text(align="left", x=4, dy=-7, color="#888888", fontSize=11
                                  ).encode(text="label:N")]
    if arrows:
        layers.append(alt.Chart(table[(table.index % 3 == 1) & ~table["calm"]]).mark_point(
            shape="arrow", size=160, filled=True, color="#888888", y=12).encode(
                x=x, angle=alt.Angle("turn:Q", scale=alt.Scale(domain=[0, 360], range=[0, 360]))))
    st.altair_chart(alt.layer(*layers).properties(height=HEIGHT))


def _range(series: pd.Series, digits: int) -> str:
    low, high = f"{series.min():.{digits}f}", f"{series.max():.{digits}f}"
    return low if low == high else f"{low} to {high}"


def _card(frame: pd.DataFrame, column: str) -> None:
    name, unit, digits = data.METRICS[column]
    series = frame[column].dropna()
    with st.container(border=True):
        if series.empty:
            st.metric(name, "Not available")
            st.caption("The inputs for this forecast were missing, so none was made.")
            return
        peak = data.clock(series.idxmax())
        if column == "rain_probability":
            amount = frame["rainfall_mm"].sum(min_count=1)
            st.metric("Rain, experimental", f"up to {series.max():.0f}%",
                      help="The rain models failed or barely passed their quality check. "
                           "They never trigger an alert.")
            st.caption("Do not plan around this. Expected total: "
                       + ("not available" if pd.isna(amount) else f"{amount:.1f} mm"))
            _line(frame, column, [0, 100])
            return
        notes = {
            "temperature_c": f"Warmest around {peak}, coolest around "
                             f"{data.clock(series.idxmin())}",
            "relative_humidity_pct": f"Most humid around {peak}",
            "wind_speed_ms": f"Strongest around {peak}, from the "
                             f"{data.compass(frame['wind_direction_deg'][series.idxmax()])}"
            if pd.notna(frame["wind_direction_deg"][series.idxmax()]) else f"Strongest {peak}",
            "us_aqi": f"Highest around {peak}. Modelled, not measured",
            "uv_index": f"Highest around {peak}. Modelled, not measured",
        }
        st.metric(name, _range(series, digits) + (unit if unit == "%" else f" {unit}".rstrip()))
        st.caption(notes[column])
        top = series.max()
        if column == "us_aqi":
            _line(frame, column, [0, max(top, 120)], (101, "Alerts for sensitive groups from 101"))
        elif column == "uv_index":
            _line(frame, column, [0, max(top, 4)], (3, "Sun protection from 3"))
        elif column == "wind_speed_ms":
            _line(frame, column, [0, top * 1.35], arrows=True)
        elif column == "relative_humidity_pct":
            _line(frame, column, [0, 100])
        else:
            _line(frame, column, [series.min(), top])


def forecast() -> None:
    now = pd.Timestamp.now(tz="UTC")
    st.title("Karachi, the next 24 hours", anchor=False)
    found = loaded()
    tables, missing = found["tables"], found["missing"]
    frame = data.latest_forecast(tables.get("forecast_ledger"))
    state = next(iter(data.states(tables.get("agent_state"))), None)
    if frame.empty:
        if "forecast_ledger" not in missing:
            st.info("No forecast was saved in the last two days.")
    else:
        issued = pd.Timestamp(frame.attrs["issued"])
        age = now - issued
        st.caption(f"Issued {data.local(issued):%A %d %B, %H:%M} PKT by model version "
                   f"{frame.attrs['version']}. A forecast, not a measurement.")
        if age > data.STALE_AFTER:
            st.warning(f"This forecast is {age / pd.Timedelta(hours=1):.0f} hours old. "
                       "Newer hourly runs have not arrived.")

    if "agent_state" not in missing:
        active = data.active_alerts(state, now)
        for alert in active:
            box, icon = BOXES[alert["severity"]]
            box(f"**{AUDIENCES[alert['audience']]}: {data.hazard(alert['hazard'])} "
                f"{alert['severity']}**, "
                f"{data.clock(alert['start'])} to {data.clock(alert['expires_at'])}  \n"
                + _escape(data.alert_text(alert)), icon=icon)
        if not active and state:
            st.info("No alert is active. Alerts cover heat, wind, air quality and UV. "
                    "They do not cover rain.")
        elif not state:
            st.info("No alert check was saved in the last week.")

    if not frame.empty:
        order = ("temperature_c", "relative_humidity_pct", "wind_speed_ms", "us_aqi",
                 "uv_index", "rain_probability")
        for start in (0, 3):
            for place, column in zip(st.columns(3), order[start:start + 3]):
                with place:
                    _card(frame, column)
        with st.expander("Every hour as a table"):
            table = frame[list(data.METRICS)].copy()
            table.index = pd.Index([data.clock(t) for t in frame.index], name="Time (PKT)")
            st.dataframe(table, column_config={
                c: st.column_config.NumberColumn(f"{n} ({u})" if u else n, format=f"%.{d}f")
                for c, (n, u, d) in data.METRICS.items()})

    if state and state.get("report"):
        report = state["report"]
        st.header("Weather report", anchor=False)
        writer = ("Worded by an LLM and checked against the forecast."
                  if report["generator"] == "llm" else "Written by fixed rules, not an LLM.")
        st.caption(f"{data.local(report['created_at']):%A %d %B, %H:%M} PKT. {writer}")
        for line in filter(None, report["text"].split("\n")):
            st.markdown(("- " + _escape(line[2:])) if line.startswith("- ") else _escape(line),
                        width=760)


# -- agent activity ----------------------------------------------------------
def activity() -> None:
    st.title("Agent activity", anchor=False)
    st.caption("Four agents run after every hourly data update: forecast, alerts, report and "
               "drift monitoring.")
    found = loaded()
    tables, missing = found["tables"], found["missing"]
    states = data.states(tables.get("agent_state"))
    history = data.runs(tables.get("forecast_ledger"))
    calls = pd.DataFrame(tables.get("agent_call_log") or [])

    first, second, third = st.columns(3)
    first.metric("Last forecast saved", "None in 2 days" if history.empty
                 else data.clock(history["saved"].iloc[0]), border=True)
    failed = int((calls["status"] != "ok").sum()) if len(calls) else 0
    second.metric("LLM calls, last 8 days", len(calls), border=True)
    third.metric("Failed or rejected", failed, border=True)

    st.header("Alerts issued", anchor=False)
    changes = data.alert_changes(states)
    if len(changes):
        changes["audience"] = changes["audience"].map(AUDIENCES)
        st.dataframe(changes, hide_index=True, column_config={
            "time": st.column_config.DatetimeColumn("Time (PKT)", format="ddd D MMM, HH:mm"),
            "change": "Change", "alert": "Alert", "audience": "For", "severity": "Severity"})
        st.caption("Alerts are shown here only. Nothing is sent to anyone yet.")
    elif "agent_state" not in missing:
        st.info("No alert was issued in the last 8 days.")

    st.header("LLM calls", anchor=False)
    if calls.empty:
        if "agent_call_log" not in missing:
            st.info("No LLM call has been made. Alerts and reports use fixed text until the "
                    "LLM is switched on.")
    else:
        calls = calls.sort_values("event_time", ascending=False).reset_index(drop=True)
        if st.toggle("Only failed or rejected"):
            calls = calls[calls["status"] != "ok"].reset_index(drop=True)
        shown = calls.assign(time=[data.local(t) for t in calls["event_time"]])
        picked = st.dataframe(
            shown[["time", "agent", "model", "status", "latency_ms", "error_message"]],
            hide_index=True, on_select="rerun", selection_mode="single-row", column_config={
                "time": st.column_config.DatetimeColumn("Time (PKT)", format="ddd D MMM, HH:mm"),
                "agent": "Agent", "model": "Model", "status": "Status",
                "latency_ms": st.column_config.NumberColumn("Took (ms)"),
                "error_message": "Problem"})
        st.caption("Select a row to read its prompt and response.")
        for row in picked.selection.rows[:1]:
            left, right = st.columns(2)
            left.subheader("Prompt", anchor=False)
            left.code(calls.loc[row, "prompt"], language=None, wrap_lines=True)
            right.subheader("Response", anchor=False)
            right.code(calls.loc[row, "response"] or "(none)", language=None, wrap_lines=True)

    st.header("Forecast runs", anchor=False)
    if len(history):
        table = pd.DataFrame({"issued": [data.local(t) for t in history.index],
                              "saved": [data.local(t) for t in history["saved"]],
                              "values": history["values"].to_numpy()})
        st.dataframe(table, hide_index=True, column_config={
            "issued": st.column_config.DatetimeColumn("Forecast hour (PKT)",
                                                      format="ddd D MMM, HH:mm"),
            "saved": st.column_config.DatetimeColumn("Saved (PKT)", format="ddd D MMM, HH:mm"),
            "values": "Values saved"})
        st.caption("Last two days. A complete run saves 192 values: 8 outputs for 24 hours.")
    elif "forecast_ledger" not in missing:
        st.info("No forecast was saved in the last two days.")


# -- models and drift --------------------------------------------------------
def _live_scores(rows: list[dict] | None) -> None:
    board = [b for b in scoring.scoreboard(rows or []) if b["horizons"] == "1-24" and b["rows"]]
    if not board:
        st.info("No live scores yet. The official values arrive days later: from about "
                "29 December for air quality and UV, and 3 January for weather.")
        return
    table = [{"Forecast": data.METRICS[b["metric"]][0], "Model version": b["model_version"],
              "Measure": "Brier" if "brier" in b else "MAE",
              "Model": b.get("brier", b.get("mae")),
              "Value 24 h earlier": b.get("baseline_brier", b.get("baseline_mae")),
              "Hours compared": b["rows"]} for b in board]
    st.dataframe(table, hide_index=True)
    st.caption("Lower is better. Compared with ERA5 and CAMS values, not station measurements.")


def models() -> None:
    st.title("Models and drift", anchor=False)
    found = loaded()
    tables, missing = found["tables"], found["missing"]

    st.header("How accurate the live forecasts are", anchor=False)
    if "forecast_scores" not in missing:
        _live_scores(tables.get("forecast_scores"))

    st.header("How accurate the models were on 2026", anchor=False)
    st.dataframe([{"Forecast": m, "Model": f, "Measure": k, "Error": f"{s:#.3g}",
                   "Best simple method": b, "Its error": f"{e:#.3g}",
                   "Beat it": "Yes" if ok else "No"} for m, f, k, s, b, e, ok in data.PAST],
                 hide_index=True)
    st.caption("Lower is better. A check on past data that had already been looked at, not a "
               "test on unseen data. The rainfall amount model failed.")

    st.header("What each model relies on", anchor=False)
    shap = data.read_json("explanations.json")["models"]
    names = {"temperature_c": "Temperature", "relative_humidity_pct": "Humidity",
             "wind_speed_ms": "Wind speed", "us_aqi": "US AQI", "uv_index": "UV index",
             "rain_occurrence": "Rain probability (experimental)",
             "wind_u_ms": "East-west wind", "wind_v_ms": "North-south wind",
             "precipitation_mm": "Rainfall amount (failed its check)"}
    units = {"temperature_c": "°C", "relative_humidity_pct": "percentage points",
             "us_aqi": "AQI points", "uv_index": "UV index points",
             "rain_occurrence": "probability, 0 to 1", "precipitation_mm": "mm"}
    chosen = st.selectbox("Forecast", list(names), format_func=names.get)
    parts = pd.DataFrame(list(shap[chosen]["mean_abs"].items())[:8], columns=["input", "size"])
    bars = alt.Chart(parts).encode(
        y=alt.Y("input:N", sort=None, title=None, axis=alt.Axis(labelLimit=220, ticks=False)),
        x=alt.X("size:Q", title=None, axis=None),
        tooltip=[alt.Tooltip("input:N", title="Input"),
                 alt.Tooltip("size:Q", title="Average effect", format=".2g")])
    st.altair_chart(
        bars.mark_bar(size=16, color=_blue(), cornerRadiusEnd=4)
        + bars.mark_text(align="left", dx=6, color="#888888").encode(
            text=alt.Text("size:Q", format=".2g")), height=34 * len(parts) + 10)
    st.caption(f"Average size of each input's effect on the forecast (mean absolute SHAP "
               f"value), in {units.get(chosen, 'm/s')}. This shows what the model uses, not "
               "what causes the weather.")

    st.header("Drift", anchor=False)
    latest = data.latest_drift(tables.get("drift_log"))
    if latest.empty:
        if "drift_log" not in missing:
            st.info("No drift check was saved in the last three weeks.")
        return
    breaches = latest[~latest["status"].isin(["ok", "insufficient_evidence"])]
    waiting = int((latest["status"] == "insufficient_evidence").sum())
    passed = int((latest["status"] == "ok").sum())
    text = (f"{len(breaches)} of {len(latest)} checks need attention, {passed} are within limits "
            f"and {waiting} do not have enough data yet.")
    (st.warning if len(breaches) else st.info)(text)
    labels = {"ok": "Within limits", "insufficient_evidence": "Not enough data yet"}
    latest = latest.sort_values(["drift_type", "metric"])
    st.dataframe(pd.DataFrame({
        "Check": latest["drift_type"].str.capitalize(), "Data": latest["metric"],
        "Result": [labels.get(s, s.replace("_", " ").capitalize()) for s in latest["status"]],
        "Score": latest["score"], "Limit": latest["threshold"], "Samples": latest["samples"],
        "Action": latest["action"].str.capitalize(),
        "Checked (PKT)": [data.local(t) for t in latest["event_time"]]}),
        hide_index=True, column_config={
            "Checked (PKT)": st.column_config.DatetimeColumn(format="ddd D MMM, HH:mm")})


# -- climate -----------------------------------------------------------------
FIGURES = (
    ("diurnal_cycle", "A typical day", "Temperature and UV peak around midday, and humidity "
                                       "before dawn."),
    ("monthly_climatology", "The seasons", "Average values for each month."),
    ("rain_monthly_totals", "Rain by month", "Most hours are dry, which is why rain is so "
                                             "hard to forecast here."),
    ("wind_rose", "Where the wind comes from", ""),
    ("distributions", "How often each value occurs", ""),
    ("correlation", "What moves together", "Moving together does not mean one causes the other."),
    ("autocorrelation", "How long conditions last", ""),
    ("aqi_vs_pm25", "Air quality and fine particles", ""),
)


def climate() -> None:
    st.title("Karachi's climate", anchor=False)
    st.caption("The two years studied before the models were built, January 2024 to December 2025. "
               "Weather is ERA5 reanalysis and air quality is CAMS model output. Neither is a "
               "station measurement.")
    for name, title, note in FIGURES:
        st.subheader(title, anchor=False)
        if note:
            st.write(note)
        st.image(str(data.ROOT / "docs" / "figures" / f"{name}.svg"), width="stretch")
