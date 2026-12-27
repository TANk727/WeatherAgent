"""Where the real providers, paths and remote store are wired together."""

from __future__ import annotations

import json
from pathlib import Path

from src.agents import ledger_hopsworks
from src.agents.store import Store
from src.config import Settings
from src.feature_store import connection
from src.forecasting import champion, live_inputs

ROOT = Path(__file__).resolve().parent.parent.parent
BUNDLES = ROOT / "models" / "production"
CACHE = ROOT / "models" / "champion_cache"
PINS = ROOT / "docs" / "model_registry.json"
STATE = ROOT / "data" / "processed" / "agents" / "agent_state.db"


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


def sync_ledger(store: Store, settings: Settings) -> dict:
    project = connection.connect(settings)
    from hsfs.feature import Feature

    return ledger_hopsworks.sync(store, project.get_feature_store(), Feature)
