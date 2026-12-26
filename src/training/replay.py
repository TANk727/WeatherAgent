"""Replay the promotion rule over 2025 with predictions models really made.

Each 2025 fold model was fitted only on labels readable at its quarter's start,
so inside the quarter neither side has seen the rows. Windows are consecutive,
do not overlap and never reach 2026. After each decision, the following window
shows whether the choice still held.

It tests the rule, not the models: the families were chosen with these folds, a
fold model is not refitted daily, and history cannot be promoted retroactively.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd

from src.data.splits import TEST_START
from src.forecasting import features
from src.training import promotion


def windows(start, end, rule: promotion.Rule):
    """Issue windows inside one fold whose 24 horizons also fall inside it."""
    moment = pd.Timestamp(start)
    last = min(pd.Timestamp(end), pd.Timestamp(TEST_START)) - features.HOUR * 23
    while moment + rule.window <= last:
        yield moment, moment + rule.window
        moment += rule.window


def replay(frames: SimpleNamespace, target: str, errors: dict[str, np.ndarray], spans,
           first: str, rule: promotion.Rule = promotion.RULE) -> dict:
    """Follow the rule from champion `first`. `errors` are per-row, per family.

    Each decision uses its own window only. The champion it leaves behind is
    applied to the next window.
    """
    issue = frames.horizon["issue_time"]
    champion, pending = first, None
    out = {"first_champion": first, "windows": 0, "promotions": 0, "judged": 0, "held": 0,
           "reasons": {}}
    followed, stayed = [], []
    for start, end in spans:
        mask = ((issue >= start) & (issue < end)).to_numpy()
        both = mask.copy()
        for values in errors.values():
            both &= np.isfinite(values)
        if not both.any():
            continue
        if pending is not None:  # the window after a promotion
            old, new = pending
            out["judged"] += 1
            out["held"] += int(errors[new][both].mean() < errors[old][both].mean())
        followed.append(errors[champion][both])
        stayed.append(errors[first][both])
        decision = promotion.decide(
            frames, target, errors[champion],
            {f: v for f, v in errors.items() if f != champion}, mask, rule)
        out["windows"] += 1
        reason = "promoted" if decision["promote"] else decision["reason"]
        if "wet hours" in reason:  # one key, whatever the count
            reason = "champion kept: too few wet hours"
        out["reasons"][reason] = out["reasons"].get(reason, 0) + 1
        pending = None
        if decision["promote"]:
            out["promotions"] += 1
            pending = (champion, decision["promote"])
            champion = decision["promote"]
    if followed:
        out["error_following_rule"] = float(np.concatenate(followed).mean())
        out["error_never_promoting"] = float(np.concatenate(stayed).mean())
    return out
