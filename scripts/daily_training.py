"""Daily training, champion-challenger evaluation and (opt-in) promotion.

    python scripts/daily_training.py                  # dry run: no remote write
    python scripts/daily_training.py --promote        # publish improved targets
    python scripts/daily_training.py --families random_forest lstm sarimax

Reads Hopsworks only (features, references, registry) plus the tracked
config/training_config.json. SARIMAX is added by default on Sundays. Exit codes:
0 done (including "nothing to promote"), 1 failed, 2 not configured.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.config import ConfigError, load_settings, redact  # noqa: E402
from src.feature_store import connection  # noqa: E402
from src.forecasting import inference, registry  # noqa: E402
from src.training import candidates, data, promotion  # noqa: E402

CONFIG = ROOT / "config" / "training_config.json"
PINS = ROOT / "docs" / "model_registry.json"
SARIMAX_WEEKDAY = 6  # Sunday


def run(store, config: dict, pins: dict, now: pd.Timestamp, families: list[str],
        promote: bool, work: Path, fetch=data.fetch, log=print) -> dict:
    started = time.perf_counter()
    seconds = {}

    def lap(name: str, since: float) -> None:
        seconds[name] = round(time.perf_counter() - since, 1)

    step = time.perf_counter()
    champion_folder, sequence, _ = promotion.current(store, pins, work / "current")
    champion = inference.Bundle.load(champion_folder)
    entries = champion.manifest["models"]
    lap("champion_download", step)
    step = time.perf_counter()
    frames = fetch(store.feature_store, config["forest_features"], now, log=log)
    tables = candidates.arrays(frames)
    lap("data_retrieval", step)

    report = {"now": str(now), "promote": promote, "manifest_version": sequence,
              "families": families, "targets": {}, "data": {
                  "stored_issue_hours": frames.stored_hours,
                  "grid_issue_hours": len(frames.issue),
                  "first_issue": str(frames.issue.index.min()),
                  "last_issue": str(frames.issue.index.max())}}
    replaced, expected = {}, {}
    for target, models in promotion.TARGETS.items():
        step = time.perf_counter()
        label = models[0]
        newest = frames.targets.loc[frames.targets[f"target_{label}"].notna(), "target_time"].max()
        cutoff = max(pd.Timestamp(entries[m]["cutoff"]) for m in models)
        span = promotion.window(label, cutoff, newest, now)
        issue = frames.horizon["issue_time"]
        mask = ((issue >= span.start) & (issue < span.end)).to_numpy()
        mask &= frames.horizon["fc_missing"].to_numpy() == 0
        mask &= frames.targets[f"target_{label}"].notna().to_numpy()

        made = {}  # family -> {model: predictions}
        trained = {}
        for family in families:
            for name in models:
                if family == "random_forest":
                    folder = work / "candidates" / family
                    entry = candidates.train_forest(
                        frames, name, span.start, config["forest_features"][name], folder)
                elif family == "lstm":
                    folder = work / "candidates" / family
                    entry = candidates.train_lstm(frames, tables, name, span.start,
                                                  config["lstm_epochs"][name], folder)
                else:
                    if name not in config["sarimax"]:
                        continue
                    meta = candidates.train_sarimax(frames, name, span.start,
                                                    config["sarimax"][name])
                    made.setdefault(family, {})[name] = candidates.predict_sarimax(
                        frames, name, meta, mask)
                    continue
                model = candidates.load_model(folder, name, entry)
                made.setdefault(family, {})[name] = candidates.predict(
                    frames, tables, name, family, model, mask)
                trained[(family, name)] = entry
        current = {name: candidates.predict(frames, tables, name, entries[name]["family"],
                                            champion.models[name], mask) for name in models}

        summary = {"window": [str(span.start), str(span.end)], "champion_cutoff": str(cutoff),
                   "newest_label": str(newest), "eligible": span.eligible,
                   "candidates_trained": [f for f in families if f in made],
                   # Challengers were fitted before the window, so these rows are
                   # unseen by them even when the champion cannot be compared yet.
                   "scores": promotion.scores(frames, target, made, mask)}
        if not span.eligible:
            summary["reason"] = span.reason  # no score: the labels are not unseen
        else:
            challengers = {f: promotion.errors(frames, target, p, mask) for f, p in made.items()}
            summary.update(promotion.decide(
                frames, target, promotion.errors(frames, target, current, mask),
                challengers, mask))
            if best := summary.get("promote"):
                for name in models:
                    replaced[name] = trained[(best, name)]
                    expected[name] = (best, made[best][name], mask)
        lap(target, step)
        report["targets"][target] = summary
        log(f"{target}: {summary['reason']} ({seconds[target]} s)")

    if replaced and promote:
        step = time.perf_counter()
        record = {target: report["targets"][target] for target, models in promotion.TARGETS.items()
                  if set(models) <= set(replaced)}
        bundle = promotion.assemble(champion_folder, work / "candidates", replaced,
                                    now.strftime("%Y%m%dT%H00Z"), record, work / "bundle")

        def parity(folder: Path) -> None:
            loaded = inference.Bundle.load(folder)
            for name, (family, values, mask) in expected.items():
                again = candidates.predict(frames, tables, name, family, loaded.models[name], mask)
                if not np.array_equal(again, values, equal_nan=True):
                    raise promotion.PromotionError(f"{name}: download forecasts differently")

        report["published"] = promotion.publish(store, bundle, sequence, work / "publish", parity)
        lap("publication", step)
    elif replaced:
        report["would_promote"] = sorted(replaced)
    seconds["total"] = round(time.perf_counter() - started, 1)
    report["seconds"] = seconds
    return report


class Registry:
    """The model registry together with the feature store of one project."""

    def __init__(self, project):
        self._registry = project.get_model_registry()
        self.feature_store = project.get_feature_store()

    def __getattr__(self, name):
        return getattr(self._registry, name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--promote", action="store_true")
    parser.add_argument("--families", nargs="+",
                        choices=("random_forest", "lstm", "sarimax"))
    parser.add_argument("--reason", default="manual",
                        choices=("manual", "schedule", "drift"))
    parser.add_argument("--report", type=Path,
                        default=ROOT / "data" / "processed" / "training" / "report.json")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        connection.require_configuration(settings)
    except (ConfigError, connection.NotConfigured) as exc:
        print(f"Configuration error: {exc}")
        return 2

    def say(text: str) -> None:
        print(redact(str(text), settings.secrets()), flush=True)

    now = pd.Timestamp.now(tz="UTC").floor("h")
    families = args.families or ["random_forest", "lstm",
                                 *(["sarimax"] if now.weekday() == SARIMAX_WEEKDAY else [])]
    try:
        import torch

        torch.set_num_threads(min(4, os.cpu_count() or 1))
        store = Registry(connection.connect(settings))
        with tempfile.TemporaryDirectory() as work:
            report = run(store, json.loads(CONFIG.read_text(encoding="utf-8")),
                         json.loads(PINS.read_text(encoding="utf-8")), now, families,
                         args.promote, Path(work), log=say)
    except Exception as exc:  # the champion manifest is only written last
        say(f"FAIL: {type(exc).__name__}: {str(exc)[:300]}")
        return 1
    report["reason"] = args.reason
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    eligible = [t for t, s in report["targets"].items() if s["eligible"]]
    line = (f"training done in {report['seconds']['total']} s ({args.reason}); eligible targets: "
            f"{', '.join(eligible) or 'none'}; promotion {'on' if args.promote else 'off'}; "
            f"published: {report.get('published', 'nothing')}")
    say(line)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n\n" + "".join(
                f"- {t}: {s['reason']}\n" for t, s in report["targets"].items()))
            handle.write("\n| Target | Model | MAE | RMSE | R2 | Rows |\n|---|---|---|---|---|---|\n")
            handle.write("".join(
                f"| {t} | {name} | {m['mae']} | {m['rmse']} | "
                f"{'-' if m['r2'] is None else m['r2']} | {s['scores']['rows']} |\n"
                for t, s in report["targets"].items()
                for name, m in s["scores"]["models"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
