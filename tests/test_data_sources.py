"""Offline tests. Every API response here is invented test data, not real weather."""

import io
import json
import ssl
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import check_data_sources as cds  # noqa: E402
from src.config import ConfigError, Settings, load_settings, redact  # noqa: E402

KEY = "FAKEkey123+/="
TOKEN = "FAKEtoken456"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
SETTINGS = Settings(openweather_api_key=KEY, aqicn_token=TOKEN)


def reply(payload, status=200):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return lambda url, headers, timeout: (status, body)


def raising(exc):
    def transport(url, headers, timeout):
        raise exc

    return transport


CURRENT = {
    "dt": int(NOW.timestamp()),
    "main": {"temp": 25.0, "humidity": 40},
    "wind": {"speed": 3.0, "deg": 250},
}


def aqicn_payload(iso="2026-01-15T16:00:00+05:00", geo=(24.86, 67.01)):
    return {
        "status": "ok",
        "data": {
            "aqi": 100,
            "city": {"name": "Test station", "geo": list(geo)},
            "time": {"iso": iso},
            "iaqi": {"pm25": {"v": 100}},
        },
    }


def fake_api(url, headers, timeout):
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    if parts.path.endswith("/data/2.5/weather"):
        payload = CURRENT
    elif parts.path.endswith("/air_pollution/history"):
        start = int(query["start"][0])
        payload = {
            "list": [{"dt": start, "main": {"aqi": 3}, "components": {"pm2_5": 30.0}}]
        }
    elif parts.path.endswith("/onecall/timeline/1h"):
        start = int(query["start"][0])
        payload = {"data": [{"dt": start, "temp": 20.0, "humidity": 50}]}
    elif "/feed/geo" in parts.path:
        payload = aqicn_payload()
    else:
        raise AssertionError("unexpected path " + parts.path)
    return 200, json.dumps(payload).encode()


def by_name(results):
    return {r.name: r for r in results}


class SuccessTests(unittest.TestCase):
    def test_all_sources_succeed(self):
        results = by_name(
            cds.Checker(SETTINGS, fake_api, NOW).run(include_onecall=True)
        )
        self.assertEqual(results["openweather_current"].status, "OK")
        self.assertEqual(results["aqicn_live"].status, "OK")
        for days in cds.OFFSETS_DAYS:
            self.assertEqual(results[f"openweather_pollution_history_{days}d"].status, "OK")
            self.assertEqual(results[f"openweather_onecall_history_{days}d"].status, "OK")

    def test_each_offset_requests_its_own_date(self):
        starts = []

        def spy(url, headers, timeout):
            if "air_pollution/history" in url:
                starts.append(int(parse_qs(urlsplit(url).query)["start"][0]))
            return fake_api(url, headers, timeout)

        cds.Checker(SETTINGS, spy, NOW).run()
        ages = [round((NOW.timestamp() - s) / 86400) for s in starts]
        self.assertEqual(ages, [30, 365, 730])

    def test_onecall_not_called_by_default(self):
        def guard(url, headers, timeout):
            self.assertNotIn("onecall", url)
            return fake_api(url, headers, timeout)

        results = by_name(cds.Checker(SETTINGS, guard, NOW).run())
        self.assertEqual(results["openweather_onecall_history"].status, "SKIPPED")

    def test_absent_rain_is_reported_not_filled(self):
        detail = cds.Checker(SETTINGS, reply(CURRENT), NOW).current_weather().detail
        self.assertIn("not in sample: precipitation_1h", detail)

    def test_empty_history_is_no_data(self):
        result = cds.Checker(SETTINGS, reply({"list": []}), NOW).pollution_history(30)
        self.assertEqual(result.status, "NO_DATA")

    def test_stale_station_is_not_ok(self):
        payload = aqicn_payload(iso="2025-03-04T16:00:00+05:00")
        result = cds.Checker(SETTINGS, reply(payload), NOW).aqicn_live()
        self.assertEqual(result.status, "NO_DATA")
        self.assertIn("STALE", result.detail)

    def test_distant_station_is_not_ok(self):
        payload = aqicn_payload(geo=(31.5, 74.3))
        result = cds.Checker(SETTINGS, reply(payload), NOW).aqicn_live()
        self.assertEqual(result.status, "NO_DATA")
        self.assertIn("km away", result.detail)

    def test_openaq_uses_header_and_checks_each_offset(self):
        def api(url, headers, timeout):
            self.assertEqual(headers["X-API-Key"], "FAKEaq")
            self.assertNotIn("FAKEaq", url)
            if "/locations?" in url:
                location = {
                    "name": "Test",
                    "datetimeFirst": {"utc": "2025-01-01T00:00:00Z"},
                    "datetimeLast": {"utc": "2026-01-14T00:00:00Z"},
                    "sensors": [{"id": 1, "parameter": {"name": "pm25"}}],
                }
                return 200, json.dumps({"results": [location]}).encode()
            return 200, b'{"results": [{"value": 1}]}'

        settings = Settings(openaq_api_key="FAKEaq")
        results = by_name(cds.Checker(settings, api, NOW).openaq())
        self.assertEqual(results["openaq_pm25_30d"].status, "OK")
        self.assertEqual(results["openaq_pm25_365d"].status, "OK")
        self.assertEqual(results["openaq_pm25_730d"].status, "NO_DATA")


