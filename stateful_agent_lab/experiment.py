"""Bundled controls and a bounded, deterministic fault-injection experiment."""

from copy import deepcopy
from itertools import product
from pathlib import Path

from .domains import READS, WRITES
from .evaluation import METRICS, score, validate_oracle
from .engine import validate_case
from .players import POLICIES, play
from .wire import digest, read

ROOT = Path(__file__).resolve().parent.parent
CASES = ("library", "stock", "calendar")
QUEUES = ((), ("BUSY",), ("TIMEOUT",), ("BUSY", "BUSY"), ("BUSY", "TIMEOUT"))


def bundled():
    for domain in CASES:
        case = read(ROOT / "cases" / f"{domain}.json")
        oracle = read(ROOT / "oracles" / f"{domain}.json")
        validate_case(case)
        validate_oracle(case, oracle)
        yield case, oracle


def compare():
    rows = []
    for case, oracle in bundled():
        for policy in POLICIES:
            result = score(case, oracle, play(case, policy))
            fields = ("scenario", "scenario_hash", "trace_hash", "calls", "commits",
                      "cache_hits", "violations") + METRICS
            rows.append({"policy": policy, **{k: result[k] for k in fields}})
    totals = {metric: sum(row[metric] for row in rows) for metric in METRICS}
    totals["answer_without_state"] = sum(
        row["answer_match"] and not row["state_match"] for row in rows)
    totals["state_without_protocol"] = sum(
        row["state_match"] and not row["protocol_ok"] for row in rows)
    return {"version": 1, "episodes": len(rows), "totals": totals, "rows": rows}


def variants(case):
    writes = WRITES[case["domain"]]
    for off in (None, *READS):
        for queues in product(QUEUES, repeat=len(writes)):
            scenario = deepcopy(case)
            scenario["unavailable"] = [off] if off else []
            scenario["faults"] = {tool: list(queue) for tool, queue in zip(writes, queues)
                                  if queue}
            yield scenario


def _cost(case):
    return len(case["unavailable"]) + sum(map(len, case["faults"].values()))


def sweep():
    """Keep at most one minimal-cost failing witness per domain and policy."""
    rows = []
    for case, oracle in bundled():
        schedules = sorted(variants(case), key=_cost)
        for policy in POLICIES:
            totals = dict.fromkeys(METRICS, 0)
            witness = None
            for scenario in schedules:
                # Only availability and fault schedule vary. Keep the same goal.
                bound = {**oracle, "scenario_hash": digest(scenario)}
                trace = play(scenario, policy)
                result = score(scenario, bound, trace)
                for field in METRICS:
                    totals[field] += int(result[field])
                if not result["task_success"] and witness is None:
                    witness = {"scenario": scenario, "oracle": bound, "trace": trace,
                               "violations": result["violations"]}
            rows.append({"scenario": case["id"], "policy": policy,
                         "schedules": len(schedules), "totals": totals,
                         "first_failure": witness})
    return {"version": 1, "episodes": sum(r["schedules"] for r in rows), "sweep": rows}
