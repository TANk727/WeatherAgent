"""Inference follows the approved champion and falls back to verified files only."""

import unittest
from unittest import mock

try:
    from src.forecasting import champion, inference, registry
    from src.training import promotion
    from tests.test_training import PublishTests
except ImportError:  # training libraries are not installed
    promotion = None


@unittest.skipIf(promotion is None, "training libraries not installed")
class ResolveTests(unittest.TestCase):
    def setUp(self):
        PublishTests.setUp(self)
        self.pins = {registry.CHAMPION_NAME: {"version": 1, "fingerprint": "none", "files": {
            "temperature_c.joblib": inference.digest(self.champion / "temperature_c.bin")}}}
        # A "bundle" here is its folder; real loading is tested elsewhere.
        patch = mock.patch.object(inference.Bundle, "load", classmethod(lambda cls, f: f))
        patch.start()
        self.addCleanup(patch.stop)

    bundle = PublishTests.bundle
    publish = PublishTests.publish

    def resolve(self, connect):
        return champion.resolve(connect, self.pins, self.tmp / "cache", self.tmp / "local")

    def test_follows_the_manifest_then_falls_back_to_what_was_verified(self):
        self.publish(lambda folder: None)
        folder, origin = self.resolve(lambda: self.remote)
        self.assertEqual((origin["source"], origin["manifest_version"]), ("registry", 1))
        self.assertEqual((folder / "temperature_c.joblib").read_text(encoding="utf-8"), "new")

        def down():
            raise ConnectionError("no network")

        again, origin = self.resolve(down)
        self.assertEqual((again, origin["source"]), (folder, "cache"))

    def test_a_tampered_cache_is_not_used(self):
        self.publish(lambda folder: None)
        folder, _ = self.resolve(lambda: self.remote)
        (folder / "temperature_c.joblib").write_text("tampered", encoding="utf-8")
        with self.assertRaises(champion.NoChampion):
            self.resolve(None)

    def test_local_bundle_only_if_it_matches_the_committed_pin(self):
        local = self.tmp / "local"
        (local / "v").mkdir(parents=True)
        (local / "LATEST").write_text("v", encoding="utf-8")
        (local / "v" / "temperature_c.joblib").write_text("old", encoding="utf-8")
        self.assertEqual(self.resolve(None)[1]["source"], "local pinned bundle")
        (local / "v" / "temperature_c.joblib").write_text("other", encoding="utf-8")
        with self.assertRaises(champion.NoChampion):
            self.resolve(None)