def open_meteo_reply(source, value=1.0, unit_override=None, latitude=24.9):
    units = dict(cds.OPEN_METEO[source][1])
    if unit_override:
        units.update(unit_override)
    hourly = {"time": ["2025-12-15T07:00"], **{name: [value] for name in units}}
    return reply(
        {"latitude": latitude, "longitude": 67.0, "hourly": hourly, "hourly_units": units}
    )


class SupplementaryTests(unittest.TestCase):
    def check(self, transport, source="cams_air_quality"):
        return cds.Checker(SETTINGS, transport, NOW).open_meteo(source, "2025-12-15")

    def test_open_meteo_success_for_every_source(self):
        for source in cds.OPEN_METEO:
            with self.subTest(source=source):
                result = self.check(open_meteo_reply(source), source)
                self.assertEqual(result.status, "OK")

    def test_all_null_is_no_data(self):
        transport = open_meteo_reply("cams_air_quality", value=None)
        self.assertEqual(self.check(transport).status, "NO_DATA")

    def test_wrong_unit_rejected(self):
        transport = open_meteo_reply(
            "era5_reanalysis", unit_override={"wind_speed_10m": "km/h"}
        )
        with self.assertRaises(cds.ResponseFormatError):
            self.check(transport, "era5_reanalysis")

    def test_distant_grid_cell_rejected(self):
        transport = open_meteo_reply("cams_air_quality", latitude=31.5)
        self.assertEqual(self.check(transport).status, "FAIL")

    def test_each_station_is_requested_and_stale_ones_rejected(self):
        paths = []

        def transport(url, headers, timeout):
            paths.append(urlsplit(url).path)
            if "/feed/" not in url:
                return 200, b"{}"
            stale = "A545356" in url
            iso = "2026-01-10T00:00:00Z" if stale else "2026-01-15T11:00:00Z"
            return 200, json.dumps(aqicn_payload(iso=iso)).encode()

        results = by_name(cds.Checker(SETTINGS, transport, NOW).supplementary())
        for station in cds.KARACHI_STATIONS.values():
            self.assertIn(f"/feed/{station}/", paths)
        self.assertEqual(results["aqicn_urban_unit"].status, "NO_DATA")
        self.assertEqual(results["aqicn_university_of_karachi"].status, "OK")

    def test_ca_bundle_keeps_verification_on(self):
        with mock.patch.dict("os.environ", {"CA_BUNDLE_FILE": ""}):
            context = cds.tls_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)


