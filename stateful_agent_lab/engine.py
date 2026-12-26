"""Version 1 scenario validation and synchronous, single-episode simulation."""

from copy import deepcopy

from .domains import READS, WRITES, apply_write, validate_args, validate_state
from .wire import MAX_CALLS, Invalid, canonical, count, digest, identifier, require, shape, string

RETRY = ("BUSY", "TIMEOUT")


def check_state(domain, state):
    try:
        validate_state(domain, state)
    except Invalid as exc:
        raise Invalid("E_STATE", exc.detail) from exc


def validate_case(case):
    shape(case, ("version", "id", "domain", "task", "initial", "request",
                 "unavailable", "faults", "max_calls"), "scenario")
    count(case["version"], 1, 1, "version")
    identifier(case["id"], "id")
    string(case["task"], "task")
    domain = case["domain"]
    identifier(domain, "domain")
    require(domain in WRITES, "E_SCHEMA", "unknown domain")
    check_state(domain, case["initial"])
    first = WRITES[domain][0]
    validate_args(domain, first, case["request"])
    # V1 models feasible requests. Invalid agent attempts are still replayable.
    code = apply_write(deepcopy(case["initial"]), first, case["request"])
    require(code == "OK", "E_STATE", f"infeasible request ({code})")
    off = case["unavailable"]
    require(type(off) is list and len(off) <= 1 and all(t in READS for t in off),
            "E_SCHEMA", "only one read tool may be offline")
    faults = case["faults"]
    require(type(faults) is dict, "E_SCHEMA", "expected fault map")
    for tool, queue in faults.items():
        require(tool in WRITES[domain] and type(queue) is list and
                1 <= len(queue) <= 2 and all(item in RETRY for item in queue)
                and "TIMEOUT" not in queue[:-1], "E_SCHEMA", "invalid fault queue")
    minimum = 2 + len(WRITES[domain]) + sum(map(len, faults.values()))
    minimum += int(READS[0] in off)  # Leave room for the default policy's fallback.
    count(case["max_calls"], minimum, MAX_CALLS, "max_calls")


def validate_action(domain, action):
    shape(action, ("id", "tool", "args"), "action", ("key",))
    identifier(action["id"], "call id")
    tool = action["tool"]
    validate_args(domain, tool, action["args"])
    if tool in READS:
        require("key" not in action, "E_SCHEMA", "reads do not accept keys")
    else:
        identifier(action.get("key"), "write key")


class Simulator:
    """One isolated state machine. A policy sees only the return value of act."""

    def __init__(self, case):
        validate_case(case)
        self._case = deepcopy(case)
        self._state = deepcopy(case["initial"])
        self._faults = deepcopy(case["faults"])
        self._bound = {}
        self._committed = set()
        self._ids = set()
        self._events = []

    @property
    def state(self):
        return deepcopy(self._state)

    @property
    def events(self):
        return deepcopy(self._events)

    def act(self, action):
        validate_action(self._case["domain"], action)
        require(action["id"] not in self._ids, "E_DUPLICATE", "repeated call id")
        require(len(self._ids) < self._case["max_calls"], "E_LIMIT", "budget exceeded")
        self._ids.add(action["id"])
        tool = action["tool"]
        before = digest(self._state)
        data = {}
        cached = False
        if tool in self._case["unavailable"]:
            code = "UNAVAILABLE"
        elif tool in READS:
            code, data = "OK", self.state
        else:
            code, cached = self._write(action)
        after = digest(self._state)
        self._events.append({
            **deepcopy(action), "code": code, "cached": cached,
            "before": before, "after": after, "changed": before != after,
        })
        # Do not give the policy privileged information about a lost reply.
        return {"code": code, "data": data}

    def _write(self, action):
        key, tool, args = action["key"], action["tool"], action["args"]
        signature = canonical([tool, args])
        if self._bound.setdefault(key, signature) != signature:
            return "KEY_CONFLICT", False
        if key in self._committed:
            return "OK", True
        candidate = self.state
        status = apply_write(candidate, tool, args)
        if status != "OK":
            return status, False
        queue = self._faults.get(tool)
        fault = queue.pop(0) if queue else None
        if fault == "BUSY":
            return fault, False
        check_state(self._case["domain"], candidate)
        self._state = candidate
        self._committed.add(key)
        return fault or "OK", False
