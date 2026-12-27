"""LLM client, fallback order and checks on alert wording. No network."""

import io
import json
import unittest

from src.agents import alerts, llm
from src.config import Settings
from tests.test_agents_alerts import RULES, forecast
from tests.test_agents_forecast import NOW

CONFIG = llm.load_config()


def changes(**values):
    evaluation = alerts.evaluate(forecast(**values), RULES, NOW)
    return alerts.update(evaluation, {}, RULES, NOW)[1]


def recorder(answer):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return llm.Recorder(lambda *args: text, ["m"])


class AlertWordingTests(unittest.TestCase):
    def test_each_alert_is_checked_on_its_own(self):
        found = changes(wind_speed_ms=12.0)
        self.assertEqual(len(found), 3)
        severity = {c["audience"]: c["severity"] for c in found}
        good = f"Wind {severity['general']}: up to 12 m/s. Take care."
        asked = recorder({"wind:general": good,
                          "wind:sensitive": f"Wind {severity['sensitive']}: up to 40 m/s."})
        self.assertEqual(llm.write_alerts(found, asked), {"wind:general": good})
        (call,) = asked.calls
        self.assertEqual(call["status"], "rejected")
        self.assertIn("wind:sensitive: new numbers", call["error_message"])
        self.assertIn("wind:outdoor: length", call["error_message"])
        self.assertIn("outdoor workers", call["prompt"])

    def test_unusable_wording(self):
        found = [c for c in changes(wind_speed_ms=12.0) if c["audience"] == "general"]
        level = found[0]["severity"]
        for text in (f"Wind {level}: strong.",  # no peak
                     "Wind up to 12 m/s.",  # no severity
                     f"Weather {level}: 12 m/s.",  # no hazard
                     f"Wind {level}: 12 m/s, but it is safe to go out.",
                     f"Wind {level}: 12 m/s, no danger.", "", None, 5, ["x"], "wind " * 200):
            with self.subTest(text=str(text)[:40]):
                asked = recorder({"wind:general": text})
                self.assertEqual(llm.write_alerts(found, asked), {})
                self.assertEqual(asked.calls[0]["status"], "rejected")
        for answer in ("not json", "[1]"):
            asked = recorder(answer)
            self.assertEqual(llm.write_alerts(found, asked), {})
            self.assertEqual(asked.calls[0]["error_message"], "not a JSON object")

    def test_resolved_alerts_and_no_changes_ask_nothing(self):
        found = [{**c, "change": "resolved"} for c in changes(wind_speed_ms=12.0)]
        for given in (found, []):
            asked = recorder({})
            self.assertEqual(llm.write_alerts(given, asked), {})
            self.assertEqual(asked.calls, [])
        self.assertEqual(llm.write_alerts(changes(wind_speed_ms=12.0), None), {})


class ClientTests(unittest.TestCase):
    def client(self, choice, seen=None):
        def opener(request, timeout):
            if seen is not None:
                seen.append((request.full_url, json.loads(request.data), timeout))
            return io.BytesIO(json.dumps({"choices": [choice]}).encode())

        return llm.groq_client(Settings(groq_api_key="k"), CONFIG, opener)

    def test_request_and_answer(self):
        seen = []
        client = self.client({"message": {"content": " ok "}, "finish_reason": "stop"}, seen)
        self.assertEqual(client("m", "system", "body", True), "ok")
        url, sent, _ = seen[0]
        self.assertEqual(url.split("/")[2], "api.groq.com")
        self.assertEqual((sent["model"], sent["response_format"]), ("m", {"type": "json_object"}))
        self.assertNotIn("k", sent)

    def test_empty_or_cut_answers_are_failures(self):
        for choice in ({"message": {"content": "half"}, "finish_reason": "length"},
                       {"message": {"content": None}, "finish_reason": "stop"}):
            asked = llm.Recorder(self.client(choice), ["a", "b"])
            with self.assertRaises(llm.Unavailable):
                asked.ask("alert", "s", "b")
            self.assertEqual([c["status"] for c in asked.calls], ["failed", "failed"])

    def test_missing_key_is_reported(self):
        with self.assertRaisesRegex(llm.Unavailable, "GROQ_API_KEY"):
            llm.groq_client(Settings(), CONFIG)


if __name__ == "__main__":
    unittest.main()
