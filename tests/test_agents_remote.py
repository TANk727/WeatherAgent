"""Agent state and logs in Hopsworks, with stand-in groups and fresh machines."""

import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import pandas as pd

from src.agents import drift, ledger_hopsworks, notify, remote, report, scoring, training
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

    def run_once(self, now=NOW, llm=None, store=None, bundle=None, outbox=None, actuals=None,
                 notifier=None, resolve=None, start=None, **values):
        store = store or Store()
        if outbox:
            remote.import_outbox(store, outbox)
        bundle = bundle or FakeBundle({**CALM, "wind_speed_ms": 12.0, **values})
        deps = graph.Deps(
            resolve or (lambda: (bundle, ORIGIN)), lambda: (None, None), store, sleep=quiet,
            llm=llm, actuals=actuals, notifier=notifier or notify.DryRun(),
            start_training=start,
            restore=lambda s, moment: remote.restore(s, self.far, moment, quiet),
            sync=lambda s: ledger_hopsworks.sync(s, self.far, SimpleNamespace, quiet),
            flush=lambda s: remote.flush(s, self.far, SimpleNamespace, quiet))
        state = graph.run(deps, now)
        if outbox:
            remote.export_outbox(store, outbox)
        return state, deps.notifier.messages, store

    def drifting(self, now, start):
        """One run on a fresh machine whose drift check asks for training."""
        result = {"window_end": now.date().isoformat(), "counts": {}, "scored": 0, "board": [],
                  "coverage": {}, "model_version": 1, "retrain_recommended": True,
                  "reasons": ["performance:us_aqi"],
                  "checks": [{"check": "performance:us_aqi", "status": "breach", "n": 200,
                              "value": 30.0, "threshold": 17.7},
                             {"check": "input:uv_index", "status": "ok", "n": 300,
                              "value": 0.1, "threshold": 1.0}]}
        with mock.patch.object(drift, "monitor", return_value=result):
            state, sent, _ = self.run_once(now, start=start)
        return state, [m for m in sent if m["audience"] == "team"]

    def outbox(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name) / "outbox.json"

    def test_the_next_machine_remembers_alerts_and_the_daily_report(self):
        first, sent, _ = self.run_once()
        self.assertEqual((first["errors"], len(sent)), ([], 3))
        self.assertEqual(first["report"]["trigger"], "daily")
        second, sent, _ = self.run_once(NOW + HOUR)
        self.assertEqual((second["errors"], sent, second["report"]), ([], [], None))
        self.assertEqual(len(self.far.rows("forecast_ledger")), 384)
        # Nothing that matters changed, so no second snapshot (one Spark job).
        self.assertEqual(len(self.far.rows("agent_state")), 1)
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
        self.assertEqual((len(ids), len(set(ids))), (2, 2))

    def test_one_failing_log_does_not_stop_the_others(self):
        self.run_once()
        self.far.groups["agent_state"].keep = 0
        store = Store()
        store.add_records("agent_state", [{**remote.common(NOW + HOUR, "x"), "state_id": "a",
                          "city": "karachi", "forecast_status": "ok", "active_alerts": 0,
                          "changes": 0, "errors": 0, "report_id": "", "state_json": "{}"}],
                          "state_id")
        call = Recorder(lambda *args: "text", ["m"])
        call.ask("weather_report", "system", "body")
        store.add_records("agent_call_log", call.drain(), "call_id")
        with self.assertRaisesRegex(ing.IngestionError, "agent_state: 1 rows not verified"):
            remote.flush(store, self.far, SimpleNamespace, quiet)
        self.assertEqual(store.pending_records("agent_call_log"), [])

    def test_llm_calls_reach_the_call_log(self):
        def client(model, system, body, as_json):
            if model == "down":
                raise TimeoutError("key=secret-value")
            if not as_json:
                return ("Windy: a wind alert, at advisory and warning level, for the general "
                        "public, sensitive groups and outdoor workers.")
            return json.dumps({key: f"An {a['severity']} for {a['audience']}: wind reaches 12."
                               for key, a in json.loads(body).items()})

        llm = Recorder(client, ["down", "backup"], ("secret-value",))
        state, sent, _ = self.run_once(llm=llm)
        self.assertEqual(state["errors"], [])
        self.assertEqual(state["report"]["generator"], "llm")
        rows = self.far.rows("agent_call_log")
        self.assertCountEqual([(r["agent"], r["model"], r["status"]) for r in rows],
                              [("alert", "down", "failed"), ("alert", "backup", "ok"),
                               ("weather_report", "down", "failed"),
                               ("weather_report", "backup", "ok")])
        self.assertNotIn("secret-value", str(rows))
        self.assertTrue(all("wind reaches 12." in m["body"] for m in sent))
        # The wording is part of the saved state.
        body = json.loads(self.far.rows("agent_state")[0]["state_json"])
        self.assertIn("wind reaches 12.", body["alerts"]["wind:general"]["text"])
        # A quiet hour asks nothing.
        self.run_once(NOW + HOUR, llm=llm)
        self.assertEqual(len(self.far.rows("agent_call_log")), 4)

    def test_total_llm_failure_changes_nothing_but_the_log(self):
        def down(*args):
            raise ConnectionError("offline")

        _, plain, _ = self.run_once()
        self.far = Hopsworks()
        state, sent, _ = self.run_once(llm=Recorder(down, ["a", "b"]))
        self.assertEqual([m["body"] for m in sent], [m["body"] for m in plain])
        self.assertIn("Temperature:", state["report"]["text"])
        self.assertEqual(state["errors"], [])
        # Both models failed once; the report did not try them again.
        self.assertEqual([r["status"] for r in self.far.rows("agent_call_log")], ["failed"] * 2)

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

    # -- hourly automation ---------------------------------------------------
    def test_a_complete_hour_is_not_run_again(self):
        self.run_once()

        def never():
            raise AssertionError("the model must not be loaded again")

        state, sent, _ = self.run_once(NOW + pd.Timedelta(minutes=30), resolve=never)
        self.assertTrue(state["complete"])
        self.assertEqual((sent, state["errors"], state.get("forecast")), ([], [], None))

    def test_state_is_saved_again_before_a_stored_alert_would_lapse(self):
        # Windy all the time: the alert ends 24 h ahead, one hour later every run.
        self.run_once()
        sent = []
        for hour in range(1, 24):
            sent += self.run_once(NOW + hour * HOUR)[1]
        self.assertEqual(sent, [])
        self.assertLess(len(self.far.rows("agent_state")), 6)  # not 24
        self.assertEqual(len(self.far.rows("forecast_ledger")), 24 * 192)

    def test_failed_state_upload_is_recovered_from_the_outbox(self):
        self.run_once()
        path = self.outbox()
        self.far.groups["agent_state"].keep = 0
        state, sent, _ = self.run_once(NOW + HOUR, outbox=path, wind_speed_ms=18.0)
        self.assertTrue(sent)
        self.assertIn("save", [e["agent"] for e in state["errors"]])
        self.assertEqual(len(self.far.rows("forecast_ledger")), 384)  # the ledger still went
        self.far.groups["agent_state"].keep = None
        _, sent, _ = self.run_once(NOW + 2 * HOUR, outbox=path, wind_speed_ms=18.0)
        self.assertEqual(sent, [])
        self.assertEqual(len(self.far.rows("agent_state")), 2)
        self.assertFalse(any(json.loads(path.read_text(encoding="utf-8")).values()))

    def test_same_hour_retry_after_a_failed_state_upload(self):
        self.run_once()
        path = self.outbox()
        self.far.groups["agent_state"].keep = 0
        self.run_once(NOW + HOUR, outbox=path, wind_speed_ms=18.0)
        self.far.groups["agent_state"].keep = None
        state, sent, _ = self.run_once(NOW + HOUR, outbox=path, wind_speed_ms=18.0)
        self.assertNotIn("complete", state)  # rows were waiting, so it ran
        self.assertEqual((sent, state["errors"]), ([], []))
        self.assertEqual(len(self.far.rows("agent_state")), 2)

    def test_without_the_outbox_a_repeated_alert_has_the_same_delivery_id(self):
        self.run_once()
        self.far.groups["agent_state"].keep = 0
        _, first, _ = self.run_once(NOW + HOUR, wind_speed_ms=18.0)
        _, second, _ = self.run_once(NOW + 2 * HOUR, wind_speed_ms=18.0)
        ids = [[m["delivery_id"] for m in sent] for sent in (first, second)]
        self.assertTrue(ids[0])
        self.assertEqual(*ids)

    def test_an_alert_that_returns_gets_a_new_delivery_id(self):
        ids = []
        for hour, wind in enumerate((12.0, 3.0, 12.0)):
            _, sent, _ = self.run_once(NOW + hour * HOUR, wind_speed_ms=wind)
            ids += [m["delivery_id"] for m in sent]
        self.assertEqual((len(ids), len(set(ids))), (9, 9))

    def test_failed_and_partial_ledger_uploads_are_completed_by_a_retry(self):
        for kept, use_outbox in ((0, True), (100, True), (100, False)):
            with self.subTest(kept=kept, outbox=use_outbox):
                self.far = Hopsworks()
                self.run_once()
                path = self.outbox() if use_outbox else None
                self.far.groups["forecast_ledger"].keep = kept
                state, _, _ = self.run_once(NOW + HOUR, outbox=path)
                self.assertIn("save", [e["agent"] for e in state["errors"]])
                self.far.groups["forecast_ledger"].keep = None
                state, sent, _ = self.run_once(NOW + HOUR, outbox=path)
                self.assertEqual((sent, state["errors"]), ([], []))
                ids = [r["forecast_id"] for r in self.far.rows("forecast_ledger")]
                self.assertEqual((len(ids), len(set(ids))), (384, 384))

    def test_unavailable_registry_then_a_retry_in_the_same_hour(self):
        self.run_once()

        def none():
            raise RuntimeError("registry down")

        state, sent, _ = self.run_once(NOW + HOUR, resolve=none)
        self.assertEqual((sent, state["forecast"]["status"]), ([], "unavailable"))
        self.assertEqual(len(self.far.rows("forecast_ledger")), 192)
        state, sent, _ = self.run_once(NOW + HOUR + pd.Timedelta(minutes=20))
        self.assertEqual((sent, state["errors"]), ([], []))
        self.assertEqual(len(self.far.rows("forecast_ledger")), 384)

    def test_one_undelivered_message_does_not_repeat_the_others(self):
        class OneDown(notify.DryRun):
            def send(self, audience, *rest):
                if audience == "general":
                    raise ConnectionError("down")
                super().send(audience, *rest)

        state, sent, _ = self.run_once(notifier=OneDown())
        self.assertEqual(len(sent), 2)
        self.assertIn("notify", [e["agent"] for e in state["errors"]])
        _, sent, _ = self.run_once(NOW + HOUR)
        self.assertEqual([m["audience"] for m in sent], ["general"])

    def test_one_daily_report_per_karachi_date(self):
        midnight = pd.Timestamp("2027-01-10 19:00", tz="UTC")  # 00:00 PKT on the 11th
        reports = []
        for minutes in (-115, -55, 5, 25, 65):
            state, _, _ = self.run_once(midnight + pd.Timedelta(minutes=minutes))
            if made := state.get("report"):
                reports.append((made["local_date"], made["trigger"], made["report_id"]))
        self.assertEqual([r[:2] for r in reports],
                         [("2027-01-10", "daily"), ("2027-01-11", "daily")])
        # Lost state cannot produce a second identity for the same day.
        self.far = Hopsworks()
        state, _, _ = self.run_once(midnight + pd.Timedelta(hours=9))
        self.assertEqual(state["report"]["report_id"], reports[1][2])

    def test_a_new_alert_adds_a_report_to_the_daily_one(self):
        seen = []
        for hour, wind in enumerate((3.0, 3.0, 12.0, 12.0, 18.0)):
            state, _, _ = self.run_once(NOW + hour * HOUR, wind_speed_ms=wind)
            made = state["report"]
            seen.append(made and made["trigger"])
            if hour == 2:
                self.assertIn("Alerts:", made["text"])
        # Quiet daily report; new alert at hour 2; escalation at hour 4.
        self.assertEqual(seen, ["daily", None, "new_alert", None, "new_alert"])

    def test_the_command_line_dry_run_reaches_no_remote_store(self):
        from scripts import run_agents
        from src.agents import runtime

        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder) / name for name in ("a.db", "b.db")]
            bundle = FakeBundle({**CALM, "wind_speed_ms": 12.0})
            with mock.patch.multiple(
                    runtime, STATE=files[0], REMOTE_STATE=files[1],
                    Hopsworks=mock.Mock(side_effect=AssertionError("remote store used")),
                    local_actuals=lambda: (pd.DataFrame(), "none"),
                    providers=lambda *a: (lambda: (bundle, ORIGIN), lambda: (None, None))), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(run_agents.main([]), 0)
            self.assertIn("dry run, none sent", out.getvalue())
            self.assertFalse(any(f.exists() for f in files))

    # -- drift starts training -----------------------------------------------
    def test_drift_starts_one_training_run_and_tells_the_team_once(self):
        starts, told, actions = [], [], []
        for hours in (0, 1, 30, 73):
            state, team = self.drifting(NOW + hours * HOUR, lambda: starts.append(1))
            self.assertEqual(state["errors"], [])
            told.append(len(team))
            actions.append(state["drift"]["action"])
        self.assertEqual(actions, ["training started", "training already started",
                                   "training already started", "training started"])
        self.assertEqual((len(starts), told), (2, [1, 0, 0, 1]))
        rows = self.far.rows("drift_log")
        self.assertEqual({r["action"] for r in rows if r["metric"] == "uv_index"}, {"none"})
        self.assertEqual({r["action"] for r in rows if r["metric"] == "us_aqi"}, set(actions))
        self.assertEqual(len(rows), len({r["drift_id"] for r in rows}))

    def test_a_failed_start_is_reported_and_tried_again(self):
        def broken():
            raise ConnectionError("no route")

        state, team = self.drifting(NOW, broken)
        self.assertEqual(state["drift"]["action"], "training start failed")
        self.assertEqual((len(team), state["errors"][0]["agent"]), (1, "drift"))
        starts = []
        state, team = self.drifting(NOW + HOUR, lambda: starts.append(1))
        self.assertEqual((len(starts), team[0]["subject"]), (1, "Drift: training started"))

    def test_without_the_switch_drift_only_recommends(self):
        state, team = self.drifting(NOW, None)
        self.assertEqual(state["drift"]["action"], "retraining recommended")
        self.assertEqual(len(team), 1)
        _, team = self.drifting(NOW + HOUR, None)
        self.assertEqual(team, [])

    def test_the_start_request(self):
        seen = []

        def opener(request, timeout):
            seen.append(request)
            return io.BytesIO(b"")

        training.github_starter({"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}, opener)()
        self.assertTrue(seen[0].full_url.endswith(
            "/repos/o/r/actions/workflows/daily-training.yml/dispatches"))
        body = json.loads(seen[0].data)
        self.assertEqual((body["ref"], body["inputs"]["reason"]), ("main", "drift"))
        with self.assertRaises(ValueError):
            training.github_starter({})

    # -- live scoring ----------------------------------------------------------
    def labels(self, until):
        """References for every hour up to `until`, readable from then on."""
        times = pd.date_range(NOW.floor("h") - pd.Timedelta(days=3), until, freq="h")
        frame = pd.DataFrame(index=times)
        for name in ("temperature_c", "relative_humidity_pct", "wind_speed_ms", "us_aqi",
                     "wind_direction_deg", "uv_index", "precipitation_mm"):
            frame[name] = 4.0 if name != "precipitation_mm" else 0.0
            frame[f"{name}_available_at"] = until
        return lambda: (frame, "test references")

    def test_forecasts_are_scored_once_when_labels_arrive(self):
        first, _, _ = self.run_once(actuals=self.labels(NOW.floor("h")))
        self.assertEqual(first["drift"]["scored"], 0)
        self.assertEqual(self.far.rows("forecast_scores"), [])
        later = NOW + 12 * HOUR
        second, _, _ = self.run_once(later, actuals=self.labels(NOW.floor("h") + 6 * HOUR))
        self.assertEqual(second["drift"]["scored"], 6 * 8)
        counts = second["drift"]["coverage"]["temperature_c"]
        # 24 + 24 forecasts: 6 scored, 6 past without a label, the rest ahead.
        self.assertEqual(counts, {"scored": 6, "pending": 6, "future": 36, "not_scorable": 0})
        third, _, _ = self.run_once(later + HOUR, actuals=self.labels(NOW.floor("h") + 6 * HOUR))
        self.assertEqual(third["drift"]["scored"], 0)
        self.assertEqual(self.far.groups["forecast_scores"].inserts, 1)
        rows = self.far.rows("forecast_scores")
        self.assertEqual({r["model_version"] for r in rows}, {1})
        self.assertEqual({r["metric"] for r in rows if r["experimental"]},
                         {"rainfall_mm", "rain_probability"})
        wind = [r for r in rows if r["metric"] == "wind_speed_ms"]
        self.assertEqual({(r["error"], r["baseline"], r["baseline_error"]) for r in wind},
                         {(8.0, 4.0, 0.0)})
        self.assertTrue(all(r["event_time"] == r["target_time"] for r in rows))

    def test_scoreboard_keeps_versions_and_horizons_apart(self):
        def rows(version, error):
            return [{"forecast_id": f"{version}{h}", "model_version": version, "horizon_h": h,
                     "metric": "temperature_c", "experimental": False, "actual": float(h),
                     "error": error * h, "baseline_error": 1.0} for h in range(1, 25)]

        board = {(b["model_version"], b["horizons"]): b
                 for b in scoring.scoreboard(rows(1, 1.0) + rows(2, 0.0))}
        self.assertEqual(len(board), 10)
        self.assertEqual(board[1, "1-6"]["mae"], 3.5)
        self.assertEqual((board[2, "1-24"]["rmse"], board[2, "1-24"]["r2"]), (0.0, 1.0))
        self.assertEqual(board[1, "19-24"]["baseline_mae"], 1.0)

    def test_old_versions_are_scored_but_do_not_trigger_drift(self):
        store = Store()
        base = {"city": "karachi", "model_name": "m", "bundle_version": "b", "unit": "C",
                "model_family": "lstm", "metric": "temperature_c", "horizon_h": 1,
                "status": "ok", "available_at_estimated": False, "source": "t",
                "data_type": "forecast"}
        start = NOW.floor("h") - pd.Timedelta(days=10)
        for i in range(200):
            issued = (start + i * HOUR).isoformat()
            store.add_forecasts([{**base, "forecast_id": str(i), "event_time": issued,
                                  "model_version": 1 if i < 180 else 2, "predicted": 40.0,
                                  "target_time": (start + (i + 1) * HOUR).isoformat(),
                                  "available_at": issued, "ingested_at": issued}])
        times = pd.date_range(start - pd.Timedelta(days=2), NOW, freq="h")
        frame = pd.DataFrame({"temperature_c": 4.0, "temperature_c_available_at": times},
                             index=times)
        result = drift.monitor(store, None, drift.load(drift.REFERENCE),
                               drift.load(drift.CONFIG), NOW, frame, "test")
        self.assertEqual((result["scored"], result["model_version"]), (200, 2))
        self.assertEqual({b["model_version"] for b in result["board"]}, {1, 2})
        self.assertEqual(result["reasons"], [])  # 20 rows of version 2: too few to judge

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
