"""Forecast Agent and ledger, offline with a stand-in bundle."""

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.agents import forecast, ledger_hopsworks
from src.agents.store import Store
from src.data.http import SourceError
from src.forecasting import inference

NOW = pd.Timestamp("2027-01-10 03:05", tz="UTC")


class FakeBundle:
    """Returns a fixed forecast in the shape Bundle.forecast uses."""

    def __init__(self, values=None, missing=()):
        self.values = {o: 1.0 for o in inference.OUTPUTS}
        self.values.update(values or {})
        self.missing = set(missing)
        self.manifest = {"version": "test", "cutoff": "2027-01-09 00:00:00+00:00",
                         "models": {m: {"family": "lstm"} for m in inference.CHAMPIONS}}

    def forecast(self, weather, air, issue_time, now=None):
        rows = []
        for h in range(1, 25):
            values = {}
            for output in inference.OUTPUTS:
                gone = output in self.missing
                value = self.values[output]
                value = value(h) if callable(value) else value
                status = ("unavailable" if gone else
                          "experimental" if output in inference.EXPERIMENTAL else "ok")
                values[output] = {"value": None if gone else value, "status": status}
            rows.append({"horizon_h": h, "values": values,
                         "target_time": (issue_time + pd.Timedelta(hours=h)).isoformat()})
        return {"issue_time": issue_time.isoformat(), "generated_at": str(now),
                "status": "degraded" if self.missing else "ok", "stale": False,
                "warnings": [], "units": {o: s[1] for o, s in inference.OUTPUTS.items()},
                "provenance": {"inputs": "test inputs", "bundle": "test"}, "forecasts": rows}


ORIGIN = {"source": "registry", "registry_version": 1, "manifest_version": None}


def agent(bundle, now=NOW, load=lambda: (None, None)):
    return forecast.run(lambda: (bundle, ORIGIN), load, now=now, sleep=lambda s: None)


class FakeGroup:
    """A feature group that keeps inserted frames in memory."""

    def __init__(self, keep=None):
        self.rows, self.inserts, self.keep = [], 0, keep
        job = type("Run", (), {"state": "FINISHED", "final_status": "SUCCEEDED",
                                  "submission_time": "2026-12-27T00:00:00.000Z"})()
        self.materialization_job = type("Job", (), {"get_executions": lambda s: [job]})()

    def insert(self, frame, operation, wait, write_options):
        self.inserts += 1
        self.options = write_options
        self.rows += frame.to_dict("records")[: self.keep]

    def get_feature(self, name):
        return pd.Timestamp(0, tz="UTC")

    def filter(self, condition):
        return self

    def read(self):
        return pd.DataFrame(self.rows)


class ForecastAgentTests(unittest.TestCase):
    def test_all_outputs_and_horizons_reach_the_ledger(self):
        rows = agent(FakeBundle())["rows"]
        self.assertEqual(len(rows), 24 * len(inference.OUTPUTS))
        self.assertEqual(len({r["forecast_id"] for r in rows}), len(rows))
        first = rows[0]
        self.assertEqual(first["event_time"], "2027-01-10T03:00:00+00:00")
        self.assertEqual(first["model_version"], 1)
        self.assertEqual(first["data_type"], "forecast")
        self.assertTrue(first["unit"] and first["source"] and first["model_family"])

    def test_repeated_runs_add_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            store = Store(path)
            store.add_forecasts(agent(FakeBundle())["rows"])
            store.close()
            store = Store(path)  # after a restart
            again = agent(FakeBundle({"temperature_c": 9.0}), NOW + pd.Timedelta(minutes=20))
            report = store.add_forecasts(again["rows"])
            self.assertEqual(report["inserted"], 0)
            self.assertEqual(report["differs"], 24)
            stored = store.ledger("metric = 'temperature_c'")
            self.assertEqual({r["predicted"] for r in stored}, {1.0})
            store.close()

    def test_partial_forecast_is_completed_by_a_later_run(self):
        store = Store()
        first = agent(FakeBundle(missing=["us_aqi", "uv_index"]))
        self.assertEqual(first["status"], "degraded")
        self.assertEqual(store.add_forecasts(first["rows"])["inserted"], 6 * 24)
        self.assertEqual(store.add_forecasts(agent(FakeBundle())["rows"])["inserted"], 2 * 24)

    def test_outages_are_reported_not_raised(self):
        def offline():
            raise SourceError("down")

        result = agent(FakeBundle(), load=offline)
        self.assertEqual((result["status"], result["rows"], result["error_type"]),
                         ("unavailable", [], "SourceError"))

        def none():
            raise RuntimeError("no bundle")

        self.assertEqual(forecast.run(none, offline, now=NOW)["reason"],
                         "no verified champion bundle")


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.add_forecasts(agent(FakeBundle())["rows"])
        self.group = FakeGroup()
        self.original = ledger_hopsworks.wr.get_or_create_group
        ledger_hopsworks.wr.get_or_create_group = lambda *a, **k: (self.group, True)
        self.addCleanup(setattr, ledger_hopsworks.wr, "get_or_create_group", self.original)

    def sync(self):
        return ledger_hopsworks.sync(self.store, None, None, sleep=lambda s: None)

    def test_uploads_once_with_tls_options(self):
        self.assertEqual(self.sync()["inserted"], 192)
        self.assertEqual(self.sync()["inserted"], 0)
        self.assertEqual(self.group.inserts, 1)
        self.assertTrue(
            self.group.options["kafka_producer_config"]["enable.ssl.certificate.verification"])

    def test_partial_upload_fails_and_resumes_without_duplicates(self):
        self.group.keep = 100
        with self.assertRaises(ledger_hopsworks.ing.IngestionError):
            self.sync()
        self.assertEqual(len(self.store.pending()), 92)
        self.group.keep = None
        self.assertEqual(self.sync()["inserted"], 92)
        ids = [r["forecast_id"] for r in self.group.rows]
        self.assertEqual((len(ids), len(set(ids))), (192, 192))

    def test_rows_already_remote_are_not_inserted_again(self):
        self.group.rows = [dict(r) for r in self.store.pending()]
        result = self.sync()
        self.assertEqual((result["inserted"], result["confirmed"]), (0, 192))


class WorkflowTests(unittest.TestCase):
    def test_forecast_workflow_is_disabled_until_reviewed(self):
        text = (Path(__file__).resolve().parent.parent
                / ".github" / "workflows" / "forecast.yml").read_text(encoding="utf-8")
        live = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        self.assertFalse([line for line in live if "schedule:" in line or "cron:" in line])
        self.assertIn('[ "$ENABLED" = "enabled" ] && [ "$DRY_RUN" != "true" ]', text)


if __name__ == "__main__":
    unittest.main()
