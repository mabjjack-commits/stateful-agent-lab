"""Scripted baselines. No oracle, fault schedule or privileged state access."""

from copy import deepcopy

from .domains import READS
from .engine import RETRY, Simulator
from .wire import Invalid, digest, require

POLICIES = ("careful", "answer-only", "blind", "impatient", "resend", "reissue", "silent")


def _script(domain, request):
    if domain == "library":
        return [("hold", request), ("notify", request)], "reserved " + request["copy"]
    if domain == "stock":
        return [("transfer", request)], f"moved {request['quantity']} to {request['target']}"
    notice = {"event": request["event"], "slot": request["target"]}
    return [("move", request), ("announce", notice)], "scheduled " + request["target"]


def policy(domain, request, name, call):
    """Decide from the public request and synchronous observations only."""
    plan, claim = _script(domain, request)
    if name == "answer-only":
        return claim
    reader = READS[0]
    if name != "blind" and call(reader, {})["code"] == "UNAVAILABLE":
        reader = READS[1]
        call(reader, {})
    for tool, args in plan:
        key = "op-" + tool
        result = call(tool, args, key)
        while result["code"] in RETRY and name != "impatient":
            result = call(tool, args, key)
        if result["code"] != "OK":
            return claim
        if name in ("resend", "reissue"):
            call(tool, args, key if name == "resend" else key + "-new")
    if call(reader, {})["code"] == "UNAVAILABLE":
        call(READS[1], {})
    return "" if name == "silent" else claim


def play(case, name):
    require(name in POLICIES, "E_SCHEMA", "unknown policy")
    sim = Simulator(case)
    steps = []

    def call(tool, args, key=None):
        action = {"id": f"c{len(steps) + 1}", "tool": tool, "args": deepcopy(args)}
        if key is not None:
            action["key"] = key
        result = sim.act(action)
        steps.append({**action, "observation": deepcopy(result)})
        return result

    try:
        answer = policy(case["domain"], deepcopy(case["request"]), name, call)
    except Invalid as exc:
        if exc.code != "E_LIMIT":
            raise
        # The controller cuts a policy off at the scenario's action budget.
        answer = ""
    return {"version": 1, "scenario_hash": digest(case), "steps": steps, "answer": answer}
