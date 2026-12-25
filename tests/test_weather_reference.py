"""Offline tests for the weather reference write path. No network."""

import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import verify_hopsworks_write as script  # noqa: E402
from src.config import Settings  # noqa: E402
from src.feature_store import weather_reference as wr  # noqa: E402
from src.feature_store.connection import HopsworksError  # noqa: E402

START = datetime(2025, 6, 28, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)
HAS_PANDAS = importlib.util.find_spec("pandas") is not None


def write_csv(folder, hours=30, blank_at=None):
    path = Path(folder) / "era5.csv"
    lines = ["time_utc," + ",".join(wr.MEASURES) + ",source,data_type"]
    for i in range(hours):
        time = (START + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        temperature = "" if i == blank_at else f"{20 + i / 10}"
        lines.append(f"{time},{temperature},70,0.5,3.2,250,era5_weather,reanalysis")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class RowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.rows = wr.build_rows(write_csv(self.folder), START, 24, NOW)

    def test_built_rows_match_schema_and_types(self):
        wr.validate_rows(self.rows, 24)
        row = self.rows[0]
        self.assertEqual(set(row), set(wr.GROUP.schema))
        self.assertIs(type(row["relative_humidity_pct"]), float)
        self.assertEqual(row["city"], "karachi")
        self.assertEqual(row["available_at"] - row["event_time"], timedelta(days=6))

    def test_missing_values_and_hours_are_rejected_not_filled(self):
        with self.assertRaises(wr.SchemaError):
            wr.build_rows(write_csv(self.folder, blank_at=3), START, 24, NOW)
        with self.assertRaises(wr.SchemaError):
            wr.build_rows(write_csv(self.folder, hours=10), START, 24, NOW)

    def test_invalid_rows_are_rejected(self):
        naive = self.rows[0]["event_time"].replace(tzinfo=None)
        for change in (
            {"temperature_c": 20},
            {"temperature_c": float("nan")},
            {"relative_humidity_pct": 120.0},
            {"event_time": naive},
            {"data_type": "measured"},
            {"extra": 1},
        ):
            with self.subTest(change=change), self.assertRaises(wr.SchemaError):
                wr.validate_rows([{**self.rows[0], **change}], 1)

    def test_duplicates_and_gaps_are_rejected(self):
        with self.assertRaises(wr.SchemaError):
            wr.validate_rows([self.rows[0], self.rows[0]], 2)
        with self.assertRaises(wr.SchemaError):
            wr.validate_rows([self.rows[0], self.rows[2]], 2)

    def test_wrong_units_are_rejected(self):
        wr.check_units(dict(wr.EXPECTED_UNITS))
        with self.assertRaises(wr.SchemaError):
            wr.check_units({**wr.EXPECTED_UNITS, "wind_speed_10m": "km/h"})

    def test_compare_accepts_naive_utc_and_reports_changes(self):
        stored = [{**r, "event_time": r["event_time"].replace(tzinfo=None)} for r in self.rows]
        self.assertEqual(wr.compare(self.rows, stored), [])
        stored[0]["temperature_c"] += 0.1
        self.assertEqual(len(wr.compare(self.rows, stored)), 1)
        self.assertTrue(wr.compare(self.rows, stored + [stored[1]]))

    @unittest.skipUnless(HAS_PANDAS, "pandas not installed")
    def test_insert_is_an_upsert_with_hostname_checking(self):
        group = mock.Mock()
        wr.insert_rows(group, self.rows)
        frame = group.insert.call_args.args[0]
        kwargs = group.insert.call_args.kwargs
        self.assertEqual((len(frame), kwargs["operation"], kwargs["wait"]), (24, "upsert", True))
        config = kwargs["write_options"]["kafka_producer_config"]
        self.assertEqual(config["ssl.endpoint.identification.algorithm"], "https")
        self.assertTrue(config["enable.ssl.certificate.verification"])
        self.assertEqual(str(frame["event_time"].dtype), "datetime64[us, UTC]")
        self.assertEqual(str(frame["temperature_c"].dtype), "float64")


def existing_group(**changes):
    values = {
        "name": wr.GROUP.name, "version": 1, "online_enabled": False,
        "primary_key": list(wr.GROUP.primary_key),
        "features": [SimpleNamespace(name=n, type=t) for n, t in wr.GROUP.schema.items()],
    }
    return SimpleNamespace(**{**values, **changes})


class GroupTests(unittest.TestCase):
    def test_existing_group_is_reused_not_recreated(self):
        store = mock.Mock()
        store.get_feature_groups.return_value = [existing_group(features=[], primary_key=[])]
        store.get_feature_group.return_value = existing_group()
        _, existed = wr.get_or_create_group(store, SimpleNamespace)
        self.assertTrue(existed)
        store.create_feature_group.assert_not_called()

    def test_different_existing_group_is_left_alone(self):
        for group in (existing_group(features=[]), existing_group(online_enabled=True)):
            store = mock.Mock()
            store.get_feature_groups.return_value = [existing_group(features=[])]
            store.get_feature_group.return_value = group
            with self.assertRaises(wr.SchemaError):
                wr.get_or_create_group(store, SimpleNamespace)
            store.create_feature_group.assert_not_called()

    def test_new_group_is_offline_hudi(self):
        store = mock.Mock()
        store.get_feature_groups.return_value = []
        wr.get_or_create_group(store, SimpleNamespace)
        kwargs = store.create_feature_group.call_args.kwargs
        self.assertEqual(
            (kwargs["name"], kwargs["version"], kwargs["online_enabled"], kwargs["time_travel_format"]),
            ("weather_reference_hourly", 1, False, "HUDI"),
        )

    def test_listing_failure_does_not_create(self):
        store = mock.Mock()
        store.get_feature_groups.side_effect = ConnectionError("down")
        with self.assertRaises(ConnectionError):
            wr.get_or_create_group(store, SimpleNamespace)
        store.create_feature_group.assert_not_called()


class ScriptFailureTests(unittest.TestCase):
    def run_script(self, argv, **patches):
        out = io.StringIO()
        rows = [{"event_time": START}] * 24
        with mock.patch.object(sys, "argv", ["x", *argv]), \
             mock.patch.object(script.wr, "check_units"), \
             mock.patch.object(script.wr, "build_rows", return_value=rows), \
             mock.patch.object(script.wr, "validate_rows"), \
             mock.patch.object(script.Path, "read_text", return_value='{"units": {}}'), \
             mock.patch.object(script, "load_settings",
                               return_value=Settings(hopsworks_api_key="FAKE-key-123")), \
             mock.patch.object(script, "connect", **patches) as connect, \
             redirect_stdout(out):
            code = script.main()
        return code, out.getvalue(), connect

    def test_default_run_stays_offline(self):
        code, _, connect = self.run_script([])
        self.assertEqual(code, 0)
        connect.assert_not_called()

    def test_connection_failure_exits_1_without_leaking(self):
        for error in (HopsworksError("login refused"), TimeoutError("FAKE-key-123 timed out")):
            code, output, _ = self.run_script(["--write"], side_effect=error)
            self.assertEqual(code, 1)
            self.assertIn("FAIL", output)
            self.assertNotIn("FAKE-key-123", output)


if __name__ == "__main__":
    unittest.main()
