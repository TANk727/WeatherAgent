"""What the Drift Agent does about drift: tell the team, start one training run.

Starting a run never changes the model in use: that stays with the promotion
rule and its own switch. After a start, no other one follows for
`training_cooldown_hours`, as the daily training goes on anyway.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

import pandas as pd

from src.agents import remote

STARTED, WAITING = "training started", "training already started"
RECOMMENDED, FAILED = "retraining recommended", "training start failed"
WORKFLOW = "daily-training.yml"


def github_starter(environ=os.environ, opener: Callable = urllib.request.urlopen) -> Callable:
    """start() asks GitHub to run the training workflow on main. The token is the
    one GitHub gives the job; it can start workflows but not change code."""
    token, repository = environ.get("GITHUB_TOKEN"), environ.get("GITHUB_REPOSITORY")
    if not token or not repository:
        raise ValueError("GITHUB_TOKEN and GITHUB_REPOSITORY must be set")

    def start() -> None:
        # Publishing still needs MODEL_PROMOTION; dry_run would override it.
        body = {"ref": "main", "inputs": {"reason": "drift", "dry_run": "false"}}
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repository}/actions/workflows/{WORKFLOW}/dispatches",
            data=json.dumps(body).encode(), method="POST", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "Content-Type": "application/json", "User-Agent": "agentweather"})
        with opener(request, timeout=30):  # an HTTP error raises
            pass

    return start


def respond(store, result: dict, config: dict, now, start: Callable | None
            ) -> tuple[str, dict | None, Exception | None]:
    """(action, message for the team or None, error). Without `start` it only
    recommends. The team is told once per day, set of reasons and action."""
    if not result["retrain_recommended"]:
        return "none", None, None
    now, error = pd.Timestamp(now), None
    last = store.last_record("training") or {}
    started = last.get("started", "")
    waiting = started and now - pd.Timestamp(started) < pd.Timedelta(
        hours=config["training_cooldown_hours"])
    action = RECOMMENDED if start is None else WAITING if waiting else STARTED
    if action == STARTED:
        try:
            start()
            started = now.isoformat()
        except Exception as exc:  # the next run tries again
            action, error = FAILED, exc
    record = {"training_id": remote.identity(result["window_end"], *result["reasons"], action),
              "event_time": now.isoformat(), "action": action, "started": started}
    if action == WAITING or record["training_id"] == last.get("training_id"):
        return action, None, error
    store.add_records("training", [record], "training_id", synced=True)
    return action, {
        "audience": "team", "subject": f"Drift: {action}",
        "body": f"Over the threshold: {', '.join(result['reasons'])}. "
                f"Window ending {result['window_end']}, model version {result['model_version']}.",
        "delivery_id": record["training_id"]}, error
