"""The data the dashboard component receives. Synthetic rows, no network."""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

HAS = all(importlib.util.find_spec(m) for m in ("pandas", "streamlit"))
if HAS:
    import pandas as pd

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from dashboard.ui import payload
    from src.dashboard import data, snapshot
    from tests.test_dashboard import VALUES, build, call, drift_row, ledger, state

NOW = "2026-12-28T06:30:00+00:00"  # Monday 11:30 in Karachi


@unittest.skipUnless(HAS, "dashboard/requirements.txt not installed")
class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.now = pd.Timestamp(NOW)
        hour = self.now.floor("h")
        self.tables = {"forecast_ledger": ledger(hour), "agent_state": [state(hour)],
                       "agent_call_log": None, "drift_log": [drift_row(hour)],
                       "forecast_scores": None}

    def made(self, now=None, load_failed=False, **options):
        found = build(self.tables, self.now, **options)
        out = payload.build(found, now or self.now, load_failed=load_failed)
        json.dumps(out, allow_nan=False)  # must cross to the browser as JSON
        return out

    def test_forecast_in_karachi_time_with_units(self):
        forecast = self.made()["forecast"]
        self.assertEqual(forecast["issued"], "Monday 28 December, 11:00")
        self.assertEqual(len(forecast["hours"]), 24)
        self.assertEqual(forecast["hours"][0], {"time": "Mon 12:00", "hour": 12})
        temp = forecast["series"]["temp"]
        self.assertEqual((temp["values"][0], temp["text"][0]), (20.01, "20.0"))
        self.assertEqual(forecast["series"]["rain"]["values"][0], 2.0)  # percent
        self.assertEqual(forecast["series"]["dir"]["from"][0], "north-east")
        self.assertFalse(forecast["stale"])

    def test_missing_metric_is_empty_not_zero(self):
        self.tables["forecast_ledger"] = ledger(self.now.floor("h"), skip=("us_aqi",))
        aqi = self.made()["forecast"]["series"]["aqi"]
        self.assertEqual(aqi["values"], [None] * 24)
        self.assertEqual(aqi["band"], [None] * 24)

    def test_stale_forecast_does_not_claim_alerts_were_checked(self):
        out = self.made(now=self.now + pd.Timedelta(hours=7))
        self.assertTrue(out["forecast"]["stale"])
        self.assertEqual(out["forecast"]["age_hours"], 8)
        self.assertFalse(out["alerts"]["checked"])

    def test_active_alert(self):
        alert = self.made()["alerts"]["items"][0]
        self.assertEqual(alert["title"], "Outdoor workers: UV advisory")
        self.assertEqual((alert["from"], alert["to"]), ("Mon 11:00", "Mon 16:00"))

    def test_report_older_than_the_forecast_is_flagged(self):
        hour = self.now.floor("h")
        self.assertFalse(self.made()["report"]["outdated"])
        self.tables["agent_state"] = [state(hour - pd.Timedelta(hours=11))]
        report = self.made()["report"]
        self.assertTrue(report["outdated"])
        self.assertEqual(report["written"], "Monday 28 December, 00:00")
        self.assertEqual(report["writer"], "Written by fixed rules, not an LLM.")

    def test_text_from_the_snapshot_cannot_become_markup(self):
        self.tables["agent_call_log"] = [{**call(self.now, "failed"), "model": "<img src=x>",
                                          "response": "</pre><script>alert(1)</script>"}]
        text = json.dumps(self.made())
        self.assertNotIn("<img", text)
        self.assertNotIn("<script", text)
        self.assertIn("&lt;script&gt;", text)

    def test_no_snapshot(self):
        out = payload.build(None, self.now, load_failed=True)
        self.assertEqual(out["notices"][0]["level"], "error")
        for part in ("forecast", "report", "runs", "calls", "drift", "scores"):
            self.assertIsNone(out[part], part)
        self.assertFalse(out["alerts"]["known"])

    def test_a_failed_read_never_reads_as_nothing_saved(self):
        out = payload.build(None, self.now, load_failed=True)
        self.assertFalse(out["forecast_known"])
        self.assertEqual({a["summary"] for a in out["agents"]}, {"Could not be read"})
        self.tables = dict.fromkeys(self.tables, [])
        out = self.made()  # read, and really empty
        self.assertTrue(out["forecast_known"])
        self.assertNotIn("Could not be read", {a["summary"] for a in out["agents"]})

    def test_unread_table_is_named_or_marked_old(self):
        down = tuple(snapshot.DAYS)[:1]
        notices = [n["text"] for n in self.made(down=down)["notices"]]
        self.assertIn("The forecast could not be read just now.", notices)
        before = build(self.tables, self.now - pd.Timedelta(hours=1))
        notices = [n["text"] for n in self.made(down=down, previous=before)["notices"]]
        self.assertIn("The forecast could not be updated. Showing what was read at Mon 10:30.",
                      notices)

    def test_retrospective_scores_are_labelled_as_such(self):
        rows = {r["metric"]: r for r in self.made()["past"]["rows"]}
        self.assertEqual(rows["Temperature"]["reduction"], 37)  # 0.817 against 1.293
        self.assertFalse(rows["Rainfall"]["passed"])
        self.assertIsNone(rows["Rainfall"]["reduction"])
        text = json.dumps(self.made()["past"]).lower()
        self.assertIn("already been inspected", text)
        self.assertNotIn("held-out", text)
        self.assertNotIn("unseen", text)

    def test_live_scores_appear_when_reference_values_arrive(self):
        self.assertEqual(self.made()["scores"]["rows"], [])
        hour = self.now.floor("h")
        self.tables["forecast_scores"] = [
            {"model_version": version, "metric": "temperature_c", "horizon_h": h,
             "experimental": False, "actual": 20.0 + h, "error": 0.5, "baseline_error": 1.0}
            for version in (1, 2) for h in (1, 2)]
        scores = self.made()["scores"]
        self.assertEqual([(r["metric"], r["version"], r["hours"]) for r in scores["rows"]],
                         [("Temperature", 1, 2), ("Temperature", 2, 2)])
        row = scores["rows"][0]
        self.assertEqual((row["measure"], row["model"], row["baseline"], row["unit"]),
                         ("MAE", "0.500", "1.00", "°C"))
        self.assertEqual(row["reduction"], 50)
        self.assertIn("Humidity", scores["waiting"])
        self.assertNotIn("Temperature", scores["waiting"])

    def test_runs_and_drift(self):
        self.tables["drift_log"].append(drift_row(self.now, "breach", "us_aqi"))
        out = self.made()
        self.assertEqual(out["runs"][0], {"issued": "Mon 11:00", "saved": "Mon 11:15",
                                          "values": 192, "complete": True, "minutes": 15})
        self.assertEqual((out["drift"]["ok"], out["drift"]["breach"], out["drift"]["waiting"]),
                         (1, 1, 0))
        agents = {a["id"]: a["state"] for a in out["agents"]}
        self.assertEqual(agents, {"data": "ok", "forecast": "ok", "alert": "ok",
                                  "report": "fallback", "drift": "warn"})
        self.assertEqual(len(VALUES) * 24, out["expected_values"])

    def test_alert_keeps_its_recorded_value_beside_the_latest_forecast(self):
        """An alert once said UV 4.9 under a forecast that peaked at 4.7."""
        alert = self.made()["alerts"]["items"][0]
        self.assertIn("4.9", alert["text"])  # the recorded value is not rewritten
        self.assertEqual(alert["recorded"], "Mon 11:00")
        self.assertEqual(alert["latest"], "Latest forecast, issued Mon 11:00: for the rest of "
                         "this period, UV index peaks at 2.0, Mon 12:00.")

    def test_latest_value_for_a_heat_alert_and_a_period_with_no_hours(self):
        self.tables["agent_state"] = [state(self.now, hazard="heat")]
        self.assertIn("heat index peaks at 68.", self.made()["alerts"]["items"][0]["latest"])
        self.tables["agent_state"] = [state(self.now, expires_at=(
            self.now + pd.Timedelta(minutes=10)).isoformat())]
        self.assertIn("no UV index value", self.made()["alerts"]["items"][0]["latest"])

    def test_rain_total_is_not_given_for_part_of_the_day(self):
        rows = ledger(self.now.floor("h"))
        next(r for r in rows if r["metric"] == "rainfall_mm")["predicted"] = None
        self.tables["forecast_ledger"] = rows
        self.assertIsNone(self.made()["forecast"]["rain_total"])

    def test_drift_counts_keep_the_four_outcomes_apart(self):
        hour = self.now.floor("h")
        self.tables["drift_log"] = [
            drift_row(hour, status, metric) for status, metric in (
                ("ok", "uv_index"), ("insufficient_evidence", "us_aqi"),
                ("error", "temperature_c"))]
        out = self.made()
        self.assertEqual(out["drift"]["summary"],
                         "1 within limits, 1 awaiting data, 1 unavailable")
        self.assertEqual(out["drift"]["breach"], 0)
        self.assertEqual(out["agents"][4]["state"], "ok")

    def test_model_claims_name_the_measure_and_the_baseline(self):
        claims = {r["metric"]: r["claim"] for r in self.made()["past"]["rows"]}
        self.assertEqual(claims["Temperature"],
                         "37% lower MAE than GFS in the 2026 retrospective evaluation.")
        self.assertEqual(claims["Rain probability"], "4% lower Brier score than an "
                         "always-zero forecast in the 2026 retrospective evaluation.")
        self.assertTrue(claims["Rainfall"].startswith("No lower RMSE than an always-zero"))

    def test_a_gain_under_half_a_percent_is_not_called_a_loss(self):
        self.tables["forecast_scores"] = [
            {"model_version": 1, "metric": "temperature_c", "horizon_h": 1,
             "experimental": False, "actual": 20.0, "error": 0.999, "baseline_error": 1.0}]
        row = self.made()["scores"]["rows"][0]
        self.assertEqual((row["reduction"], row["better"]), (0, True))

    def test_an_earlier_report_is_not_a_fault_until_a_day_has_passed(self):
        hour = self.now.floor("h")
        for age, expected in ((11, "earlier"), (30, "delayed")):
            self.tables["agent_state"] = [state(hour - pd.Timedelta(hours=age))]
            self.assertEqual(self.made()["agents"][3]["state"], expected)

    def test_committed_climate_file(self):
        climate = data.read_json("climate.json")
        self.assertIsNotNone(payload.valid_climate(climate))
        self.assertEqual(climate["period"], {"from": "2024-01", "to": "2025-12",
                                             "hours": 17544})  # 731 days
        self.assertEqual(climate["corr"]["labels"][-1], "Ozone")
        self.assertLess((data.ROOT / "docs" / "climate.json").stat().st_size, 50_000)
        for season, shares in climate["rose"].items():
            self.assertAlmostEqual(sum(shares), 1, places=2, msg=season)

    def test_broken_or_missing_climate_file_is_left_out(self):
        for broken in (None, {}, {"format": 2}, {**data.read_json("climate.json"), "pm": []}):
            self.assertIsNone(payload.build(None, self.now, climate=broken)["climate"])

    def test_climate_aggregates(self):
        import climate_json

        hour = pd.Timedelta(hours=1)
        start = pd.Timestamp("2024-03-01T00:00:00+00:00")
        rows = [{**dict.fromkeys(climate_json.PROFILES, float(i % 24)), "pm2_5": 12.0 + i % 2,
                 "pm10": float(i % 7), "nitrogen_dioxide": float(i % 5), "ozone": float(i % 3),
                 "us_aqi": 40.0 + i % 24, "wind_direction_10m": 270.0,
                 "local": (start + i * hour).tz_convert("Asia/Karachi")} for i in range(24 * 366)]
        weather = {"2024-03-01T00:00": {"precipitation": 1.5},
                   "2026-01-01T00:00": {"precipitation": 2.0}}
        made = climate_json.build(rows, weather)
        self.assertEqual(made["hour"]["temperature_2m"][5], 0.0)  # 05:00 Karachi is hour 0 UTC
        self.assertEqual(made["pm"], [[10, 51.5]])
        self.assertEqual(made["rose"]["winter"][12], 1.0)  # sector 12 of 16 is west
        self.assertEqual(made["rain"], [
            {"month": "2024-03", "mm": 1.5, "hours": 1, "retrospective": False},
            {"month": "2026-01", "mm": 2.0, "hours": 1, "retrospective": True}])
        self.assertIsNotNone(payload.valid_climate(made))


if __name__ == "__main__":
    unittest.main()
