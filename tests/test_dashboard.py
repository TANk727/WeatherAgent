"""Dashboard data and pages on synthetic rows. No network."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "streamlit"))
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

    def show(self, fail=None, **options):
        """Run the app and return what it handed to the component."""
        import streamlit as st

        st.cache_data.clear()
        found = build(self.tables, self.now, **options)
        with mock.patch.object(data, "load", side_effect=fail, return_value=found):
            app = AppTest.from_file(str(data.ROOT / "dashboard" / "app.py"),
                                    default_timeout=30).run()
        self.assertEqual([e.value for e in app.exception], [])
        (component,) = app.get("bidi_component")
        return json.loads(component.proto.json)["payload"]

    def tearDown(self):
        import streamlit as st

        st.cache_data.clear()
        st.cache_resource.clear()

    def test_forecast(self):
        out = self.show()
        series = out["forecast"]["series"]
        self.assertEqual(len(series), 8)
        temps = series["temp"]["text"]
        self.assertEqual((min(temps), max(temps)), ("20.0", "20.2"))
        self.assertEqual(max(series["rain"]["text"]), "2")
        self.assertEqual(out["alerts"]["items"][0]["title"], "Outdoor workers: UV advisory")
        # Report text is shown as written, never read as markdown or markup.
        self.assertEqual(out["report"]["lines"][0]["text"], "Report line $1 *x*.")
        self.assertFalse(out["forecast"]["stale"])

    def test_old_forecast_and_expired_alert(self):
        self.tables["forecast_ledger"] = ledger(self.now - 7 * HOUR)
        self.tables["agent_state"] = [state(self.now, expires_at=self.now.isoformat())]
        out = self.show()
        self.assertTrue(out["forecast"]["stale"])
        self.assertEqual(out["alerts"]["items"], [])
        self.assertFalse(out["alerts"]["checked"])  # nobody has checked since
        self.assertNotRegex(json.dumps(out).lower(), r"\bsafe\b")

    def test_no_active_alert(self):
        self.tables["agent_state"] = [state(self.now, expires_at=self.now.isoformat())]
        alerts = self.show()["alerts"]
        self.assertEqual((alerts["items"], alerts["checked"]), ([], True))

    def test_missing_metric_is_named(self):
        self.tables["forecast_ledger"] = ledger(self.now, skip=("us_aqi",))
        out = self.show()
        self.assertEqual(out["forecast"]["series"]["aqi"]["text"], [None] * 24)
        self.assertEqual(out["agents"][0]["summary"], "Some inputs missing")

    def test_unreadable_tables(self):
        out = self.show(fail=ConnectionError("key=secret"))
        self.assertEqual([n["level"] for n in out["notices"]], ["error"])
        self.assertNotIn("secret", json.dumps(out))
        # A failed read must not look like "nothing happened".
        self.assertFalse(out["alerts"]["known"])
        self.assertIsNone(out["calls"])
        self.assertIsNone(out["changes"])

    def test_unreadable_table_is_named_or_kept(self):
        down = tuple(snapshot.DAYS)[:1]
        out = self.show(down=down)
        self.assertIn("The forecast could not be read just now.",
                      [n["text"] for n in out["notices"]])
        self.assertEqual(len(out["alerts"]["items"]), 1)
        before = build(self.tables, self.now - HOUR)
        out = self.show(down=down, previous=before)
        self.assertIn("Showing what was read at", out["notices"][0]["text"])
        self.assertEqual(len(out["forecast"]["hours"]), 24)

    def test_last_good_snapshot_is_kept(self):
        self.show()
        out = self.show(fail=ConnectionError("down"))
        self.assertIn("Showing what was read at", out["notices"][0]["text"])
        self.assertEqual(len(out["forecast"]["hours"]), 24)

    def test_llm_calls(self):
        self.assertEqual(self.show()["calls"], [])
        self.tables["agent_call_log"] = [call(self.now), call(self.now, "failed")]
        calls = self.show()["calls"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(c["status"] != "ok" for c in calls), 1)

    def test_models(self):
        out = self.show()
        self.assertEqual(out["scores"]["rows"], [])
        self.assertEqual((out["drift"]["breach"], len(out["drift"]["rows"])), (0, 1))
        self.assertTrue(out["shap"])
        self.tables["drift_log"].append(drift_row(self.now, "breach", "us_aqi"))
        drift = self.show()["drift"]
        self.assertEqual((drift["breach"], len(drift["rows"])), (1, 2))

    def test_climate_and_empty_tables(self):
        self.assertIsNotNone(self.show()["climate"])
        self.tables = dict.fromkeys(self.tables, [])
        out = self.show()
        self.assertIsNone(out["forecast"])
        self.assertEqual(out["runs"], [])

    # -- regressions from the design audit -----------------------------------
    def test_direct_links_to_every_page(self):
        """"/forecast" once showed "Page not found": a default page's url_path
        is not an address."""
        import streamlit as st

        with mock.patch.object(st, "navigation") as navigation, \
                mock.patch.object(st, "set_page_config"):
            AppTest.from_file(str(data.ROOT / "dashboard" / "app.py"),
                              default_timeout=30).run()
        pages = navigation.call_args.args[0]
        routed = {p.url_path for p in pages if not p._default}
        self.assertLessEqual({"forecast", "activity", "models", "climate", "agents"}, routed)

    def test_values_are_never_cut_off_with_an_ellipsis(self):
        """At tablet width the temperature range once showed as "11.6 to 23.…"."""
        css = (data.ROOT / "dashboard" / "ui" / "web" / "style.css").read_text(encoding="utf-8")
        self.assertNotIn("text-overflow", css)

    def test_2026_is_never_called_held_out_or_unseen_on_screen(self):
        shown = [*(data.ROOT / "dashboard").rglob("*.js"), *(data.ROOT / "dashboard").rglob("*.py"),
                 *(data.ROOT / "docs" / "figures").glob("*.svg"),
                 data.ROOT / "scripts" / "run_eda.py"]
        for path in shown:
            self.assertNotRegex(path.read_text(encoding="utf-8").lower(),
                                r"held[- ]?out|unseen", path.name)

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
