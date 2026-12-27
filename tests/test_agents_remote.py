"""Agent state and logs in Hopsworks, with stand-in groups and fresh machines."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from src.agents import ledger_hopsworks, remote, report
from src.agents.llm import Recorder
from src.agents.store import Store
from src.feature_store import ingestion as ing
from tests.test_agents_alerts import CALM
from tests.test_agents_forecast import NOW, ORIGIN, FakeBundle

HAS_GRAPH = importlib.util.find_spec("langgraph") is not None
if HAS_GRAPH:
    from src.agents import graph

HOUR = pd.Timedelta(hours=1)


class Since:
    def __ge__(self, moment):
        return pd.Timestamp(moment)


class Group:
    """Keeps rows; returns timestamps without a timezone, as the service does."""

    def __init__(self, name, version, primary_key, features):
        self.name, self.version = name, version
        self.primary_key, self.features = primary_key, features
        self.online_enabled, self.rows, self.inserts, self.keep = False, [], 0, None
        run = SimpleNamespace(state="FINISHED", final_status="SUCCEEDED",
                              submission_time="2026-12-27T00:00:00.000Z")
        self.materialization_job = SimpleNamespace(
            get_executions=lambda: [run] if self.rows else [])

    def insert(self, frame, operation, wait, write_options):
        assert write_options["kafka_producer_config"]["enable.ssl.certificate.verification"]
        assert list(frame.columns) == [f.name for f in self.features]
        self.inserts += 1
        self.rows += frame.to_dict("records")[: self.keep]

    def get_feature(self, name):
        return Since()

    def filter(self, since):
        rows = [r for r in self.rows if r["event_time"] >= since]
        frame = pd.DataFrame(rows, columns=[f.name for f in self.features])
        for column in frame:
            if isinstance(frame[column].dtype, pd.DatetimeTZDtype):
                frame[column] = frame[column].dt.tz_localize(None)
        return SimpleNamespace(read=lambda: frame)


class Hopsworks:
    def __init__(self):
        self.groups, self.down = {}, False

    def get_feature_groups(self):
        if self.down:
            raise ConnectionError("query service")
        return list(self.groups.values())

    def get_feature_group(self, name, version):
        return self.groups[name]

    def create_feature_group(self, name, version, primary_key, features, **other):
        self.groups[name] = Group(name, version, primary_key, features)
        return self.groups[name]

    def rows(self, name):
        return self.groups[name].rows if name in self.groups else []


def quiet(seconds):
    return None


@unittest.skipUnless(HAS_GRAPH, "langgraph not installed")
class FreshMachineTests(unittest.TestCase):
    """Every run starts with an empty local store, as on GitHub."""

    def setUp(self):
        self.far = Hopsworks()

    def run_once(self, now=NOW, llm=None, store=None, bundle=None, **values):
        store = store or Store()
        bundle = bundle or FakeBundle({**CALM, "wind_speed_ms": 12.0, **values})
        deps = graph.Deps(
            lambda: (bundle, ORIGIN), lambda: (None, None), store, sleep=quiet, llm=llm,
            restore=lambda s, moment: remote.restore(s, self.far, moment, quiet),
            sync=lambda s: ledger_hopsworks.sync(s, self.far, SimpleNamespace, quiet),
            flush=lambda s: remote.flush(s, self.far, SimpleNamespace, quiet))
        return graph.run(deps, now), deps.notifier.messages, store

    def test_the_next_machine_remembers_alerts_and_the_daily_report(self):
        first, sent, _ = self.run_once()
        self.assertEqual((first["errors"], len(sent)), ([], 3))
        self.assertEqual(first["report"]["trigger"], "daily")
        second, sent, _ = self.run_once(NOW + HOUR)
        self.assertEqual((second["errors"], sent, second["report"]), ([], [], None))
        self.assertEqual(len(self.far.rows("forecast_ledger")), 384)
        self.assertEqual(len(self.far.rows("agent_state")), 2)
        latest = json.loads(self.far.rows("agent_state")[-1]["state_json"])
        self.assertEqual(latest["alerts"]["wind:general"]["first_issued"], NOW.isoformat())
        self.assertEqual(latest["report"]["trigger"], "daily")

    def test_escalation_and_resolution_work_across_machines(self):
        self.run_once()
        _, sent, _ = self.run_once(NOW + HOUR, wind_speed_ms=18.0)
        self.assertEqual({m["subject"] for m in sent}, {"Warning: wind (escalated)"})
        _, sent, _ = self.run_once(NOW + 2 * HOUR, wind_speed_ms=3.0)
        self.assertEqual({m["subject"] for m in sent}, {"Resolved: wind"})

    def test_a_repeated_run_writes_nothing(self):
        self.run_once()
        before = {n: (g.inserts, len(g.rows)) for n, g in self.far.groups.items()}
        self.run_once(NOW + pd.Timedelta(minutes=10))
        self.assertEqual({n: (g.inserts, len(g.rows)) for n, g in self.far.groups.items()},
                         before)

    def test_unknown_state_is_not_treated_as_empty(self):
        self.run_once()
        self.far.down = True
        state, sent, store = self.run_once(NOW + HOUR)
        self.assertEqual((sent, state["report"], state["drift"]), ([], None, None))
        self.assertEqual(state["forecast"]["status"], "ok")  # still forecasts
        self.assertEqual(store.pending_records("agent_state"), [])
        self.assertIn("restore", [e["agent"] for e in state["errors"]])
        self.far.down = False
        _, sent, _ = self.run_once(NOW + 2 * HOUR)
        self.assertEqual(sent, [])  # the alert was not forgotten

    def test_unsent_snapshot_is_uploaded_by_the_next_run_on_the_same_machine(self):
        self.run_once()
        self.far.groups["agent_state"].keep = 0
        state, _, store = self.run_once(NOW + HOUR, wind_speed_ms=18.0)
        self.assertIn("save", [e["agent"] for e in state["errors"]])
        self.assertEqual(len(store.pending_records("agent_state")), 1)
        self.far.groups["agent_state"].keep = None
        _, sent, _ = self.run_once(NOW + 2 * HOUR, wind_speed_ms=18.0, store=store)
        self.assertEqual(sent, [])  # kept the newer local state: no second escalation
        self.assertEqual(store.pending_records("agent_state"), [])
        ids = [r["state_id"] for r in self.far.rows("agent_state")]
        self.assertEqual((len(ids), len(set(ids))), (3, 3))

    def test_one_failing_log_does_not_stop_the_others(self):
        self.run_once()
        self.far.groups["agent_state"].keep = 0
        store = Store()
        store.add_records("agent_state", [{**remote.common(NOW + HOUR, "x"), "state_id": "a",
                          "city": "karachi", "forecast_status": "ok", "active_alerts": 0,
                          "changes": 0, "errors": 0, "report_id": "", "state_json": "{}"}],
                          "state_id")
        call = Recorder(lambda body: "text", "weather_report", "m")
        call("body")
        store.add_records("agent_call_log", call.drain(), "call_id")
        with self.assertRaisesRegex(ing.IngestionError, "agent_state: 1 rows not verified"):
            remote.flush(store, self.far, SimpleNamespace, quiet)
        self.assertEqual(store.pending_records("agent_call_log"), [])

    def test_llm_calls_reach_the_call_log(self):
        def down(body):
            raise TimeoutError("key=secret-value")

        for client, status in ((lambda body: "Windy, with a wind alert.", "ok"), (down, "failed"),
                               (lambda body: "It will be 99 C.", "rejected")):
            with self.subTest(status):
                self.far = Hopsworks()
                llm = Recorder(client, "weather_report", "model-x", report.SYSTEM,
                               ("secret-value",))
                state, _, _ = self.run_once(llm=llm)
                self.assertEqual(state["errors"], [])
                (row,) = self.far.rows("agent_call_log")
                self.assertEqual((row["status"], row["model"]), (status, "model-x"))
                self.assertIn("Temperature:", row["prompt"])
                self.assertTrue(row["prompt"].startswith(report.SYSTEM))
                self.assertNotIn("secret-value", str(row))
                self.assertIn("Temperature:" if status != "ok" else "Windy, with a wind alert.",
                              state["report"]["text"])

    def test_drift_log_has_one_row_per_check_day_and_status(self):
        self.run_once()
        rows = list(self.far.rows("drift_log"))
        self.assertEqual({r["drift_type"] for r in rows},
                         {"missing data", "data drift", "prediction drift", "model drift"})
        self.assertEqual({r["action"] for r in rows}, {"none"})
        self.run_once(NOW + HOUR)
        self.assertEqual(len(self.far.rows("drift_log")), len(rows))
        self.run_once(NOW + 24 * HOUR)
        self.assertEqual(len(self.far.rows("drift_log")), 2 * len(rows))

    def test_drift_breaches_are_remembered_for_the_next_day(self):
        store = Store()
        store.add_drift("2027-01-09", [{"check": "input:us_aqi", "status": "breach"}])
        row = remote.snapshot(store, {"now": NOW.isoformat()})
        store.add_records("agent_state", [row], "state_id")
        remote.flush(store, self.far, SimpleNamespace, quiet)
        fresh = Store()
        remote.restore(fresh, self.far, NOW + HOUR, quiet)
        self.assertEqual(fresh.drift_history(), [
            {"window_end": "2027-01-09", "check": "input:us_aqi", "status": "breach"}])

    def test_local_file_store_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.db"
            _, _, store = self.run_once(store=Store(path))
            store.close()
            again = Store(path)
            self.assertEqual(again.pending_records("agent_state"), [])
            self.assertEqual(len(again.ledger("synced = 1")), 192)
            again.close()


if __name__ == "__main__":
    unittest.main()
