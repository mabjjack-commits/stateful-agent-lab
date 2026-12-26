"""Delete whole calls while preserving a selected, replayed failure."""

from copy import deepcopy
from pathlib import Path

from .evaluation import METRICS, score
from .wire import Invalid, canonical, count, digest, identifier, require

DEFAULT_BUDGET = 256
MAX_BUDGET = 2048


def _signature(result):
    """Distinguish the same violation on different calls or tool responses."""
    events = {event["id"]: event for event in result["events"]}
    witnesses = []
    for violation in result["violations"]:
        witness = violation.copy()
        if witness["id"] is not None:
            event = events[witness["id"]]
            witness.update({k: event[k] for k in ("tool", "code", "changed", "cached")})
        witnesses.append(witness)
    return {**{key: result[key] for key in METRICS + ("final_hash",)},
            "witnesses": witnesses}


def _predicate(original, rule, at):
    require(not original["task_success"], "E_NO_FAILURE", "original task succeeded")
    if rule is None:
        require(at is None, "E_PREDICATE", "--at requires --rule")
        return {"mode": "signature", "signature": original}
    identifier(rule, "rule")
    if at is not None:
        identifier(at, "call id")
    matches = [w for w in original["witnesses"]
               if w["rule"] == rule and (at is None or w["id"] == at)]
    require(matches, "E_PREDICATE", "original trace has no matching violation")
    return {"mode": "rule", "rule": rule, "at": at, "eligible": matches}


def _decision(predicate, signature):
    if signature["task_success"]:
        return False, "task_succeeded", []
    if predicate["mode"] == "rule":
        if any(w in signature["witnesses"] for w in predicate["eligible"]):
            return True, "witness_preserved", []
        return False, "original_witness_missing", []
    changed = [k for k, v in predicate["signature"].items() if signature[k] != v]
    if changed:
        return False, "signature_changed", changed
    return True, "signature_preserved", []


def _summary(result):
    keys = ("trace_hash", "calls", "checked_observations", "commits", "cache_hits")
    return {**{key: result[key] for key in keys}, "signature": _signature(result),
            "ids": [event["id"] for event in result["events"]]}


def _blocks(size):
    """Disjoint contiguous blocks, then every singleton from left to right."""
    width = (size + 1) // 2
    while width:
        for lo in range(0, size, width):
            hi = min(lo + width, size)
            if width > 1 and hi - lo == 1:
                continue  # The singleton pass covers this tail.
            yield lo, hi
        width //= 2


def _trial(case, oracle, current, candidate, removed, predicate):
    entry = {"base_hash": current["trace_hash"], "candidate_hash": digest(candidate),
             "removed_ids": [step["id"] for step in removed]}
    try:
        result = score(case, oracle, candidate)
    except Invalid as exc:
        # A surviving observation may be stale. Never strip or rewrite it.
        if exc.code != "E_REPLAY":
            raise
        entry.update(accepted=False, reason="invalid_replay", error=exc.code,
                     detail=exc.detail)
        return entry, None
    accepted, reason, changed = _decision(predicate, _signature(result))
    entry.update(accepted=accepted, reason=reason, final_hash=result["final_hash"])
    if changed:
        entry["changed_fields"] = changed
    return entry, result


def reduce_trace(case, oracle, trace, *, rule=None, at=None, budget=DEFAULT_BUDGET):
    """Return (candidate trace, audit report). The baseline costs one evaluation."""
    count(budget, 1, MAX_BUDGET, "budget")
    candidate = deepcopy(trace)
    original = current = score(case, oracle, candidate)
    predicate = _predicate(_signature(original), rule, at)
    attempts = []
    verified_ids = []
    status = "empty"
    while candidate["steps"]:
        steps = candidate["steps"]
        verified_ids = []
        for lo, hi in _blocks(len(steps)):
            if 1 + len(attempts) >= budget:
                status = "budget_exhausted"
                break
            trial = {**candidate, "steps": steps[:lo] + steps[hi:]}
            entry, result = _trial(case, oracle, current, trial, steps[lo:hi], predicate)
            attempts.append(entry)
            if entry["accepted"]:
                candidate, current = trial, result
                # A deletion can change the effect of every other deletion.
                # Only the final candidate's own singleton pass is a certificate.
                verified_ids = []
                break
            if hi == lo + 1:
                verified_ids.append(steps[lo]["id"])
        else:
            if verified_ids != [s["id"] for s in steps]:
                raise AssertionError("incomplete final singleton pass")
            status = "verified"
            break
        if status == "budget_exhausted":
            break

    report = {
        "version": 1, "algorithm": "block-delete-v1", "scenario": original["scenario"],
        "scenario_hash": original["scenario_hash"], "oracle_hash": original["oracle_hash"],
        "predicate": predicate, "original": _summary(original), "reduced": _summary(current),
        "budget": budget, "evaluations": 1 + len(attempts), "attempts": attempts,
        "status": status, "one_minimal": True if status == "verified" else None,
        "checked_singletons": verified_ids,
    }
    return candidate, report


def write_bundle(output, trace, report):
    """Reserve a fresh directory. No existing file is opened for writing."""
    folder = Path(output)
    try:
        folder.mkdir(mode=0o700, parents=False, exist_ok=False)
        for name, obj in (("trace.json", trace), ("report.json", report)):
            with (folder / name).open("x", encoding="utf-8") as stream:
                stream.write(canonical(obj) + "\n")
    except FileExistsError as exc:
        raise Invalid("E_OUTPUT", "output must be a new directory") from exc
    except OSError as exc:
        raise Invalid("E_OUTPUT", "cannot create bundle, check for incomplete output") from exc
