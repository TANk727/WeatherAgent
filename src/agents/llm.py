"""Records every LLM call: prompt, response, latency and status."""

from __future__ import annotations

import time
from typing import Callable

import pandas as pd

from src.agents import remote
from src.config import redact


class Recorder:
    """Wraps a client `body -> text`. Failures are recorded, then raised."""

    def __init__(self, client: Callable[[str], str], agent: str, model: str,
                 system: str = "", secrets: tuple = ()):
        self.client, self.agent, self.model = client, agent, model
        self.system, self.secrets, self.calls = system, secrets, []

    def _clean(self, text) -> str:
        return redact(str(text), self.secrets)[:remote.MAX_TEXT]

    def __call__(self, body: str) -> str:
        started, now = time.perf_counter(), pd.Timestamp.now(tz="UTC")
        call = {"call_id": remote.identity(self.agent, now.value, len(self.calls)),
                "agent": self.agent, "model": self.model,
                "prompt": self._clean(f"{self.system}\n\n{body}".strip()),
                "response": "", "status": "ok", "latency_ms": 0,
                "error_type": "", "error_message": "", **remote.common(now, "llm")}
        self.calls.append(call)
        try:
            text = self.client(body)
            call["response"] = self._clean(text)
            return text
        except Exception as exc:
            call.update(status="failed", error_type=type(exc).__name__,
                        error_message=self._clean(exc)[:200])
            raise
        finally:
            call["latency_ms"] = int((time.perf_counter() - started) * 1000)

    def reject(self, reason: str) -> None:
        """The call worked but its text was not used."""
        self.calls[-1].update(status="rejected", error_type="NotGrounded",
                              error_message=reason[:200])

    def drain(self) -> list[dict]:
        calls, self.calls = self.calls, []
        return calls
