"""Offline Hopsworks tests with a fake SDK. No network, no real key."""

import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import check_hopsworks  # noqa: E402
from src.config import Settings  # noqa: E402
from src.feature_store import connection as hw  # noqa: E402
from src.feature_store import schemas  # noqa: E402

KEY = "FAKEhopsKey.abc123"
SETTINGS = Settings(hopsworks_api_key=KEY, hopsworks_project="demo")


class FakeProject:
    name = "demo"

    def __init__(self, registry_error=None):
        self.registry_error = registry_error
        self.calls = []

    def get_feature_store(self):
        self.calls.append("feature_store")
        return object()

    def get_model_registry(self):
        self.calls.append("model_registry")
        if self.registry_error:
            raise self.registry_error
        return object()


class FakeSdk:
    def __init__(self, project=None, error=None):
        self.project = project or FakeProject()
        self.error = error
        self.login_arguments = None
        self.env_at_login = None

    def login(self, **kwargs):
        self.login_arguments = kwargs
        self.env_at_login = os.environ.get("HOPSWORKS_HOSTNAME_VERIFICATION")
        if self.error:
            raise self.error
        return self.project


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CA_BUNDLE_FILE", None)

    def test_tls_verification_is_forced_even_if_env_disables_it(self):
        os.environ["HOPSWORKS_HOSTNAME_VERIFICATION"] = "false"
        sdk = FakeSdk()
        hw.connect(SETTINGS, sdk)
        self.assertTrue(sdk.login_arguments["hostname_verification"])
        self.assertEqual(sdk.env_at_login, "true")
        self.assertIsNone(sdk.login_arguments["trust_store_path"])

    def test_ca_bundle_is_passed_as_trust_store(self):
        os.environ["CA_BUNDLE_FILE"] = "bundle.pem"
        sdk = FakeSdk()
        hw.connect(SETTINGS, sdk)
        self.assertEqual(sdk.login_arguments["trust_store_path"], "bundle.pem")

    def test_successful_diagnosis(self):
        sdk = FakeSdk()
        statuses = {c.name: c.status for c in hw.diagnose(SETTINGS, sdk)}
        self.assertEqual(
            statuses,
            {"authentication": "OK", "project_access": "OK", "feature_store": "OK",
             "model_registry": "OK", "quotas": "SKIPPED"},
        )
        self.assertEqual(sdk.project.calls, ["feature_store", "model_registry"])

    def test_missing_credentials_never_call_login(self):
        for settings in (Settings(), Settings(hopsworks_api_key=KEY)):
            sdk = FakeSdk()
            checks = hw.diagnose(settings, sdk)
            self.assertEqual(checks[0].status, "SKIPPED")
            self.assertIsNone(sdk.login_arguments)

    def test_missing_sdk_is_reported(self):
        with mock.patch.object(hw.importlib, "import_module", side_effect=ImportError):
            checks = hw.diagnose(SETTINGS)
        self.assertEqual((checks[0].status, checks[0].detail),
                         ("SKIPPED", "the hopsworks package is not installed"))

    def test_errors_never_contain_the_key(self):
        for sdk in (
            FakeSdk(error=RuntimeError(f"401 for key {KEY}")),
            FakeSdk(FakeProject(registry_error=PermissionError(f"403 {KEY}"))),
        ):
            checks = hw.diagnose(SETTINGS, sdk)
            self.assertIn("FAIL", {c.status for c in checks})
            self.assertNotIn(KEY, " ".join(c.detail for c in checks))

    def test_script_without_configuration(self):
        out = io.StringIO()
        with mock.patch.object(check_hopsworks, "load_settings", return_value=Settings()):
            with redirect_stdout(out):
                code = check_hopsworks.main()
        self.assertEqual(code, 2)
        self.assertIn("HOPSWORKS_API_KEY", out.getvalue())


class SchemaTests(unittest.TestCase):
    def test_keys_are_columns_and_names_unique(self):
        self.assertEqual(len(schemas.BY_NAME), len(schemas.GROUPS))
        for group in schemas.GROUPS:
            with self.subTest(group=group.name):
                self.assertTrue(set(group.primary_key) <= set(group.schema))
                self.assertIn("available_at", group.schema)
                self.assertEqual(group.schema["event_time"], "timestamp")

    def test_measured_and_modelled_stay_apart_and_scales_are_separate(self):
        station = schemas.BY_NAME["station_measurements"].schema
        modelled = schemas.BY_NAME["live_modelled_conditions"].schema
        self.assertNotIn("openweather_aqi_1to5", station)
        # Both AQI scales may be present, but only as separate columns.
        self.assertEqual(modelled["us_aqi"], "double")
        self.assertEqual(modelled["openweather_aqi_1to5"], "int")

    def test_deduplicate_keeps_latest_and_rejects_null_keys(self):
        group = schemas.BY_NAME["weather_reference_hourly"]
        row = {"city": "karachi", "event_time": 1, "temperature_c": 20}
        result = schemas.deduplicate([row, {**row, "temperature_c": 21}], group)
        self.assertEqual([r["temperature_c"] for r in result], [21])
        with self.assertRaises(ValueError):
            schemas.deduplicate([{"city": "karachi"}], group)

    def test_forecast_id_is_stable_and_requires_timezones(self):
        issued = datetime(2026, 1, 1, tzinfo=timezone.utc)
        target = datetime(2026, 1, 1, 5, tzinfo=timezone.utc)
        first = schemas.forecast_id("m", 1, issued, target, "us_aqi")
        self.assertEqual(first, schemas.forecast_id("m", 1, issued, target, "us_aqi"))
        self.assertNotEqual(first, schemas.forecast_id("m", 2, issued, target, "us_aqi"))
        with self.assertRaises(ValueError):
            schemas.forecast_id("m", 1, datetime(2026, 1, 1), target, "us_aqi")


if __name__ == "__main__":
    unittest.main()
