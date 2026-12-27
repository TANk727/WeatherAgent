"""Offline tests for the engineered feature groups. No network, no Hopsworks."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HAS_PANDAS = importlib.util.find_spec("pandas") is not None
if HAS_PANDAS:
    import numpy as np
    import pandas as pd

    from src.feature_store import engineered
    from src.forecasting import dataset, features
    from tests.test_features import index, raw_cams, raw_forecast


class Condition:
    def __init__(self, test):
        self.test = test

    def __and__(self, other):
        return Condition(lambda frame: self.test(frame) & other.test(frame))


class Column:
    def __init__(self, name):
        self.name = name

    def __ge__(self, value):
        return Condition(lambda frame: frame[self.name] >= value)

    def __le__(self, value):
        return Condition(lambda frame: frame[self.name] <= value)


class Query:
    def __init__(self, table, columns=None):
        self.table, self.columns = table, columns

    def filter(self, condition):
        return Query(self.table[condition.test(self.table)], self.columns)

    def read(self):
        frame = self.table[self.columns] if self.columns else self.table.copy()
        for name in frame.columns:  # like the query service: UTC without a zone
            if isinstance(frame[name].dtype, pd.DatetimeTZDtype):
                frame = frame.assign(**{name: frame[name].dt.tz_localize(None)})
        return frame.reset_index(drop=True)


class Group:
    def __init__(self, spec, features_):
        self.name, self.version, self.online_enabled = spec.name, spec.version, False
        self.primary_key, self.features, self.spec = list(spec.primary_key), features_, spec
        self.table, self.jobs, self.batches = None, [], []
        self.materialization_job = SimpleNamespace(get_executions=lambda: self.jobs)

    def insert(self, frame, operation, wait, write_options):
        assert write_options["kafka_producer_config"]["ssl.endpoint.identification.algorithm"] == "https"
        self.batches.append(len(frame))
        joined = frame if self.table is None else pd.concat([self.table, frame])
        keys = engineered._keys(self.spec)
        self.table = joined.drop_duplicates(keys, keep="last").reset_index(drop=True)
        self.jobs.append(SimpleNamespace(
            state="FINISHED", final_status="SUCCEEDED",
            submission_time="2026-12-27T00:00:00.000Z"))

    def get_feature(self, name):
        return Column(name)

    def select(self, columns):
        return Query(self.table, list(columns))

    def select_all(self):
        return Query(self.table)


class Store:
    def __init__(self):
        self.groups = {}

    def get_feature_groups(self):
        return [g for g in self.groups.values() if g.table is not None]

    def get_feature_group(self, name, version):
        return self.groups[name]

    def create_feature_group(self, **kwargs):
        spec = next(s for s in engineered.specs() if s.name == kwargs["name"])
        assert not kwargs["online_enabled"]
        self.groups[spec.name] = Group(spec, kwargs["features"])
        return self.groups[spec.name]


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class EngineeredTests(unittest.TestCase):
    def setUp(self):
        self.weather = dataset.weather_inputs(raw_forecast())
        self.air = dataset.air_inputs(raw_cams())
        self.store = Store()
        self.now = index()[500] + pd.Timedelta(minutes=17)
        self.loads = 0

    def frames(self, start=400, hours=3):
        times = index()[start:start + hours]
        return engineered.to_frames(
            features.issue_features(self.weather, self.air, times),
            features.horizon_features(self.weather, times), index()[600])

    def put(self, frames):
        return [engineered.write(self.store, SimpleNamespace, spec, frame, sleep=lambda _: None)
                for spec, frame in zip(engineered.specs(), frames)]

    def load(self, lat, lon, past_days):
        self.loads += 1
        return self.weather, self.air

    def update(self, **kwargs):
        return engineered.update(self.store, SimpleNamespace, 24.86, 67.0, now=self.now,
                                 load=self.load, sleep=lambda _: None, **kwargs)

    def table(self, number):
        return self.store.groups[engineered.specs()[number].name].table

    def test_groups_hold_inputs_only_at_their_own_grain(self):
        issue, horizon = engineered.specs()
        self.assertEqual((len(issue.columns) - 2, len(horizon.columns) - 4), (446, 15))
        self.assertFalse(set(issue.columns) & set(horizon.columns) - {"city", "feature_set"})
        for spec in (issue, horizon):
            self.assertFalse([c for c in spec.schema if c.startswith("target_")
                              and c != "target_time"])
            self.assertTrue(all(c == c.lower() and len(c) <= 63 for c in spec.schema))

    def test_rows_are_point_in_time_and_typed(self):
        issue, horizon = self.frames()
        self.assertEqual((len(issue), len(horizon)), (3, 72))
        for frame in (issue, horizon):
            self.assertTrue((frame["available_at"] == frame["event_time"]).all())
        self.assertEqual(str(horizon["horizon_h"].dtype), "int32")
        self.assertEqual(str(issue["wx_temperature_c_lag_1h"].dtype), "float32")

    def test_write_verifies_and_never_duplicates(self):
        frames = self.frames()
        first, second = self.put(frames), self.put(frames)
        self.assertEqual([(r["inserted"], r["problems"]) for r in first], [(3, []), (72, [])])
        self.assertEqual([(r["inserted"], r["already_stored"]) for r in second], [(0, 3), (0, 72)])
        self.assertEqual([g.batches for g in self.store.groups.values()], [[3], [72]])

    def test_half_written_batch_is_completed_without_duplicates(self):
        frames = self.frames()
        self.put(frames[:1])  # the run died after the issue group
        second = self.put(frames)
        self.assertEqual([r["inserted"] for r in second], [0, 72])
        self.assertEqual([g.batches for g in self.store.groups.values()], [[3], [72]])

    def test_a_failed_group_does_not_stop_the_other_and_is_reported(self):
        self.put(self.frames(start=460, hours=1))
        real = engineered.write

        def failing(store, feature_class, spec, frame, sleep):
            result = real(store, feature_class, spec, frame, sleep)
            if spec.name == "engineered_issue_features":
                raise RuntimeError("Could not read data")
            return result

        with mock.patch.object(engineered, "write", failing):
            with self.assertRaisesRegex(engineered.FeatureError, "not verified"):
                self.update()
        self.assertEqual(len(self.table(1)), 168 * 24)

    def test_rows_missing_after_an_insert_are_an_error(self):
        self.put(self.frames(start=460, hours=1))
        horizon = self.store.groups[engineered.specs()[1].name]
        real = horizon.insert

        def lossy(frame, **kwargs):
            real(frame[frame["horizon_h"] < 24], **kwargs)

        with mock.patch.object(horizon, "insert", lossy):
            with self.assertRaises(engineered.FeatureError):
                self.update()

    def test_a_passing_read_error_is_retried(self):
        self.put(self.frames(start=460, hours=1))
        real, calls = Query.read, []

        def flaky(query):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("Could not read data")
            return real(query)

        with mock.patch.object(Query, "read", flaky):
            self.assertIn("horizon rows added", self.update())

    def test_differences_are_reported(self):
        frames = self.frames()
        self.put(frames)
        changed = frames[0].copy()
        changed.loc[0, "wx_temperature_c_lag_1h"] += 1
        spec = engineered.specs()[0]
        self.assertEqual(engineered.differences(changed, self.table(0), spec),
                         ["wx_temperature_c_lag_1h: 1 values differ"])

    def test_update_does_nothing_until_history_exists(self):
        self.assertIn("not created", self.update())
        self.assertEqual((self.loads, self.store.groups), (0, {}))

    def test_update_fills_missing_hours_once(self):
        self.put(self.frames(start=460, hours=1))
        self.assertIn("167 issue rows, 4008 horizon rows", self.update())
        self.assertIn("up to date", self.update())
        self.assertEqual((self.loads, len(self.table(0)), len(self.table(1))), (1, 168, 4032))

    def test_uploads_wait_for_a_full_day_and_keep_every_hour(self):
        start = 500 - engineered.LOOKBACK_HOURS + 1
        self.put(self.frames(start=start, hours=engineered.LOOKBACK_HOURS - 23))
        self.assertIn("23 hours pending", self.update())
        self.assertEqual(self.loads, 0)
        self.now += pd.Timedelta(hours=1)
        self.assertIn("24 issue rows, 576 horizon rows", self.update())
        stored = self.table(1).groupby("event_time")["horizon_h"].nunique()
        self.assertTrue((stored == 24).all())
        hours = pd.DatetimeIndex(sorted(self.table(0)["event_time"]))
        self.assertTrue((hours[1:] - hours[:-1] == pd.Timedelta(hours=1)).all())

    def test_hourly_runs_on_fresh_runners_lose_no_hour_or_horizon(self):
        start = 400 - engineered.LOOKBACK_HOURS + 1
        self.put(self.frames(start=start, hours=engineered.LOOKBACK_HOURS))
        for hour in range(401, 450):
            if 420 <= hour < 424:
                continue  # skipped schedules
            self.now = index()[hour] + pd.Timedelta(minutes=17)
            self.update()  # each call starts from the store and the archives only
        issue, horizon = self.table(0), self.table(1)
        added = issue[issue["event_time"] > index()[400]]
        self.assertEqual(list(sorted(added["event_time"])), list(index()[401:449]))
        counts = horizon.groupby("event_time")["horizon_h"].apply(lambda h: sorted(h))
        self.assertTrue(all(h == list(features.HORIZONS) for h in counts))
        self.assertEqual(self.loads, 2)

    def test_update_equals_the_history_build(self):
        self.put(self.frames(start=460, hours=1))
        self.update()
        spec = engineered.specs()[0]
        sent = self.frames(start=500, hours=1)[0]
        stored = engineered._utc(Query(self.table(0)).read())
        self.assertEqual(engineered.differences(sent, stored, spec, ignore=("ingested_at",)), [])

    def test_hours_without_current_inputs_are_left_for_later(self):
        self.put(self.frames(start=460, hours=1))
        self.air.loc[index()[500 - 24]] = np.nan
        self.assertIn("1 hours skipped", self.update())
        self.assertNotIn(index()[500], set(self.table(0)["event_time"]))

    def test_a_partial_hour_is_completed(self):
        issue, horizon = self.frames(start=500, hours=1)
        self.put((issue, horizon.iloc[:5]))
        hours = engineered.missing_hours(self.store, index()[500], index()[500], lambda _: None)
        self.assertEqual(list(hours), [index()[500]])
        self.update(since=index()[500], min_hours=1)
        self.assertEqual((len(self.table(0)), len(self.table(1))), (1, 24))


if __name__ == "__main__":
    unittest.main()
