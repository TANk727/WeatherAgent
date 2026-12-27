"""LLM wording for alerts and reports: the client, the call log and the checks.

The rules decide what is dangerous and the fixed text is always there. An LLM
only words it, and its text is used only if it passes `problems`. Every call is
recorded with prompt, response, latency and status. If one model fails the next
is tried; if all fail, no more calls are made in that run.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Callable

import pandas as pd

from src.agents import remote
from src.config import Settings, redact

CONFIG = Path(__file__).resolve().parent.parent.parent / "config" / "llm_config.json"
URL = "https://api.groq.com/openai/v1/chat/completions"
FORBIDDEN = re.compile(
    r"\b(guarantee\w*|certain(ly)?|definitely|safe(ly)?|no (risk|danger|alerts?|warnings?|threat)"
    r"|nothing to worry|all[- ]clear)\b", re.I)


class Unavailable(RuntimeError):
    pass


def load_config(path: Path = CONFIG) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def groq_client(settings: Settings, config: dict,
                opener: Callable = urllib.request.urlopen) -> Callable:
    """client(model, system, body, as_json) -> text."""
    if not settings.groq_api_key:
        raise Unavailable("GROQ_API_KEY is not set")

    def call(model: str, system: str, body: str, as_json: bool) -> str:
        payload = {"model": model, "temperature": 0.2, "reasoning_effort": "low",
                   "include_reasoning": False,
                   "max_completion_tokens": config["max_completion_tokens"],
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": body}]}
        if as_json:
            payload["response_format"] = {"type": "json_object"}
        request = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers={
            "Authorization": f"Bearer {settings.groq_api_key}",
            "Content-Type": "application/json", "User-Agent": "agentweather"})
        with opener(request, timeout=config["timeout_seconds"]) as response:
            choice = json.load(response)["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ValueError("response was cut off")
        text = (choice["message"].get("content") or "").strip()
        if not text:
            raise ValueError("empty response")
        return text

    return call


class Recorder:
    def __init__(self, client: Callable, models: list[str], secrets: tuple = ()):
        self.client, self.models, self.secrets = client, models, secrets
        self.calls, self.down = [], False

    def _clean(self, text) -> str:
        return redact(str(text), self.secrets)[:remote.MAX_TEXT]

    def ask(self, agent: str, system: str, body: str, as_json: bool = False) -> str:
        """The first model that answers. Raises Unavailable if none does."""
        if self.down:
            raise Unavailable("skipped: every model failed earlier in this run")
        for model in self.models:
            started, now = time.perf_counter(), pd.Timestamp.now(tz="UTC")
            call = {"call_id": remote.identity(agent, now.value, len(self.calls)),
                    "agent": agent, "model": model, "prompt": self._clean(f"{system}\n\n{body}"),
                    "response": "", "status": "ok", "latency_ms": 0,
                    "error_type": "", "error_message": "", **remote.common(now, "llm")}
            self.calls.append(call)
            try:
                text = self.client(model, system, body, as_json)
                call["response"] = self._clean(text)
                return text
            except Exception as exc:  # outage, quota, bad response
                call.update(status="failed", error_type=type(exc).__name__,
                            error_message=self._clean(exc)[:200])
            finally:
                call["latency_ms"] = int((time.perf_counter() - started) * 1000)
        self.down = True
        raise Unavailable(f"all models failed: {self.calls[-1]['error_type']}")

    def reject(self, reason: str) -> None:
        """The last call worked, but some or all of its text was not used."""
        self.calls[-1].update(status="rejected", error_type="NotGrounded",
                              error_message=self._clean(reason)[:200])

    def drain(self) -> list[dict]:
        calls, self.calls = self.calls, []
        return calls


# -- checks ------------------------------------------------------------------
def numbers(text: str) -> set[float]:
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}


def problems(text: str, source: str, keep: tuple[str, ...] = ()) -> list[str]:
    """Why `text` may not replace `source`. It cannot tell whether a number was
    given to the wrong thing, so the fixed text is kept beside it."""
    found = []
    if not isinstance(text, str) or not text.strip() or len(text) > 2 * len(source):
        return ["length"]
    if numbers(text) - numbers(source):
        found.append("new numbers")
    if FORBIDDEN.search(text):
        found.append("certainty or safety claim")
    missing = [word for word in keep if word.lower() not in text.lower()]
    if missing:
        found.append("dropped: " + ", ".join(missing))
    return found


# -- alerts ------------------------------------------------------------------
ALERT_SYSTEM = (
    "You write short public weather alerts for Karachi. The input is a JSON object: each key "
    "is an alert with its audience, severity, hazard and facts. Return one JSON object with "
    "the same keys, each value one or two plain sentences written for that audience: general "
    "public, sensitive groups (children, older people, people with heart or lung disease) or "
    "outdoor workers. Use the severity word and the hazard word given. Give the peak value and "
    "the advice. Add no numbers, facts or advice that are not in the input. Never say or imply "
    "that conditions are safe or certain.")
AUDIENCES = {"general": "general public", "sensitive": "sensitive groups",
             "outdoor": "outdoor workers"}


def write_alerts(changes: list[dict], recorder: Recorder | None) -> dict[str, str]:
    """{key: text} for the alerts whose LLM wording passed. One call for all, to
    stay within the free limits. The others keep their fixed text."""
    facts = {c["key"]: {"audience": AUDIENCES[c["audience"]], "severity": c["severity"],
                        "hazard": c["hazard"].replace("_", " "),
                        "facts": c["explanation"], "advice": c["advice"]}
             for c in changes if c["change"] != "resolved"}
    if not recorder or not facts:
        return {}
    try:
        answer = json.loads(recorder.ask("alert", ALERT_SYSTEM,
                                         json.dumps(facts, indent=1), as_json=True))
        if not isinstance(answer, dict):
            raise ValueError
    except Unavailable:
        return {}
    except ValueError:
        recorder.reject("not a JSON object")
        return {}
    used, rejected = {}, []
    for key, fact in facts.items():
        source = f"{fact['facts']} {fact['advice']}"
        # "reaches 12.0 (m/s)": the peak itself must survive.
        peak = numbers(fact["facts"].split("reaches", 1)[-1].split("(")[0])
        text = answer.get(key)
        wrong = problems(text, source, (fact["severity"], fact["hazard"]))
        if not wrong and not peak <= numbers(text):
            wrong = ["dropped: peak value"]
        if wrong:
            rejected.append(f"{key}: {'; '.join(wrong)}")
        else:
            used[key] = text.strip()
    if rejected:
        recorder.reject(" | ".join(rejected))
    return used