class ErrorTests(unittest.TestCase):
    def fetch(self, transport):
        return cds.fetch_json(
            "https://example.test/x",
            {"appid": KEY},
            secrets=(KEY,),
            transport=transport,
        )

    def test_invalid_credentials(self):
        with self.assertRaises(cds.AuthError):
            self.fetch(reply({"message": "Invalid API key"}, 401))

    def test_aqicn_invalid_token_with_http_200(self):
        checker = cds.Checker(
            SETTINGS, reply({"status": "error", "data": "Invalid key"}), NOW
        )
        with self.assertRaises(cds.AuthError):
            checker.aqicn_live()

    def test_aqicn_over_quota_with_http_200(self):
        checker = cds.Checker(
            SETTINGS, reply({"status": "error", "message": "Over quota"}), NOW
        )
        with self.assertRaises(cds.RateLimitError):
            checker.aqicn_live()

    def test_rate_limit(self):
        with self.assertRaises(cds.RateLimitError):
            self.fetch(reply({"message": "slow down"}, 429))

    def test_timeouts(self):
        for exc in (TimeoutError(), urllib.error.URLError(TimeoutError())):
            with self.subTest(exc=exc), self.assertRaises(cds.ApiTimeout):
                self.fetch(raising(exc))

    def test_server_error(self):
        with self.assertRaises(cds.HttpError):
            self.fetch(reply(b"<html>bad gateway</html>", 502))

    def test_invalid_format(self):
        with self.assertRaises(cds.ResponseFormatError):
            self.fetch(reply(b"<html>not json</html>"))

    def test_wrong_json_shape(self):
        with self.assertRaises(cds.ResponseFormatError):
            cds.Checker(SETTINGS, reply({"list": "oops"}), NOW).pollution_history(30)

    def test_missing_fields(self):
        for payload in ({}, [], {"main": {"temp": 1}}):
            with self.subTest(payload=payload), self.assertRaises(cds.MissingFieldError):
                cds.Checker(SETTINGS, reply(payload), NOW).current_weather()

    def test_failures_become_results_and_run_continues(self):
        results = cds.Checker(SETTINGS, reply({}, 429), NOW).run()
        failed = [r for r in results if r.status == "FAIL"]
        self.assertEqual(len(failed), 5)  # current, 3 pollution, AQICN


class CredentialTests(unittest.TestCase):
    def test_missing_credentials_send_nothing(self):
        def forbidden(url, headers, timeout):
            raise AssertionError("no request expected")

        results = cds.Checker(Settings(), forbidden, NOW).run(include_onecall=True)
        self.assertEqual({r.status for r in results}, {"SKIPPED"})

    def test_missing_credentials_show_instructions(self):
        out = io.StringIO()
        with mock.patch.object(cds, "load_settings", return_value=Settings()):
            with redirect_stdout(out):
                code = cds.main([])
        self.assertEqual(code, 2)
        self.assertIn(".env.example", out.getvalue())

    def test_secrets_not_in_repr(self):
        self.assertNotIn(KEY, repr(SETTINGS))
        self.assertNotIn(TOKEN, repr(SETTINGS))

    def test_redacts_raw_encoded_and_query_forms(self):
        text = f"{KEY} FAKEkey123%2B%2F%3D https://x/?appid=other&token=abc"
        cleaned = redact(text, (KEY,))
        for leaked in (KEY, "FAKEkey123%2B", "other", "abc"):
            self.assertNotIn(leaked, cleaned)

    def test_provider_echoing_key_is_redacted(self):
        results = cds.Checker(
            SETTINGS, reply({"message": f"bad key {KEY} {TOKEN}"}, 401), NOW
        ).run()
        text = " ".join(r.detail for r in results)
        self.assertNotIn(KEY, text)
        self.assertNotIn(TOKEN, text)

    def test_exceptions_carrying_urls_are_not_leaked(self):
        url = f"https://x/?appid={KEY}"
        for exc in (urllib.error.URLError(url), ValueError(url), OSError(url)):
            results = cds.Checker(SETTINGS, raising(exc), NOW).run()
            self.assertNotIn(KEY, " ".join(r.detail for r in results))


class ConfigTests(unittest.TestCase):
    def test_defaults_are_karachi(self):
        settings = load_settings(env={}, env_file=None)
        self.assertEqual((settings.city_lat, settings.city_lon), (24.8607, 67.0011))
        self.assertIsNone(settings.openweather_api_key)

    def test_env_file_and_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                'AQICN_TOKEN="from-file"\nCITY_LAT=10 # note\nGROQ_API_KEY=\n',
                encoding="utf-8-sig",
            )
            settings = load_settings(env={"CITY_LON": "20"}, env_file=path)
            self.assertEqual(settings.aqicn_token, "from-file")
            self.assertEqual((settings.city_lat, settings.city_lon), (10.0, 20.0))
            self.assertIsNone(settings.groq_api_key)
            override = load_settings(env={"AQICN_TOKEN": "from-env"}, env_file=path)
            self.assertEqual(override.aqicn_token, "from-env")

    def test_bad_coordinates(self):
        for bad in ("north", "200"):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                load_settings(env={"CITY_LAT": bad}, env_file=None)


if __name__ == "__main__":
    unittest.main()
