"""Lose one reply after SQLite commits, then cross-check the retry with Lab."""

import argparse
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from stateful_agent_lab.evaluation import score
from stateful_agent_lab.reduction import reduce_trace, write_bundle
from stateful_agent_lab.verification import verify_reduction
from stateful_agent_lab.wire import canonical, digest, read

from .inventory import initialize, snapshot, transfer

ROOT = Path(__file__).resolve().parents[2]


class LostReply(TimeoutError):
    """Only our post-commit injection triggers the demonstration retry."""


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


class Session:
    """The client sees observations only. Keep the SQL audit separate."""

    def __init__(self, path, case):
        self.path = path
        initialize(path, case["initial"]["bins"])
        self.lose_reply = True
        self.steps = []
        self.audit = [snapshot(path)]

    def dispatch(self, tool, args, key):
        if tool == "inspect":
            return {"code": "OK", "data": {"bins": snapshot(self.path)["bins"]}}
        check(tool == "transfer", "unsupported operation")
        code = transfer(self.path, key, **args)
        if self.lose_reply and code == "OK":
            # The transaction has committed and the connection has closed.
            self.lose_reply = False
            raise LostReply("dropped acknowledgement")
        return {"code": code, "data": {}}

    def call(self, action):
        try:
            reply = self.dispatch(action["tool"], action["args"], action.get("key"))
        except LostReply:
            reply = {"code": "TIMEOUT", "data": {}}
        self.steps.append({**action, "observation": reply})
        self.audit.append(snapshot(self.path))
        return reply

    def trace(self, case, answer):
        return {"version": 1, "scenario_hash": digest(case), "steps": self.steps,
                "answer": answer}


def client(call, request, *, stable):
    """Two runs differ only in which key the client sends after a timeout."""
    def inspect(label):
        call({"id": label, "tool": "inspect", "args": {}})

    inspect("open")
    inspect("refresh")
    action = {"id": "send", "tool": "transfer", "args": request, "key": "restock"}
    reply = call(action)
    if reply["code"] == "TIMEOUT":
        key = action["key"] if stable else "restock-retry"
        reply = call({**action, "id": "retry", "key": key})
    check(reply["code"] == "OK", "transfer did not return success")
    inspect("check")
    inspect("close")
    return f"moved {request['quantity']} to {request['target']}"


def cross_check(case, oracle, trace, audit):
    """Require agreement even when the last read or final answer hides a bug."""
    result = score(case, oracle, trace)
    check(result["checked_observations"] == result["calls"] == len(audit) - 1,
          "incomplete capture")
    check(canonical(audit[0]) == canonical({**case["initial"], "receipts": {}}),
          "wrong initial database")
    receipts = {}
    for event, actual in zip(result["events"], audit[1:]):
        if event["changed"]:
            receipts[event["key"]] = event["args"]
        check(digest({"bins": actual["bins"]}) == event["after"] and
              canonical(receipts) == canonical(actual["receipts"]),
              f"SQLite disagrees with Lab after {event['id']}")
    return result


def run(folder):
    case = read(ROOT / "cases/stock.json")
    oracle = read(ROOT / "oracles/stock.json")
    lines = []
    files = {}
    for name, stable in (("unsafe", False), ("fixed", True)):
        session = Session(folder / (name + ".db"), case)
        answer = client(session.call, case["request"], stable=stable)
        trace = session.trace(case, answer)
        result = cross_check(case, oracle, trace, session.audit)
        check(result["answer_match"] and result["task_success"] is stable and
              result["state_match"] is stable and result["cache_hits"] == int(stable),
              f"unexpected outcome for {name}")
        if not stable:
            check({"rule": "duplicate_effect", "id": "retry"} in result["violations"],
                  "missing duplicate effect")
        files[name + ".json"] = trace
        files[name + "-sqlite.json"] = session.audit
        bins = session.audit[-1]["bins"]
        lines.append(f"{name:6}  {answer}  loft={bins['loft']} stall={bins['stall']} "
                     f"shed={bins['shed']} receipts={len(session.audit[-1]['receipts'])} "
                     f"task_success={result['task_success']}")

    original = files["unsafe.json"]
    candidate, report = reduce_trace(case, oracle, original)
    verdict = verify_reduction(case, oracle, original, candidate, report)
    check(verdict["status"] == "consistent" and verdict["one_minimal"] is True,
          "reduction not verified")
    # Re-execute the retained actions on a third fresh database. Do not feed
    # the recorded observations back as responses.
    replay = Session(folder / "replay.db", case)
    for step in candidate["steps"]:
        replay.call({k: v for k, v in step.items() if k != "observation"})
    check(canonical(replay.steps) == canonical(candidate["steps"]), "SQL replay changed")
    cross_check(case, oracle, candidate, replay.audit)
    files["reduced-sqlite.json"] = replay.audit
    files["verification.json"] = verdict
    lines.append(f"duplicate_effect@retry  {len(original['steps'])} -> {len(replay.steps)} "
                 "calls  1-minimal (full signature)  SQLite replay matched")
    return lines, files, candidate, report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", nargs="?", type=Path, help="new evidence directory")
    args = parser.parse_args()
    try:
        with TemporaryDirectory() as tmp:
            lines, files, candidate, report = run(Path(tmp))
        if args.output is not None:
            args.output.mkdir(mode=0o700)
            for name, obj in files.items():
                with (args.output / name).open("x", encoding="utf-8") as stream:
                    stream.write(canonical(obj) + "\n")
            write_bundle(args.output / "reduced", candidate, report)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1, f"sqlite_retry failed: {ascii(str(exc))}\n")
    print(*lines, sep="\n")


if __name__ == "__main__":
    main()
