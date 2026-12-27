"""Dashboard data and pages on synthetic rows. No network."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "streamlit", "altair"))
if HAS:
    import pandas as pd
    from streamlit.testing.v1 import AppTest

    from src.config import Settings
    from src.dashboard import data, snapshot

HOUR = pd.Timedelta(hours=1) if HAS else None
VALUES = {"temperature_c": 20.0, "relative_humidity_pct": 50.0, "wind_speed_ms": 4.0,
          "wind_direction_deg": 45.0, "us_aqi": 90.0, "uv_index": 2.0,
          "rain_probability": 0.02, "rainfall_mm": 0.0}


def ledger(issued, skip=()):
    return [{"event_time": issued, "target_time": issued + HOUR * h, "metric": m,
             "predicted": v + (h / 100 if m == "temperature_c" else 0), "status": "ok",
             "model_version": 1, "available_at": issued + HOUR / 4}
            for h in range(1, 25) for m, v in VALUES.items() if m not in skip]


def state(now, **alert):
    alerts = {"uv:outdoor": {
        "key": "uv:outdoor", "hazard": "uv", "audience": "outdoor", "severity": "advisory",
        "state": "active", "start": now.isoformat(), "expires_at": (now + HOUR * 5).isoformat(),
        "explanation": "protection needed: forecast uv reaches 4.9.", "advice": "Use shade.",
        **alert}}
    body = {"alerts": alerts, "drift": [], "report": {
        "generator": "deterministic", "created_at": now.isoformat(),
        "text": "Report line $1 *x*.\n- an alert"},
        "run": {"changes": [{"key": "uv:outdoor", "change": "new", "severity": "advisory"}]}}
    return {"event_time": now, "state_json": json.dumps(body)}


def drift_row(now, status="ok", metric="uv_index"):
    return {"event_time": now, "drift_type": "data drift", "metric": metric, "status": status,
            "score": 0.1, "threshold": 1.0, "samples": 300, "action": "none"}


def call(now, status="ok"):
    return {"event_time": now, "agent": "alert", "model": "m", "status": status, "prompt": "P",
            "response": "R", "latency_ms": 9, "error_message": "account 42",
            "error_type": "" if status == "ok" else "RateLimit"}


def build(tables, now, previous=None, down=()):
    """A snapshot from these rows, through JSON as the public file is."""
    def read(name, since):
        if name in down:
            raise OSError("key=abc123")
        return tables[name]

    with mock.patch.object(snapshot.engineered, "existing",
                           side_effect=lambda store, spec: None
                           if tables.get(spec.name) is None and spec.name not in down
                           else spec.name), \
            mock.patch.object(snapshot.remote, "read", side_effect=read), \
            contextlib.redirect_stdout(io.StringIO()):
        made = snapshot.build(object(), previous, now)
    return json.loads(snapshot.dump(made, Settings(groq_api_key="abc123")))


@unittest.skipUnless(HAS, "dashboard/requirements.txt not installed")
class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.now = pd.Timestamp.now(tz="UTC").floor("h")
        self.tables = {"forecast_ledger": ledger(self.now), "agent_state": [state(self.now)],
                       "agent_call_log": None, "drift_log": [drift_row(self.now)],
                       "forecast_scores": None}

    def show(self, page, fail=None, **options):
        import streamlit as st

        st.cache_data.clear()
        found = build(self.tables, self.now, **options)
        with mock.patch.object(data, "load", side_effect=fail, return_value=found):
            app = AppTest.from_string(f"from dashboard import views\nviews.{page}()",
                                      default_timeout=30).run()
        self.assertEqual([e.value for e in app.exception], [])
        return app, " ".join(str(e.value) for kind in (
            "title", "markdown", "caption", "info", "warning", "error", "metric")
            for e in app.get(kind))

    def tearDown(self):
        import streamlit as st

        st.cache_data.clear()
        st.cache_resource.clear()

    def test_forecast_page(self):
        app, text = self.show("forecast")
        self.assertEqual(len(app.metric), 6)
        self.assertIn("20.0 to 20.2 °C", text)
        self.assertIn("up to 2%", text)
        self.assertIn("Outdoor workers: UV advisory", text)
        self.assertIn(r"line \$1 \*x\*", text)
        self.assertNotIn("hours old", text)

    def test_old_forecast_and_expired_alert(self):
        self.tables["forecast_ledger"] = ledger(self.now - 7 * HOUR)
        self.tables["agent_state"] = [state(self.now, expires_at=self.now.isoformat())]
        _, text = self.show("forecast")
        self.assertIn("hours old", text)
        self.assertNotIn("No alert is active", text)  # nobody has checked since
        self.assertIn("Alerts have not been checked recently", text)
        self.assertNotRegex(text.lower(), r"\bsafe\b")

    def test_no_active_alert(self):
        self.tables["agent_state"] = [state(self.now, expires_at=self.now.isoformat())]
        _, text = self.show("forecast")
        self.assertIn("No alert is active", text)

    def test_missing_metric_is_named(self):
        self.tables["forecast_ledger"] = ledger(self.now, skip=("us_aqi",))
        app, _ = self.show("forecast")
        self.assertEqual({m.label: m.value for m in app.metric}["US AQI"], "Not available")

    def test_unreadable_tables(self):
        for page in ("forecast", "activity", "models"):
            app, text = self.show(page, fail=ConnectionError("key=secret"))
            self.assertEqual(len(app.error), 1)
            self.assertNotIn("secret", text)
            # A failed read must not look like "nothing happened".
            self.assertNotIn("No alert", text)
            self.assertNotIn("No LLM call", text)

    def test_unreadable_table_is_named_or_kept(self):
        down = tuple(snapshot.DAYS)[:1]
        app, text = self.show("forecast", down=down)
        self.assertIn("The forecast could not be read just now", text)
        self.assertIn("UV advisory", text)
        before = build(self.tables, self.now - HOUR)
        app, text = self.show("forecast", down=down, previous=before)
        self.assertIn("Showing what was read at", text)
        self.assertEqual(len(app.metric), 6)

    def test_last_good_snapshot_is_kept(self):
        self.show("forecast")
        app, text = self.show("forecast", fail=ConnectionError("down"))
        self.assertIn("Showing what was read at", text)
        self.assertEqual(len(app.metric), 6)

    def test_activity_page(self):
        _, text = self.show("activity")
        self.assertIn("No LLM call in the last 8 days", text)
        self.tables["agent_call_log"] = [call(self.now), call(self.now, "failed")]
        app, _ = self.show("activity")
        self.assertEqual([m.value for m in app.metric][1:], ["2", "1"])

    def test_models_page(self):
        app, text = self.show("models")
        self.assertIn("No live scores yet", text)
        self.assertIn("0 of 1 checks need attention", text)
        self.tables["drift_log"].append(drift_row(self.now, "breach", "us_aqi"))
        _, text = self.show("models")
        self.assertIn("1 of 2 checks need attention", text)

    def test_climate_page_and_empty_tables(self):
        self.show("climate")
        self.tables = dict.fromkeys(self.tables, [])
        for page in ("forecast", "activity", "models"):
            self.show(page)

    def test_past_scores_match_the_report(self):
        report = (data.ROOT / "docs" / "RETROSPECTIVE_EVALUATION.md").read_text(encoding="utf-8")
        for _, _, measure, score, simple, other, _ in data.PAST:
            self.assertRegex(report, rf"\| {measure} \| {score:g}0? \| {other:g}0? \({simple}\)")

    def test_snapshot_holds_only_public_fields_and_no_secret(self):
        self.tables["agent_call_log"] = [{**call(self.now, "failed"), "response": "abc123"}]
        found = build(self.tables, self.now)
        self.assertNotIn("abc123", str(found))
        self.assertNotIn("account 42", str(found))  # provider messages stay private
        self.assertEqual(set(found["parts"]["calls"]["value"][0]), set(snapshot.CALL_FIELDS))
        self.assertEqual(found["failed"], [])
        self.assertEqual(len(found["parts"]["forecast"]["value"]["rows"]), 192)

    def test_nothing_is_published_when_nothing_can_be_read(self):
        with self.assertRaises(RuntimeError):
            build(self.tables, self.now, down=tuple(snapshot.DAYS))
        with mock.patch.object(snapshot, "MAX_BYTES", 10), self.assertRaises(ValueError):
            build(self.tables, self.now)

    def test_sources(self):
        found = build(self.tables, self.now)
        text = json.dumps(found).encode()
        asked = []

        def opener(url, timeout):
            asked.append(url)
            return io.BytesIO(text)

        with mock.patch.dict("os.environ", {"DASHBOARD_SOURCE": ""}):
            self.assertEqual(data.load(opener=opener), found)
        self.assertEqual(asked, [data.PUBLIC])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.json"
            path.write_bytes(text)
            self.assertEqual(data.load(str(path)), found)
            path.write_text('{"format": 9}')
            with self.assertRaises(ValueError):
                data.load(str(path))


if __name__ == "__main__":
    unittest.main()
