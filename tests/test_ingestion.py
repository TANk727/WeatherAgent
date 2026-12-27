"""Offline tests for the historical upload. A fake store stands in for Hopsworks."""

import importlib.util
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.feature_store import ingestion as ing  # noqa: E402
from src.feature_store import weather_reference as wr  # noqa: E402

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
HAS_PANDAS = importlib.util.find_spec("pandas") is not None
DATA = ing.AIR_QUALITY


def write_csv(folder, hours=48, blank_at=None):
    path = Path(folder) / "cams.csv"
    lines = ["time_utc," + ",".join(DATA.measures) + ",source,data_type"]
    for i in range(hours):
        when = (START + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        values = ["0" if (n == "ozone" and i == 3) else "10" for n in DATA.measures]
        if i == blank_at:
            values[0] = ""
        lines.append(f"{when},{','.join(values)},cams_air_quality,modelled")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class Records:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self, _):
        return [dict(r) for r in self.rows]


class FakeGroup:
    """Upserts by (city, event_time), like the Hudi table."""

    def __init__(self, fail_first=0, stores_before_failing=False):
        self.table, self.jobs, self.inserted = {}, [], []
        self.fail_first, self.stores_before_failing = fail_first, stores_before_failing
        self.name, self.version, self.online_enabled = DATA.spec.name, 1, False
        self.primary_key = list(DATA.spec.primary_key)
        self.features = [SimpleNamespace(name=n, type=t) for n, t in DATA.spec.schema.items()]
        self.materialization_job = SimpleNamespace(get_executions=lambda: self.jobs)

    def insert(self, frame, operation, wait, write_options):
        assert operation == "upsert" and wait
        config = write_options["kafka_producer_config"]
        assert config["ssl.endpoint.identification.algorithm"] == "https"
        failing = self.fail_first > 0
        self.fail_first -= 1
        if not failing or self.stores_before_failing:
            rows = frame.to_dict("records")
            self.inserted.append(len(rows))
            for row in rows:
                self.table[(row["city"], row["event_time"])] = row
            self.jobs.append(SimpleNamespace(
                state="FINISHED", final_status="SUCCEEDED",
                submission_time="2026-12-27T00:00:00.000Z"))
        if failing:
            raise TimeoutError("lost connection")

    def read(self):
        return Records(self.table.values())


class FakeStore:
    def __init__(self, group, exists=False):
        self.group, self.exists, self.created = group, exists, 0

    def get_feature_groups(self):
        return [self.group] if self.exists or self.group.table else []

    def get_feature_group(self, name, version):
        return self.group

    def create_feature_group(self, **kwargs):
        self.created += 1
        return self.group


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.rows = ing.load_rows(DATA, write_csv(self.folder), DATA.units, START)

    def run_ingest(self, store):
        return ing.ingest(DATA, store, SimpleNamespace, self.rows,
                          sleep=lambda _: None, log=lambda _: None)


class LoadTests(Base):
    def test_cams_rows_are_modelled_estimated_and_zeros_kept(self):
        row = self.rows[3]
        self.assertEqual(row["o3_ugm3"], 0.0)
        self.assertTrue(row["available_at_estimated"])
        self.assertEqual(row["available_at"] - row["event_time"], timedelta(hours=24))
        self.assertEqual(row["data_type"], "modelled")
        self.assertEqual(set(DATA.descriptions), set(DATA.spec.schema))

    def test_missing_values_and_wrong_units_are_rejected(self):
        with self.assertRaises(wr.SchemaError):
            ing.load_rows(DATA, write_csv(self.folder, blank_at=2), DATA.units, START)
        with self.assertRaises(wr.SchemaError):
            ing.load_rows(DATA, write_csv(self.folder), {**DATA.units, "pm10": "ppm"}, START)

    def test_plan_skips_stored_rows_and_refuses_conflicts(self):
        later = [{**r, "ingested_at": START + timedelta(days=1)} for r in self.rows[:10]]
        self.assertEqual(ing.plan(DATA, self.rows, later), self.rows[10:])
        for remote in ([{**self.rows[0], "us_aqi": 11.0}], [self.rows[0]] * 2,
                       [{**self.rows[0], "event_time": START - timedelta(hours=1)}]):
            with self.assertRaises(ing.IngestionError):
                ing.plan(DATA, self.rows, remote)


@unittest.skipUnless(HAS_PANDAS, "pandas not installed")
class IngestTests(Base):
    def test_first_run_uploads_once_and_second_run_uploads_nothing(self):
        group = FakeGroup()
        store = FakeStore(group)
        first = self.run_ingest(store)
        self.assertEqual((first["uploaded"], first["inserts"], len(first["remote"])), (48, 1, 48))
        second = self.run_ingest(store)
        self.assertEqual((second["inserts"], group.inserted), (0, [48]))

    def test_resume_uploads_only_missing_and_preserves_stored_rows(self):
        group = FakeGroup()
        early = START - timedelta(days=1)
        ing.insert(group, DATA, [{**r, "ingested_at": early} for r in self.rows[:24]])
        result = self.run_ingest(FakeStore(group, exists=True))
        self.assertEqual(group.inserted, [24, 24])
        self.assertEqual(result["already_stored"], 24)
        self.assertEqual(group.table[("karachi", START)]["ingested_at"], early)

    def test_retry_after_failure(self):
        group = FakeGroup(fail_first=1)
        self.assertEqual(len(self.run_ingest(FakeStore(group))["remote"]), 48)
        self.assertEqual(group.inserted, [48])

    def test_no_repeat_when_failed_call_had_stored_the_rows(self):
        group = FakeGroup(fail_first=1, stores_before_failing=True)
        self.run_ingest(FakeStore(group))
        self.assertEqual(group.inserted, [48])

    def test_gives_up_after_limited_attempts(self):
        group = FakeGroup(fail_first=99)
        with self.assertRaises(ing.IngestionError):
            self.run_ingest(FakeStore(group))
        self.assertEqual(group.fail_first, 97)

    def test_read_error_is_not_treated_as_empty(self):
        group = FakeGroup()
        ing.insert(group, DATA, self.rows[:1])
        group.read = lambda: (_ for _ in ()).throw(ConnectionError("down"))
        with self.assertRaises(ConnectionError):
            self.run_ingest(FakeStore(group, exists=True))
        self.assertEqual(group.inserted, [1])


if __name__ == "__main__":
    unittest.main()
