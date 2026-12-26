from pathlib import Path

from stateful_agent_lab.wire import read

ROOT = Path(__file__).resolve().parent.parent


def fixture(name):
    return tuple(read(ROOT / folder / (name + ".json")) for folder in ("cases", "oracles"))


def action(i, tool="inspect", args=None, key=None):
    step = {"id": f"c{i}", "tool": tool, "args": args or {}}
    if key is not None:
        step["key"] = key
    return step
