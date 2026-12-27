"""Alert rules and lifecycle."""

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.agents import alerts, notify
from tests.test_agents_forecast import NOW, FakeBundle

RULES = alerts.load_rules()
CALM = {"temperature_c": 20.0, "relative_humidity_pct": 40.0, "us_aqi": 60.0,
        "uv_index": 2.0, "wind_speed_ms": 3.0}


def forecast(now=NOW, missing=(), **values):
    return FakeBundle({**CALM, **values}, missing).forecast(None, None, now.floor("h"), now)


def run(result, stored=None, now=NOW):
    evaluation = alerts.evaluate(result, RULES, now)
    records, changes = alerts.update(evaluation, stored or {}, RULES, now)
    return evaluation, {**(stored or {}), **records}, changes


class RuleTests(unittest.TestCase):
    def test_calm_complete_forecast_is_all_clear(self):
        evaluation = alerts.evaluate(forecast(), RULES, NOW)
        self.assertTrue(evaluation["all_clear"])

    def test_air_quality_bands_differ_by_audience(self):
        found = {h["audience"]: h["severity"]
                 for h in alerts.evaluate(forecast(us_aqi=120.0), RULES, NOW)["hazards"]}
        self.assertEqual(found, {"sensitive": "advisory", "outdoor": "advisory"})
        found = {h["audience"]: h["severity"]
                 for h in alerts.evaluate(forecast(us_aqi=210.0), RULES, NOW)["hazards"]}
        self.assertEqual(found, {"general": "warning", "sensitive": "severe",
                                 "outdoor": "severe"})

    def test_duration_counts_only_hours_in_the_named_band(self):
        aqi = lambda h: 160.0 if h == 5 else 120.0 if h <= 10 else 60.0
        found = {h["audience"]: h
                 for h in alerts.evaluate(forecast(us_aqi=aqi), RULES, NOW)["hazards"]}
        self.assertEqual(found["sensitive"]["band"], "Unhealthy")
        self.assertIn("at or above 151 for 1 of the next 24 hours",
                      found["sensitive"]["explanation"])
        # The alert itself still covers the milder hours around the peak.
        self.assertEqual(found["sensitive"]["end"], "2027-01-10T13:00:00+00:00")

    def test_heat_uses_temperature_and_humidity(self):
        # 32 C at 70% is about 105 F: the NWS "Danger" band.
        self.assertAlmostEqual(alerts.heat_index_f(32, 70), 105.0, delta=1.5)
        hazards = alerts.evaluate(
            forecast(temperature_c=32.0, relative_humidity_pct=70.0), RULES, NOW)["hazards"]
        self.assertEqual({h["band"] for h in hazards}, {"Danger"})
        self.assertLess(alerts.heat_index_f(20, 95), 80)

    def test_rainfall_can_never_raise_an_alert(self):
        evaluation = alerts.evaluate(forecast(rainfall_mm=150.0, rain_probability=1.0),
                                     RULES, NOW)
        self.assertEqual(evaluation["hazards"], [])
        bad = json.loads(alerts.RULES.read_text(encoding="utf-8"))
        bad["hazards"]["wind"]["metric"] = "rainfall_mm"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                alerts.load_rules(path)

    def test_missing_or_stale_data_is_never_all_clear(self):
        evaluation = alerts.evaluate(forecast(missing=["us_aqi"]), RULES, NOW)
        self.assertEqual((evaluation["gaps"], evaluation["all_clear"]), (["air_quality"], False))
        old = alerts.evaluate(forecast(), RULES, NOW + pd.Timedelta(hours=5))
        self.assertTrue(old["stale"])
        self.assertFalse(old["all_clear"])
        self.assertFalse(alerts.evaluate(None, RULES, NOW)["all_clear"])


class LifecycleTests(unittest.TestCase):
    def test_new_then_duplicate_then_reminder(self):
        result = forecast(wind_speed_ms=12.0)
        _, stored, changes = run(result)
        self.assertEqual({c["change"] for c in changes}, {"new"})
        _, stored, changes = run(result, stored)
        self.assertEqual(changes, [])
        half = NOW + pd.Timedelta(hours=13)  # renews the alert, too soon to repeat it
        _, stored, changes = run(forecast(half, wind_speed_ms=12.0), stored, half)
        self.assertEqual(changes, [])
        later = NOW + pd.Timedelta(hours=25)
        _, _, changes = run(forecast(later, wind_speed_ms=12.0), stored, later)
        self.assertEqual({c["change"] for c in changes}, {"reminder"})

    def test_escalation_notifies_and_downgrade_does_not(self):
        _, stored, _ = run(forecast(wind_speed_ms=12.0))
        _, stored, changes = run(forecast(wind_speed_ms=18.0), stored)
        self.assertEqual({c["change"] for c in changes}, {"escalated"})
        _, _, changes = run(forecast(wind_speed_ms=12.0), stored)
        self.assertEqual(changes, [])

    def test_resolved_only_on_good_data(self):
        _, stored, _ = run(forecast(wind_speed_ms=12.0))
        _, kept, changes = run(forecast(missing=["wind_speed_ms"]), stored)
        self.assertEqual(changes, [])
        self.assertEqual(kept["wind:general"]["state"], "active")
        _, done, changes = run(forecast(), kept)
        self.assertEqual({c["change"] for c in changes}, {"resolved"})
        self.assertEqual(done["wind:general"]["state"], "resolved")

    def test_expiry_is_silent_and_a_later_event_is_new(self):
        _, stored, _ = run(forecast(wind_speed_ms=12.0))
        later = NOW + pd.Timedelta(days=3)
        _, expired, changes = run(None, stored, later)
        self.assertEqual((changes, expired["wind:general"]["state"]), ([], "expired"))
        _, _, changes = run(forecast(later, wind_speed_ms=12.0), expired, later)
        self.assertEqual({c["change"] for c in changes}, {"new"})

    def test_notifications_are_never_sent(self):
        _, _, changes = run(forecast(us_aqi=160.0))
        outbox = notify.DryRun()
        for change in changes:
            outbox.send(*notify.message(change), "id-1")
        self.assertTrue(outbox.messages)
        self.assertFalse(any(m["sent"] for m in outbox.messages))


if __name__ == "__main__":
    unittest.main()
