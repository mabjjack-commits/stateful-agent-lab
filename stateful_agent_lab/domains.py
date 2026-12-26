"""Domain schemas and transitions. No evaluator, files or remote tools here."""

from .wire import MAX_RECORDS, count, identifier, require, shape

READS = ("inspect", "snapshot")
WRITES = {
    "library": ("hold", "notify"),
    "stock": ("transfer",),
    "calendar": ("move", "announce"),
}
FIELDS = {
    "inspect": (), "snapshot": (),
    "hold": ("copy", "member"), "notify": ("copy", "member"),
    "transfer": ("source", "target", "quantity"),
    "move": ("event", "source", "target"), "announce": ("event", "slot"),
}


def validate_args(domain, tool, args):
    require(type(tool) is str and tool in READS + WRITES[domain],
            "E_TOOL", "unknown tool for domain")
    shape(args, FIELDS[tool], tool)
    for key, value in args.items():
        if key == "quantity":
            count(value, 1, 1000, key)
        else:
            identifier(value, key)
    if "source" in args:
        require(args["source"] != args["target"], "E_SCHEMA", "same endpoints")


def _index(records, name, minimum=0):
    require(type(records) is dict and minimum <= len(records) <= MAX_RECORDS,
            "E_STATE", f"invalid size or type for {name}")
    for key in records:
        identifier(key, name)


def validate_state(domain, state):
    if domain == "stock":
        shape(state, ("bins",), "stock state")
        _index(state["bins"], "bins", 2)
        for quantity in state["bins"].values():
            count(quantity, 0, 1000, "balance")
    elif domain == "library":
        shape(state, ("copies", "notices"), "library state")
        copies, notices = state["copies"], state["notices"]
        _index(copies, "copies", 1)
        _index(notices, "notices")
        for record in copies.values():
            shape(record, ("title", "holder"), "copy")
            identifier(record["title"], "title")
            if record["holder"] is not None:
                identifier(record["holder"], "holder")
        for copy, member in notices.items():
            identifier(member, "member")
            require(copy in copies and copies[copy]["holder"] == member,
                    "E_STATE", "notice without matching hold")
    elif domain == "calendar":
        shape(state, ("events", "announced"), "calendar state")
        events, announced = state["events"], state["announced"]
        _index(events, "events", 1)
        _index(announced, "announced")
        for slot in events.values():
            identifier(slot, "slot")
        require(len(set(events.values())) == len(events), "E_STATE", "slot collision")
        for event, slot in announced.items():
            identifier(slot, "slot")
            require(events.get(event) == slot, "E_STATE", "stale announcement")
    else:
        require(False, "E_SCHEMA", "unknown domain")


def apply_write(state, tool, args):
    """Mutate a disposable copy. Only OK may be committed by the caller."""
    if tool == "transfer":
        bins = state["bins"]
        src, dst, quantity = args["source"], args["target"], args["quantity"]
        if src not in bins or dst not in bins:
            return "NOT_FOUND"
        if bins[src] < quantity:
            return "INSUFFICIENT"
        if bins[dst] + quantity > 1000:
            return "CAPACITY"
        bins[src] -= quantity
        bins[dst] += quantity
    elif tool in ("hold", "notify"):
        copy, member = args["copy"], args["member"]
        if copy not in state["copies"]:
            return "NOT_FOUND"
        record = state["copies"][copy]
        if tool == "hold":
            if record["holder"] is not None:
                return "OCCUPIED"
            record["holder"] = member
        else:
            if record["holder"] != member:
                return "DEPENDENCY"
            if copy in state["notices"]:
                return "ALREADY_SENT"
            state["notices"][copy] = member
    elif tool in ("move", "announce"):
        event = args["event"]
        events = state["events"]
        if event not in events:
            return "NOT_FOUND"
        if tool == "move":
            if events[event] != args["source"]:
                return "STALE"
            if args["target"] in events.values():
                return "OCCUPIED"
            events[event] = args["target"]
            state["announced"].pop(event, None)
        else:
            if events[event] != args["slot"]:
                return "DEPENDENCY"
            if event in state["announced"]:
                return "ALREADY_SENT"
            state["announced"][event] = args["slot"]
    else:
        raise AssertionError("unregistered write")
    return "OK"
