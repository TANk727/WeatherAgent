"""Notification interface. Only a dry run exists: nothing is ever sent."""

from __future__ import annotations

from typing import Protocol


class Notifier(Protocol):
    """`delivery_id` is the same when a message is repeated after a crash. A real
    notifier must not deliver one id twice."""

    def send(self, audience: str, subject: str, body: str, delivery_id: str) -> None: ...


class DryRun:
    """Records what would be sent."""

    def __init__(self):
        self.messages: list[dict] = []

    def send(self, audience: str, subject: str, body: str, delivery_id: str) -> None:
        self.messages.append({"audience": audience, "subject": subject, "body": body,
                              "delivery_id": delivery_id, "sent": False})


def message(change: dict) -> tuple[str, str, str]:
    """(audience, subject, body) for one alert change."""
    name = change["hazard"].replace("_", " ")
    if change["change"] == "resolved":
        return (change["audience"], f"Resolved: {name}",
                f"The latest forecast no longer reaches the {name} threshold.")
    return (change["audience"], f"{change['severity'].title()}: {name} ({change['change']})",
            change.get("text") or f"{change['explanation']} {change['advice']}")
