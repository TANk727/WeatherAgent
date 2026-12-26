"""Offline tests for the hourly ingestion guard. No network, no Hopsworks."""

import io
import sys
import types
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import ingest_live  # noqa: E402
from src.data import live  # noqa: E402
from src.feature_store import live_store  # noqa: E402
from tests.test_live_ingestion import (  # noqa: E402
    HAS_PANDAS, NOW, SETTINGS, FakeGroup, Providers, store_for,
)

OWM = "openweathermap.org"
# A piece of each request URL, to count which providers were called.
WEATHER, POLLUTION, AIR, AQICN = "/data/2.5/weather", "air_pollution", "air-quality", "waqi.info"


class SlotTests(unittest.TestCase):
    def test_slot_is_the_utc_clock_hour(self):
        karachi = timezone(timedelta(hours=5))
        self.assertEqual(live_store.slot_start(datetime(2026, 12, 26, 4, 59, 59, tzinfo=karachi)),
                         datetime(2026, 12, 25, 23, tzinfo=timezone.utc))

    def test_required_providers_are_what_the_collector_stores(self):
        readings = live.Collector(SETTINGS, now=NOW, transport=Providers(),
                                  sleep=lambda _: None).collect()
        self.assertEqual({r.provider for r in readings if r.row}, live_store.REQUIRED)
        self.assertNotIn("aqicn_station", live_store.REQUIRED)


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class GuardTests(unittest.TestCase):
    def setUp(self):
        self.group = FakeGroup(live.GROUP)
        self.project = SimpleNamespace(get_feature_store=lambda: store_for(self.group))
        hsfs, feature = types.ModuleType("hsfs"), types.ModuleType("hsfs.feature")
        feature.Feature = SimpleNamespace
        # Not mock.patch.dict: on exit it would also unload pandas and numpy.
        for name, module in (("hsfs", hsfs), ("hsfs.feature", feature)):
            self.addCleanup(self.restore, name, sys.modules.get(name))
            sys.modules[name] = module

    def restore(self, name, module):
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module

    def run_at(self, now, argv=(), down=(), age=timedelta(minutes=10), connect=None):
        providers = Providers(down=down, age=age)
        providers.when = now - age
        real = live.Collector
        out = io.StringIO()
        with mock.patch.object(ingest_live, "load_settings", return_value=SETTINGS), \
             mock.patch.object(ingest_live, "Collector", lambda settings: real(
                 settings, now=now, transport=providers, sleep=lambda _: None)), \
             mock.patch.object(ingest_live.connection, "connect",
                               connect or mock.Mock(return_value=self.project)), \
             redirect_stdout(out):
            code = ingest_live.main(list(argv))
        return code, providers.calls, out.getvalue()

    def count(self, calls, part):
        return sum(part in url for url in calls)

    def test_empty_slot_reads_everything_once(self):
        code, calls, _ = self.run_at(NOW)
        self.assertEqual((code, len(calls), self.group.batches), (0, 7, [6]))
        self.assertEqual(self.count(calls, AQICN), 1)

    def test_complete_slot_and_duplicate_execution_do_nothing(self):
        self.run_at(NOW)
        code, calls, output = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual((code, calls, self.group.batches), (0, [], [6]))
        self.assertIn("already ingested", output)

    def test_partial_slot_requests_only_the_missing_providers(self):
        self.run_at(NOW, down=(OWM,))
        code, calls, _ = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual((code, self.group.batches), (0, [4, 2]))
        self.assertEqual((len(calls), self.count(calls, WEATHER), self.count(calls, POLLUTION)),
                         (2, 1, 1))

    def test_provider_still_down_on_retry_is_a_warning_not_a_failure(self):
        self.run_at(NOW, down=(OWM,))
        code, calls, output = self.run_at(NOW + timedelta(minutes=30), down=(OWM,))
        self.assertEqual((code, self.group.batches), (0, [4]))
        self.assertIn("no usable readings", output)
        self.assertEqual((self.count(calls, AIR), self.count(calls, AQICN)), (0, 0))
        code, _, _ = self.run_at(NOW + timedelta(minutes=40))
        self.assertEqual((code, self.group.batches), (0, [4, 2]))

    def test_new_utc_hour_starts_a_new_slot(self):
        before = NOW.replace(minute=59, second=59)
        self.run_at(before)
        code, calls, _ = self.run_at(before + timedelta(seconds=1))
        self.assertEqual((code, len(calls), len(self.group.batches)), (0, 7, 2))

    def test_delayed_observation_counts_for_the_hour_it_was_fetched(self):
        self.run_at(NOW, age=timedelta(hours=2))
        oldest = min(r["event_time"] for r in self.group.table.values())
        self.assertLess(oldest, live_store.slot_start(NOW))
        _, calls, _ = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual(calls, [])

    def test_lookup_failure_collects_everything_without_leaking(self):
        connect = mock.Mock(side_effect=[RuntimeError("bad FAKE-hw"), self.project])
        code, calls, output = self.run_at(NOW, connect=connect)
        self.assertEqual((code, len(calls), self.group.batches), (0, 7, [6]))
        self.assertIn("hourly check failed", output)
        self.assertNotIn("FAKE-hw", output)

    def test_read_failure_never_inserts(self):
        self.run_at(NOW)
        with mock.patch.object(self.group, "filter", side_effect=RuntimeError("query down")):
            code, calls, _ = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual((code, len(calls), self.group.batches), (1, 7, [6]))

    def test_force_reads_again_without_duplicating_rows(self):
        self.run_at(NOW)
        code, calls, _ = self.run_at(NOW, argv=["--force"])
        self.assertEqual((code, len(calls), self.group.batches), (0, 7, [6]))

    def test_features_update_after_a_write_and_on_a_skipped_hour(self):
        from src.feature_store import engineered

        with mock.patch.object(engineered, "update", return_value="features ok") as update:
            self.run_at(NOW)
            code, calls, output = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual((code, calls, update.call_count), (0, [], 2))
        self.assertIn("features ok", output)

    def test_feature_failure_fails_the_run_but_keeps_raw_rows(self):
        from src.feature_store import engineered

        with mock.patch.object(engineered, "update", side_effect=RuntimeError("x FAKE-hw")):
            code, _, output = self.run_at(NOW)
        self.assertEqual((code, self.group.batches), (1, [6]))
        self.assertIn("FAIL: engineered features", output)
        self.assertNotIn("FAKE-hw", output)

    def test_exhausted_feature_job_fails_the_run_after_raw_rows_are_stored(self):
        from src.feature_store import engineered, jobs

        failure = jobs.JobFailed("g: job still failing after 2 reruns")
        with mock.patch.object(engineered, "update", side_effect=failure):
            code, _, output = self.run_at(NOW)
            again, calls, _ = self.run_at(NOW + timedelta(minutes=30))
        self.assertEqual((code, again, calls, self.group.batches), (1, 1, [], [6]))
        self.assertIn("still failing", output)

    def test_exhausted_raw_job_fails_the_run(self):
        from src.feature_store import jobs

        failure = jobs.JobFailed("g: job still failing after 2 reruns")
        with mock.patch.object(ingest_live.live_store, "write", side_effect=failure):
            code, _, output = self.run_at(NOW)
        self.assertEqual(code, 1)
        self.assertIn("FAIL: JobFailed", output)

    def test_no_full_table_reads(self):
        self.run_at(NOW)
        self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(self.group.full_reads, 0)
        self.assertTrue(self.group.filters)
        for name, since in self.group.filters:
            self.assertEqual(name, "event_time")
            self.assertGreaterEqual(since, NOW - timedelta(hours=4))


if __name__ == "__main__":
    unittest.main()
