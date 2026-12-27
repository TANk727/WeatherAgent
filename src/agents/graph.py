"""The agent graph (LangGraph): one typed state, one path, isolated failures.

    restore -> forecast -> ledger -> alerts -> report -> notify -> drift -> save
         `-> end, if this hour is already complete

A node that fails records the error and the graph goes on, so an outage in one
agent still yields honest output from the others. An alert is saved only after
its notification was handed over, so a crash repeats it (with the same delivery
id) rather than losing it. The forecast ledger is uploaded last: a complete hour
there marks a finished run. With `write=False` nothing is stored.

If the earlier state cannot be restored it is unknown, not empty. The run still
forecasts, but sends no alert or report and saves no state over the real one.
"""

from __future__ import annotations

import operator
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

from src.agents import alerts, drift, forecast, llm, notify, remote, report, training
from src.agents.store import Store
from src.config import redact


class AgentState(TypedDict, total=False):
    now: str
    restored: bool
    complete: bool  # an earlier run already did this hour
    forecast: dict  # forecast.run result
    ledger: dict
    evaluation: dict
    records: dict  # alert state to save
    changes: list
    report: dict | None
    messages: list
    drift: dict | None
    saved: dict
    errors: Annotated[list, operator.add]


@dataclass
class Deps:
    resolve: Callable
    load_inputs: Callable
    store: Store
    rules: dict = field(default_factory=alerts.load_rules)
    notifier: Any = field(default_factory=notify.DryRun)
    write: bool = True
    sync: Callable | None = None  # (store): upload the ledger; None keeps it local
    secrets: tuple = ()
    restore: Callable | None = None  # (store, now): load remote state first
    flush: Callable | None = None  # (store): upload new state and log rows
    llm: llm.Recorder | None = None  # wording of alerts and reports; off by default
    monitor: bool = True
    start_training: Callable | None = None  # None: drift only recommends it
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

    def load_state(state):
        if deps.restore:
            deps.restore(deps.store, state["now"])
            if deps.write and remote.hour_complete(deps.store, state["now"]):
                return {"restored": True, "complete": True}
        return {"restored": True}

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
        return {"ledger": deps.store.add_forecasts(rows)}

    def judge(state):
        evaluation = alerts.evaluate(state.get("forecast", {}).get("forecast"),
                                     deps.rules, state["now"])
        if not state.get("restored"):
            return {"evaluation": evaluation, "records": {}, "changes": []}
        records, changes = alerts.update(evaluation, deps.store.alerts(), deps.rules,
                                         state["now"])
        written = llm.write_alerts(changes, deps.llm)
        for change in changes:
            if change["change"] != "resolved":  # else the old wording would stay
                change["text"] = records[change["key"]]["text"] = written.get(change["key"], "")
        return {"evaluation": evaluation, "records": records, "changes": changes}

    def write_report(state):
        if not state.get("restored"):
            return {"report": None}
        made = report.build(state.get("forecast", {}).get("forecast"), state["evaluation"],
                            state.get("changes", []), deps.store.reports(), state["now"],
                            deps.llm)
        if made and deps.write and not deps.store.add_report(made):
            made = None  # this issue hour was already reported
        return {"report": made}

    def send(state):
        records, messages, failed = dict(state.get("records", {})), [], []
        for change in state.get("changes", []):
            message = notify.message(change)
            try:
                deps.notifier.send(*message, change["delivery_id"])
                messages.append(dict(zip(("audience", "subject", "body"), message)))
            except Exception as exc:  # keep the old record, so the next run retries
                records.pop(change["key"])
                failed.append(f"{change['key']}: {type(exc).__name__}")
        if deps.write:
            deps.store.save_alerts(records)
        if failed:
            raise RuntimeError(f"{len(failed)} not delivered: {', '.join(failed)}")
        return {"messages": messages}

    def watch(state):
        if not deps.monitor or not state.get("restored"):
            return {"drift": None}
        tables = seen.get("inputs")
        inputs = (None if tables is None or tables[0] is None
                  else pd.concat(tables, axis=1))
        actuals, source = deps.actuals() if deps.actuals else (None, "")
        config = drift.load(drift.CONFIG)
        result = drift.monitor(deps.store, inputs, drift.load(drift.REFERENCE), config,
                               state["now"], actuals, source, write=deps.write)
        action, message, error = training.respond(
            deps.store, result, config, state["now"],
            deps.start_training if deps.write else None)
        update = {"drift": {**result, "action": action}}
        if deps.write:
            deps.store.add_records(
                "drift_log", remote.drift_rows(result, state["now"], action), "drift_id")
        if message:
            deps.notifier.send(*message.values())
            message.pop("delivery_id")
            update["messages"] = [*state.get("messages", []), message]
        if error:
            update["errors"] = [{"agent": "drift", "error": type(error).__name__,
                                 "message": redact(f"{action}: {error}", deps.secrets)[:200]}]
        return update

    def save(state):
        if not deps.write:
            return {}
        if deps.llm:
            deps.store.add_records("agent_call_log", deps.llm.drain(), "call_id")
        if state.get("restored") and (row := remote.snapshot(deps.store, state)):
            deps.store.add_records("agent_state", [row], "state_id")
        failed, saved = [], {}
        # The ledger goes last, and also when another upload failed.
        for name, upload in (("logs", deps.flush), ("ledger", deps.sync)):
            if not upload:
                continue
            try:
                saved[name] = upload(deps.store)
            except Exception as exc:
                failed.append(f"{name}: {type(exc).__name__}: {str(exc)[:150]}")
        if failed:  # unsent rows stay pending
            raise RuntimeError("; ".join(failed))
        return {"saved": saved}

    return {"restore": load_state, "forecast": make_forecast, "ledger": record,
            "alerts": judge, "report": write_report, "notify": send, "drift": watch,
            "save": save}


def build(deps: Deps):
    graph = StateGraph(AgentState)
    previous = START
    for name, work in nodes(deps).items():
        graph.add_node(f"{name}_agent", node(name, work, deps))
        if previous == "restore_agent":
            graph.add_conditional_edges(
                previous, lambda state: "done" if state.get("complete") else "go",
                {"done": END, "go": f"{name}_agent"})
        else:
            graph.add_edge(previous, f"{name}_agent")
        previous = f"{name}_agent"
    graph.add_edge(previous, END)
    return graph.compile()


def run(deps: Deps, now=None) -> AgentState:
    moment = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    return build(deps).invoke({"now": moment.isoformat(), "errors": []})
