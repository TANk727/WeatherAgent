"""Weather Report Agent."""

import unittest

import pandas as pd

from src.agents import alerts, report
from src.agents.llm import Recorder
from tests.test_agents_alerts import RULES, forecast
from tests.test_agents_forecast import NOW


def writer(text):
    return Recorder(lambda model, system, body, as_json: text, ["m"])


def build(result, previous=(), changes=(), now=NOW, client=None):
    evaluation = alerts.evaluate(result, RULES, now)
    return report.build(result, evaluation, list(changes), list(previous), now, client)


class ReportTests(unittest.TestCase):
    def test_every_number_comes_from_the_forecast_and_times_are_local(self):
        made = build(forecast(temperature_c=lambda h: 20.0 + h / 4))
        self.assertIn("20.2 C to 26.0 C", made["text"].replace("20.25", "20.2"))
        self.assertIn("issued Sun 08:00 PKT", made["text"])  # 03:00 UTC
        self.assertIn("experimental", made["text"])
        self.assertIn("not measurements", made["text"])

    def test_missing_data_is_said_and_never_cleared(self):
        made = build(forecast(missing=["us_aqi"]))
        self.assertIn("US AQI (modelled): not available", made["text"])
        self.assertIn("not an all-clear", made["text"])
        self.assertNotIn("No alert threshold", made["text"])
        nothing = build(None)
        self.assertIn("Conditions are unknown", nothing["text"])

    def test_one_daily_report_then_only_for_changes(self):
        first = build(forecast())
        self.assertEqual(first["trigger"], "daily")
        self.assertIsNone(build(forecast(), [first]))
        hot = build(forecast(temperature_c=26.0), [first])
        self.assertEqual(hot["trigger"], "significant_change")
        dirty = build(forecast(us_aqi=160.0), [first], [{"change": "new"}])
        self.assertEqual(dirty["trigger"], "new_alert")
        tomorrow = NOW + pd.Timedelta(days=1)
        self.assertEqual(build(forecast(tomorrow), [first], now=tomorrow)["trigger"], "daily")

    def test_ungrounded_rewording_is_rejected(self):
        dirty = forecast(us_aqi=160.0)
        good = "Air quality alert: a warning for sensitive groups as it peaks at 160."
        for result, text, reason in (
                (forecast(), "It will be 45 C.", "new numbers"),
                (forecast(), "It is definitely fine outside.", "certainty"),
                (forecast(), "Mild. Rain is unlikely.", "experimental"),
                (forecast(missing=["us_aqi"]), "A mild day.", "available"),
                (dirty, "A hazy day in Karachi.", "alert")):
            with self.subTest(text):
                recorder = writer(text)
                made = build(result, client=recorder)
                self.assertTrue(made["generator"].startswith("deterministic (LLM rejected"))
                self.assertIn(reason, made["generator"])
                self.assertEqual(recorder.calls[-1]["status"], "rejected")
                self.assertEqual(made["text"], made["plain_text"])
        made = build(dirty, client=writer(good + " An advisory covers everyone else."))
        self.assertEqual(made["generator"], "llm", made["generator"])
        self.assertIn("must not be used for decisions", made["text"])
        self.assertIn("Temperature:", made["plain_text"])


if __name__ == "__main__":
    unittest.main()
