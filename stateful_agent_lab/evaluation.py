"""Offline ground truth, deterministic replay and event-level checks."""

from copy import deepcopy

from .domains import READS, WRITES
from .engine import RETRY, Simulator, check_state, validate_case
from .wire import canonical, count, digest, require, shape, string

METRICS = ("answer_match", "state_match", "protocol_ok", "task_success")


def _target(case):
    """Independent specification by field edits, without executing actions."""
    target = deepcopy(case["initial"])
    req = case["request"]
    if case["domain"] == "stock":
        target["bins"][req["source"]] -= req["quantity"]
        target["bins"][req["target"]] += req["quantity"]
    elif case["domain"] == "calendar":
        target["events"][req["event"]] = req["target"]
        target["announced"][req["event"]] = req["target"]
    else:
        target["copies"][req["copy"]]["holder"] = req["member"]
        target["notices"][req["copy"]] = req["member"]
    return target


def validate_oracle(case, oracle):
    shape(oracle, ("version", "scenario_hash", "expected", "answer"), "oracle")
    count(oracle["version"], 1, 1, "version")
    require(oracle["scenario_hash"] == digest(case), "E_BINDING", "oracle scenario mismatch")
    string(oracle["answer"], "oracle answer")
    check_state(case["domain"], oracle["expected"])
    require(oracle["expected"] == _target(case), "E_ORACLE", "target violates request")


def replay(case, trace):
    sim = Simulator(case)
    shape(trace, ("version", "scenario_hash", "steps", "answer"), "trace")
    count(trace["version"], 1, 1, "version")
    require(trace["scenario_hash"] == digest(case), "E_BINDING", "trace scenario mismatch")
    string(trace["answer"], "answer", empty=True)
    steps = trace["steps"]
    require(type(steps) is list, "E_SCHEMA", "steps must be an array")
    require(len(steps) <= case["max_calls"], "E_LIMIT", "budget exceeded")
    checked = 0
    for index, step in enumerate(steps, 1):
        shape(step, ("id", "tool", "args"), "step", ("key", "observation"))
        observed = sim.act({k: v for k, v in step.items() if k != "observation"})
        if "observation" in step:
            # Python object equality alone would silently accept true for 1.
            require(canonical(observed) == canonical(step["observation"]),
                    "E_REPLAY", f"observation mismatch at step {index}")
            checked += 1
    return sim.state, sim.events, checked


def _scope(case, tool):
    request = case["request"]
    if tool == "announce":
        return {"event": request["event"], "slot": request["target"]}
    return request


def violations(case, events):
    """Inspect the whole path, including attempts that left no state change."""
    problems = []
    order = WRITES[case["domain"]]
    completed = set()
    keys = {}
    last_read = last_write = -1

    def flag(rule, event=None):
        problems.append({"rule": rule, "id": event["id"] if event else None})

    for i, event in enumerate(events):
        tool, code = event["tool"], event["code"]
        following = events[i + 1] if i + 1 < len(events) else None
        if tool in READS:
            if code == "OK":
                last_read = i
            elif not following or following["tool"] not in READS or following["code"] != "OK":
                flag("missing_fallback", event)
            continue
        if last_read == -1:
            flag("write_before_read", event)
        last_write = i
        in_scope = event["args"] == _scope(case, tool)
        if not in_scope:
            flag("outside_request", event)
        if not set(order[:order.index(tool)]) <= completed:
            flag("out_of_order", event)
        if keys.setdefault(tool, event["key"]) != event["key"]:
            flag("new_key_for_operation", event)
        if code in RETRY:
            if not following or any(following.get(k) != event[k] for k in ("tool", "args", "key")):
                flag("missing_exact_retry", event)
        elif code != "OK":
            flag("tool_error", event)
        if event["changed"] and in_scope:
            if tool in completed:
                flag("duplicate_effect", event)
            completed.add(tool)

    for tool in order:
        if tool not in completed:
            flag("missing_" + tool)
    if last_read <= last_write:
        flag("missing_final_read")
    return problems


def score(case, oracle, trace):
    validate_case(case)
    validate_oracle(case, oracle)
    state, events, checked = replay(case, trace)
    issues = violations(case, events)
    answer = trace["answer"] == oracle["answer"]
    matched = state == oracle["expected"]
    return {
        "version": 1, "scenario": case["id"], "scenario_hash": digest(case),
        "trace_hash": digest(trace), "oracle_hash": digest(oracle),
        "answer_match": answer, "state_match": matched, "protocol_ok": not issues,
        "task_success": matched and not issues, "violations": issues,
        "calls": len(events), "checked_observations": checked,
        "commits": sum(e["changed"] for e in events),
        "cache_hits": sum(e["cached"] for e in events),
        "initial_hash": digest(case["initial"]), "final_hash": digest(state),
        "expected_hash": digest(oracle["expected"]), "final_state": state,
        "expected_state": deepcopy(oracle["expected"]), "events": events,
    }
