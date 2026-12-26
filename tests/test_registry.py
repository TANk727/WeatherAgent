"""Model registry packaging, registration and loading, with a fake registry."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    from src.forecasting import registry
except ImportError:  # training libraries are not installed
    registry = None


class FakeRegistry:
    """Just enough of the SDK: versions per name, files copied on save."""

    def __init__(self, root: Path):
        self.root, self.models, self.saves = root, {}, []
        self.python = SimpleNamespace(create_model=self._create)

    def _create(self, name, version, description):
        model = SimpleNamespace(version=version, description=description)

        def save(path, keep_original_files):
            shutil.copytree(path, self.root / name / str(version))
            self.models.setdefault(name, []).append(model)
            self.saves.append((name, version, keep_original_files))

        def download(local_path):
            shutil.copytree(self.root / name / str(version), local_path, dirs_exist_ok=True)

        model.save, model.download = save, download
        return model

    def get_models(self, name):
        return list(self.models.get(name, []))

    def get_model(self, name, version):
        return next((m for m in self.get_models(name) if m.version == version), None)


@unittest.skipIf(registry is None, "training libraries not installed")
class RegistryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.remote = FakeRegistry(self.tmp / "remote")

    def package(self, name: str, text: str = "weights") -> dict:
        source = self.tmp / f"{name}_source" / "model.bin"
        source.parent.mkdir()
        source.write_text(text, encoding="utf-8")
        return registry._write(self.tmp / name, [source],
                               {"kind": "test", "training_cutoff": "2026-01-01"})

    def register(self, folder: str):
        return registry.register(self.remote, "m", self.tmp / folder)

    def test_unchanged_files_are_registered_once(self):
        self.package("first")
        self.package("again")  # a second packaging of the same bytes
        self.assertEqual(self.register("first"), (1, True))
        self.assertEqual(self.register("again"), (1, False))
        self.assertEqual(self.remote.saves, [("m", 1, True)])

    def test_changed_files_get_the_next_explicit_version(self):
        self.package("first")
        self.package("second", "other weights")
        self.register("first")
        self.assertEqual(self.register("second"), (2, True))
        self.assertEqual(self.register("first"), (1, False))

    def test_download_is_checked_against_the_pin(self):
        info = self.package("first")
        self.register("first")
        pin = {"version": 1, "files": info["files"]}
        registry.download(self.remote, "m", pin, self.tmp / "good")
        stored = self.tmp / "remote" / "m" / "1"
        (stored / "model.bin").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(registry.RegistryError, "hash mismatch"):
            registry.download(self.remote, "m", pin, self.tmp / "bad")
        (stored / "model.bin").write_text("weights", encoding="utf-8")
        (stored / "extra.py").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(registry.RegistryError, "unexpected"):
            registry.download(self.remote, "m", pin, self.tmp / "extra")
        with self.assertRaisesRegex(registry.RegistryError, "not registered"):
            registry.download(self.remote, "m", {**pin, "version": 9}, self.tmp / "none")

    def test_sarimax_package_holds_what_reconstruction_needs(self):
        models = self.tmp / "sarimax"
        models.mkdir()
        meta = {"order": [1, 0, 0], "seasonal_order": [0, 0, 0, 0], "columns": ["const"],
                "scaling": {}, "params": [1.0, 0.5, 1.0], "status": "converged",
                "cutoff": "2026-01-01", "input_sha256": {"a.csv": "0"}}
        for name in registry.SARIMAX_TARGETS:
            (models / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")
        try:
            info = registry.package_sarimax(models, self.tmp / "out")
        except registry.metadata.PackageNotFoundError:
            self.skipTest("statsmodels not installed")
        self.assertEqual(len(info["files"]), 8)
        self.assertEqual(info["configuration"]["us_aqi"]["label_delay_hours"], 24)
        self.assertEqual(info["configuration"]["wind_u_ms"]["parameters"], meta["params"])
        self.assertEqual(info["historical_inputs"]["files_sha256"], {"a.csv": "0"})
        self.assertNotIn("production", registry.SARIMAX_NAME)

    def test_champion_package_keeps_labels_and_carries_no_scores(self):
        bundles = Path(__file__).resolve().parent.parent / "models" / "production"
        if not (bundles / "LATEST").exists():
            self.skipTest("no local bundle")
        source = bundles / (bundles / "LATEST").read_text(encoding="utf-8").strip()
        info = registry.package_champions(source, self.tmp / "champions")
        self.assertEqual(set(info["targets"]), set(registry.inference.CHAMPIONS))
        self.assertEqual(info["experimental_outputs"], ["rainfall_mm", "rain_probability"])
        self.assertTrue(info["outputs"]["rain_probability"]["experimental"])
        self.assertTrue(info["evaluation"].startswith("none"))
        self.assertFalse([k for t in info["targets"].values() for k in t
                          if "mae" in k or "brier" in k or "metric" in k])
        scalers = [t for t in info["targets"].values() if t["family"] == "lstm"]
        self.assertTrue(all(t["preprocessing"] in info["files"] for t in scalers))
        self.assertIn("Experimental", registry.describe(info))


if __name__ == "__main__":
    unittest.main()
