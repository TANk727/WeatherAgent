"""The whole graph: normal runs, outages, restarts and partial failures."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.agents.store import Store
from src.data.http import SourceError
from tests.test_agents_alerts import CALM
from tests.test_agents_forecast import NOW, ORIGIN, FakeBundle

HAS_GRAPH = importlib.util.find_spec("langgraph") is not None
if HAS_GRAPH:
    from src.agents import graph


@unittest.skipUnless(HAS_GRAPH, "langgraph not installed")
class GraphTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "state.db"

    def run_graph(self, bundle=None, now=NOW, load=None, **options):
        store = Store(self.path)  # a fresh process each time
        try:
            bundle = bundle or FakeBundle({**CALM, "wind_speed_ms": 12.0})
            deps = graph.Deps(lambda: (bundle, ORIGIN), load or (lambda: (None, None)), store,
                              sleep=lambda s: None, **options)
            state = graph.run(deps, now)
            return state, deps.notifier.messages, {
                "ledger": len(store.ledger()), "alerts": store.alerts(),
                "events": store.events()}
        finally:
            store.close()

    def test_normal_run_then_duplicate_run(self):
        state, sent, after = self.run_graph()
        self.assertEqual(state["errors"], [])
        self.assertEqual(after["ledger"], 192)
        self.assertEqual(len(sent), 3)  # wind, three audiences
        self.assertEqual(state["report"]["trigger"], "daily")
        state, sent, after = self.run_graph()
        self.assertEqual((state["ledger"]["inserted"], sent, after["ledger"]), (0, [], 192))
        self.assertIsNone(state["report"])

    def test_provider_outage_is_reported_and_clears_nothing(self):
        self.run_graph()

        def down():
            raise SourceError("offline")

        state, sent, after = self.run_graph(load=down, now=NOW + pd.Timedelta(hours=1))
        self.assertEqual(state["forecast"]["status"], "unavailable")
        self.assertEqual(state["evaluation"]["all_clear"], False)
        self.assertEqual(sent, [])
        self.assertEqual({a["state"] for a in after["alerts"].values()}, {"active"})
        self.assertIn("forecast", [e["agent"] for e in state["errors"]])

    def test_missing_model_is_reported(self):
        store = Store(self.path)
        self.addCleanup(store.close)

        def none():
            raise RuntimeError("no bundle")

        state = graph.run(graph.Deps(none, lambda: (None, None), store), NOW)
        self.assertEqual(state["errors"][0]["message"], "no verified champion bundle")
        self.assertTrue(state["evaluation"]["gaps"])

    def test_remote_write_failure_keeps_rows_pending_and_alerts_still_run(self):
        def broken(store):
            raise OSError("unreachable key=secret-value")

        state, sent, after = self.run_graph(sync=broken, secrets=("secret-value",))
        self.assertEqual(after["ledger"], 192)
        self.assertTrue(sent)
        self.assertNotIn("secret-value", str(state["errors"]) + str(after["events"]))
        done = []
        self.run_graph(sync=lambda store: done.append(len(store.pending())) or {})
        self.assertEqual(done, [192])

    def test_failed_notification_is_repeated_next_run(self):
        class Broken:
            messages = []

            def send(self, *message):
                raise ConnectionError("down")

        state, _, after = self.run_graph(notifier=Broken())
        self.assertEqual(after["alerts"], {})
        _, sent, _ = self.run_graph()
        self.assertEqual(len(sent), 3)

    def test_dry_run_stores_nothing(self):
        _, sent, after = self.run_graph(write=False)
        self.assertTrue(sent)
        self.assertEqual((after["ledger"], after["alerts"], after["events"]), (0, {}, []))


if __name__ == "__main__":
    unittest.main()
