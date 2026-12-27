"""Weather Report Agent."""

import io
import json
import unittest

import pandas as pd

from src.agents import alerts, report
from src.config import Settings
from tests.test_agents_alerts import RULES, forecast
from tests.test_agents_forecast import NOW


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
        for bad in ("It will be 45 C.", "It is definitely safe outside."):
            made = build(forecast(), client=lambda body, bad=bad: bad)
            self.assertTrue(made["generator"].startswith("deterministic (LLM rejected"))
            self.assertIn("Temperature:", made["text"])

        def down(body):
            raise TimeoutError

        self.assertIn("LLM failed", build(forecast(), client=down)["generator"])
        good = build(forecast(), client=lambda body: "A mild, quiet day in Karachi.")
        self.assertEqual(good["generator"], "llm")
        self.assertIn("must not be used for decisions", good["text"])

    def test_groq_client_needs_configuration(self):
        with self.assertRaises(ValueError):
            report.groq_client(Settings(), "m")

        def opener(request, timeout):
            self.assertEqual(request.full_url.split("/")[2], "api.groq.com")
            return io.BytesIO(json.dumps(
                {"choices": [{"message": {"content": "ok"}}]}).encode())

        client = report.groq_client(Settings(groq_api_key="k"), "m", opener)
        self.assertEqual(client("body"), "ok")


if __name__ == "__main__":
    unittest.main()
