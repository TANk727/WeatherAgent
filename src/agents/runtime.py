"""Where the real providers, paths and remote store are wired together."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

from src.agents import ledger_hopsworks, remote
from src.agents.store import Store
from src.config import Settings
from src.feature_store import connection
from src.feature_store import ingestion as ing
from src.forecasting import champion, live_inputs

ROOT = Path(__file__).resolve().parent.parent.parent
BUNDLES = ROOT / "models" / "production"
CACHE = ROOT / "models" / "champion_cache"
PINS = ROOT / "docs" / "model_registry.json"
STATE = ROOT / "data" / "processed" / "agents" / "agent_state.db"
# Runs that use Hopsworks keep their own file, so local trials never mix in.
REMOTE_STATE = STATE.with_name("remote_state.db")


def providers(settings: Settings, offline: bool = False):
    """(resolve, load_inputs) for `forecast.run`."""
    def registry_of_project():
        return connection.connect(settings).get_model_registry()

    def resolve():
        return champion.resolve(None if offline else registry_of_project,
                                json.loads(PINS.read_text(encoding="utf-8")), CACHE, BUNDLES)

    def load_inputs():
        return live_inputs.load_live(settings.city_lat, settings.city_lon)

    return resolve, load_inputs


def local_actuals():
    """Reference values from the local history files, for scoring forecasts."""
    frames = []
    for dataset in ing.DATASETS:
        path = ROOT / "data" / "processed" / dataset.csv_name
        if not path.is_file():
            continue
        data = pd.read_csv(path)
        data.index = pd.to_datetime(data["time_utc"], utc=True)
        data = data[list(dataset.measures)].rename(columns=dataset.measures)
        frames.append((data, data.index + dataset.delay))
    return _actuals(frames), "local ERA5 and CAMS files"


def remote_actuals(store, days: int = remote.LEDGER_DAYS + 2):
    """The same from the Hopsworks reference groups. Read only."""
    since = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)).to_pydatetime()
    frames = []
    for dataset in ing.DATASETS:
        group = store.get_feature_group(dataset.spec.name, version=dataset.spec.version)
        data = pd.DataFrame(ing.read_remote(group, True, time.sleep, since=since))
        if data.empty:
            continue
        data.index = pd.to_datetime(data["event_time"], utc=True)
        available = pd.DatetimeIndex(pd.to_datetime(data["available_at"], utc=True))
        frames.append((data[list(dataset.measures.values())], available))
    return _actuals(frames), "Hopsworks ERA5 and CAMS references"


def _actuals(frames: list) -> pd.DataFrame:
    """One table per UTC hour, each value with its own availability time."""
    parts = []
    for data, available in frames:
        stamps = {f"{column}_available_at": available for column in data.columns}
        parts.append(data.assign(**stamps))
    return pd.concat(parts, axis=1) if parts else pd.DataFrame()


class Hopsworks:
    """The remote side of one run, connected on first use."""

    def __init__(self, settings: Settings):
        self.settings, self._store = settings, None

    @property
    def store(self):
        if self._store is None:
            self._store = connection.connect(self.settings).get_feature_store()
        return self._store

    @staticmethod
    def _feature():
        from hsfs.feature import Feature

        return Feature

    def restore(self, local: Store, now) -> dict:
        return remote.restore(local, self.store, now)

    def sync_ledger(self, local: Store) -> dict:
        return ledger_hopsworks.sync(local, self.store, self._feature())

    def flush(self, local: Store) -> dict:
        return remote.flush(local, self.store, self._feature())

    def actuals(self):
        return remote_actuals(self.store)
