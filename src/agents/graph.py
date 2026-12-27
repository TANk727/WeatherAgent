"""The agent graph (LangGraph): one typed state, one path, isolated failures.

    forecast -> ledger -> alerts -> report -> notify -> drift

A node that fails records the error and the graph goes on, so an outage in one
agent still yields honest output from the others. Alert state is saved only
after its notifications were handed over, so a crash repeats them rather than
losing them. With `write=False` nothing is stored.
"""

from __future__ import annotations

import operator
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

from src.agents import alerts, drift, forecast, notify, report
from src.agents.store import Store
from src.config import redact


class AgentState(TypedDict, total=False):
    now: str
    forecast: dict  # forecast.run result
    ledger: dict
    evaluation: dict
    records: dict  # alert state to save
    changes: list
    report: dict | None
    messages: list
    drift: dict | None
    errors: Annotated[list, operator.add]


@dataclass
class Deps:
    resolve: Callable
    load_inputs: Callable
    store: Store
    rules: dict = field(default_factory=alerts.load_rules)
    notifier: Any = field(default_factory=notify.DryRun)
    write: bool = True
    sync: Callable | None = None  # remote ledger; None keeps it local
    secrets: tuple = ()
    llm: Callable | None = None  # optional rewording; off by default
    monitor: bool = True
    actuals: Callable | None = None  # () -> (reference frame, source name)
    sleep: Callable = time.sleep


def node(name: str, work: Callable, deps: Deps) -> Callable:
    """Time the node, log it, and turn an exception into a state entry."""
    def run(state: AgentState) -> dict:
        started = time.perf_counter()
        status, kind, message, update = "ok", None, None, {}
        try:
            update = work(state) or {}
        except Exception as exc:  # one agent must not take the others down
            status, kind = "failed", type(exc).__name__
            message = redact(str(exc), deps.secrets)[:200]
            update = {"errors": [{"agent": name, "error": kind, "message": message}]}
        if deps.write:
            deps.store.add_event({
                "agent": name, "action": "run", "status": status,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "error_type": kind, "error_message": message, "event_time": state["now"]})
        return update

    return run


def nodes(deps: Deps) -> dict[str, Callable]:
    """Name -> work, in running order."""
    seen = {}  # the live inputs, kept for the drift checks

    def load_inputs():
        seen["inputs"] = deps.load_inputs()
        return seen["inputs"]

    def make_forecast(state):
        result = forecast.run(deps.resolve, load_inputs, now=state["now"], sleep=deps.sleep)
        if result["status"] == "unavailable":
            return {"forecast": result, "errors": [
                {"agent": "forecast", "error": result["error_type"],
                 "message": result["reason"]}]}
        return {"forecast": result}

    def record(state):
        rows = state.get("forecast", {}).get("rows", [])
        if not deps.write:
            return {"ledger": {"dry_run": len(rows)}}
        summary = deps.store.add_forecasts(rows)
        if deps.sync:  # pending rows stay local if this fails
            summary["remote"] = deps.sync(deps.store)
        return {"ledger": summary}

    def judge(state):
        evaluation = alerts.evaluate(state.get("forecast", {}).get("forecast"),
                                     deps.rules, state["now"])
        records, changes = alerts.update(evaluation, deps.store.alerts(), deps.rules,
                                         state["now"])
        return {"evaluation": evaluation, "records": records, "changes": changes}

    def write_report(state):
        made = report.build(state.get("forecast", {}).get("forecast"), state["evaluation"],
                            state.get("changes", []), deps.store.reports(), state["now"],
                            deps.llm)
        if made and deps.write and not deps.store.add_report(made):
            made = None  # this issue hour was already reported
        return {"report": made}

    def send(state):
        messages = [notify.message(change) for change in state.get("changes", [])]
        for message in messages:
            deps.notifier.send(*message)
        if deps.write:
            deps.store.save_alerts(state.get("records", {}))
        return {"messages": [{"audience": a, "subject": s, "body": b} for a, s, b in messages]}

    def watch(state):
        if not deps.monitor:
            return {"drift": None}
        tables = seen.get("inputs")
        inputs = (None if tables is None or tables[0] is None
                  else pd.concat(tables, axis=1))
        actuals, source = deps.actuals() if deps.actuals else (None, "")
        return {"drift": drift.monitor(
            deps.store, inputs, drift.load(drift.REFERENCE), drift.load(drift.CONFIG),
            state["now"], actuals, source, write=deps.write)}

    return {"forecast": make_forecast, "ledger": record, "alerts": judge,
            "report": write_report, "notify": send, "drift": watch}


def build(deps: Deps):
    graph = StateGraph(AgentState)
    previous = START
    for name, work in nodes(deps).items():
        graph.add_node(f"{name}_agent", node(name, work, deps))
        graph.add_edge(previous, f"{name}_agent")
        previous = f"{name}_agent"
    graph.add_edge(previous, END)
    return graph.compile()


def run(deps: Deps, now=None) -> AgentState:
    moment = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    return build(deps).invoke({"now": moment.isoformat(), "errors": []})
