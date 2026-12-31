"""Keep running while Hopsworks is unavailable (docs/FALLBACK.md).

Everything is kept in one folder, a checkout of a private repository:

- `state.db`        the agents' local store; rows stay `synced = 0` until uploaded
- `readings/`       live readings, one JSON line each, waiting for upload
- `models/`         the champion bundle, since the registry cannot be reached

`sync` uploads what is waiting once Hopsworks works again.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from src.agents import remote
from src.agents.store import Store
from src.dashboard import snapshot
from src.data.live import Collector, Rejected
from src.data.openmeteo import FORECAST_MODELS
from src.feature_store import live_store

TIMES = ("event_time", "available_at", "ingested_at")
SOURCE = "Backup (Hopsworks unavailable)"
RUNS_KEPT, STATES_KEPT = 72, 200


# -- live readings -----------------------------------------------------------
def _identity(row: dict) -> tuple:
    return row["provider"], row["event_time"]


def waiting(folder: Path) -> list[dict]:
    rows = []
    for path in sorted((folder / "readings").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return rows


def keep(folder: Path, rows: list[dict], now: datetime) -> int:
    """Append readings not kept yet, so `available_at` stays the first fetch."""
    known = {_identity(r) for r in waiting(folder)}
    new = []
    for row in rows:
        if row["provider"] not in live_store.REQUIRED:  # never AQICN
            continue
        plain = {k: v.isoformat() if k in TIMES else v for k, v in row.items()}
        if _identity(plain) not in known:
            known.add(_identity(plain))
            new.append(plain)
    if new:
        path = folder / "readings" / f"{now:%Y-%m-%d}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.writelines(json.dumps(r) + "\n" for r in new)
    return len(new)


class _Past(Collector):
    """Reads hours that were missed. `available_at` is when they are fetched now,
    so nothing later mistakes them for values known at the time."""

    def check_fresh(self, moment: datetime) -> None:
        if moment > self.now:
            raise Rejected("invalid", "reading is dated in the future")

    def hours(self, since: datetime) -> list[dict]:
        """Open-Meteo only: it returns past hours. OpenWeather current does not."""
        behind = int((self.now - since) / timedelta(hours=1)) + 1
        rows: list[dict] = []

        def get(url, params):
            data = Collector.get(self, url, {**params, "past_hours": behind})
            times = data["hourly"]["time"]
            for index in range(len(times) - 1):  # the newest is read by the last call
                cut = {**data, "hourly": {k: v[:index + 1] for k, v in data["hourly"].items()}}
                cuts.append(cut)
            return data

        calls = [(f"openmeteo_{m}", lambda p, m=m: self.openmeteo_weather(p, m))
                 for m in FORECAST_MODELS]
        calls.append(("openmeteo_cams_global", self.openmeteo_air))
        for provider, call in calls:
            cuts: list[dict] = []
            self.get = get
            reading = self._guard(provider, call)
            if reading.row:
                rows.append(reading.row)
            for cut in cuts:
                self.get = lambda url, params, cut=cut: cut
                reading = self._guard(provider, call)
                if reading.row:
                    rows.append(reading.row)
        return [r for r in {_identity(r): r for r in rows}.values() if r["event_time"] >= since]


def missed(settings, since: datetime, **options) -> list[dict]:
    return _Past(settings, **options).hours(since)


# -- the public snapshot, from the local store -------------------------------
def _rows(store: Store, table: str, since: str) -> list[dict]:
    if table == "forecast_ledger":
        return store.ledger("event_time >= ?", (since,))
    found = store.db.execute(
        "SELECT record FROM records WHERE kind = ? AND event_time >= ?", (table, since))
    return [json.loads(r["record"]) for r in found]


def _merge(name: str, new, old):
    """What was published before stays visible: this store only began when
    Hopsworks stopped."""
    if not new:
        return old
    if name == "runs":
        both = {r["issued"]: r for r in [*old, *new]}
        return [both[k] for k in sorted(both, reverse=True)][:RUNS_KEPT]
    if name == "states":
        both = {s["event_time"]: s for s in [*old, *new]}
        out = [both[k] for k in sorted(both, reverse=True)][:STATES_KEPT]
        # Only the newest state carries the alerts and the report.
        return out[:1] + [{k: s[k] for k in ("event_time", "changes")} for s in out[1:]]
    if name == "calls":
        both = {(c["event_time"], c["agent"], c["model"]): c for c in [*old, *new]}
        return [both[k] for k in sorted(both, key=str, reverse=True)][:snapshot.MAX_CALLS]
    if name == "drift":
        both = {(d["drift_type"], d["metric"]): d for d in [*old, *new]}
        return [both[k] for k in sorted(both)]
    return new


def publishable(store: Store, previous: dict | None = None, now=None) -> dict:
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    before = (previous or {}).get("parts", {})
    parts = {}
    for table, days in snapshot.DAYS.items():
        since = (now - pd.Timedelta(days=days)).isoformat()
        made = snapshot._clean(snapshot.BUILD[table](_rows(store, table, since)))
        for name, value in made.items():
            old = before.get(name, {}).get("value")
            parts[name] = {"as_of": now,
                           "value": value if old is None else _merge(name, value, old)}
    return snapshot._clean({"format": snapshot.FORMAT, "read_at": now, "source": SOURCE,
                            "failed": [], "parts": parts})


# -- back to Hopsworks -------------------------------------------------------
def anything_waiting(folder: Path) -> bool:
    if waiting(folder):
        return True
    if not (folder / "state.db").exists():
        return False
    store = Store(folder / "state.db")
    try:
        return remote.has_pending(store)
    finally:
        store.close()


def sync(folder: Path, hopsworks, feature_class) -> dict:
    """Upload what is waiting. A failure leaves the rest for the next run."""
    done: dict = {}
    if rows := waiting(folder):
        for row in rows:
            row.update({k: datetime.fromisoformat(row[k]) for k in TIMES})
        result = live_store.write(hopsworks.store, feature_class, rows)
        if result["problems"]:
            raise RuntimeError(f"readings not verified: {result['problems'][:3]}")
        done["readings"] = result["inserted"]
        for path in (folder / "readings").glob("*.jsonl"):
            (folder / "readings" / "uploaded").mkdir(exist_ok=True)
            path.replace(folder / "readings" / "uploaded" / f"{path.stem}-{rows[-1]['ingested_at']:%H%M%S}.jsonl")
    if (folder / "state.db").exists():
        store = Store(folder / "state.db")
        try:
            done["logs"] = hopsworks.flush(store)
            done["ledger"] = hopsworks.sync_ledger(store)
        finally:
            store.close()
    return done
