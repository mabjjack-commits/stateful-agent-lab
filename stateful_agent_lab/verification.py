"""Read-only verification for block-delete-v1 handoffs."""

from .evaluation import METRICS, score
from .reduction import MAX_BUDGET, _predicate, _signature, _summary, reduce_trace
from .wire import MAX_CALLS, Invalid, canonical, count, digest, require, shape

# Two input replays, one fresh replay per retained call and a bounded audit rerun.
MAX_CHECKS = 2 + MAX_CALLS + MAX_BUDGET
EXIT = {"consistent": 0, "invalid": 1, "unverified": 3}


def _subsequence(source, candidate):
    """Compare the entire parsed record, including supplied observations."""
    if source["answer"] != candidate["answer"]:
        return False
    remaining = iter(source["steps"])
    for retained in candidate["steps"]:
        if not any(canonical(step) == canonical(retained) for step in remaining):
            return False
    # Both inputs were scored against the same case and protocol version.
    return True


def _evidence(result):
    """Read witnesses from freshly simulated events, independent of the report."""
    calls = {e["id"]: e for e in result["events"]}
    for item in result["violations"]:
        event = calls.get(item["id"], {})
        yield (item["rule"], item["id"], event.get("tool"), event.get("code"),
               event.get("changed"), event.get("cached"))


def _keeps_failure(base, result, rule, at):
    if result["task_success"]:
        return False
    if rule is None:
        return (all(base[k] == result[k] for k in METRICS)
                and canonical(base["final_state"]) == canonical(result["final_state"])
                and tuple(_evidence(base)) == tuple(_evidence(result)))
    eligible = {event for event in _evidence(base)
                if event[0] == rule and (at is None or event[1] == at)}
    return not eligible.isdisjoint(_evidence(result))


def _header_error(report, base, reduced, predicate):
    """Check the handoff before spending any work on its search history."""
    shape(report, ("version", "algorithm", "scenario", "scenario_hash", "oracle_hash",
                   "predicate", "original", "reduced", "budget", "evaluations",
                   "attempts", "status", "one_minimal", "checked_singletons"), "report")
    count(report["version"], 1, 1, "report version")
    require(report["algorithm"] == "block-delete-v1", "E_SCHEMA", "unsupported algorithm")
    count(report["budget"], 1, MAX_BUDGET, "reduction budget")
    count(report["evaluations"], 1, report["budget"], "reduction evaluations")
    require(type(report["attempts"]) is list, "E_SCHEMA", "attempts must be an array")
    if len(report["attempts"]) + 1 != report["evaluations"]:
        return "evaluation_count_mismatch"
    if any(report[key] != base[key] for key in ("scenario", "scenario_hash", "oracle_hash")):
        return "binding_mismatch"
    if canonical(report["predicate"]) != canonical(predicate):
        return "predicate_mismatch"
    for key, result in (("original", base), ("reduced", reduced)):
        if canonical(report[key]) != canonical(_summary(result)):
            return key + "_summary_mismatch"

    ids = [e["id"] for e in reduced["events"]]
    checked = report["checked_singletons"]
    status = report["status"]
    claim = report["one_minimal"]
    if not ids:
        valid = status == "empty" and claim is None and checked == []
    elif status == "verified":
        valid = claim is True and checked == ids
    else:
        valid = (status == "budget_exhausted" and claim is None
                 and report["budget"] == report["evaluations"]
                 and type(checked) is list and len(checked) < len(ids)
                 and checked == ids[:len(checked)])
    return None if valid else "inconsistent_status"


def verify_reduction(case, oracle, original, candidate, report, *,
                     rule=None, at=None, budget=MAX_CHECKS):
    """Check deletion, failure preservation, singleton claims and the full audit.

    The recipient chooses the predicate. No assertion in the report selects
    weaker verification behavior or increases the caller's replay budget.
    """
    count(budget, 2, MAX_CHECKS, "verification budget")
    base = score(case, oracle, original)
    predicate = _predicate(_signature(base), rule, at)
    reduced = score(case, oracle, candidate)
    verdict = {
        "version": 1, "scenario_hash": base["scenario_hash"], "oracle_hash": base["oracle_hash"],
        "original_hash": base["trace_hash"], "candidate_hash": reduced["trace_hash"],
        "report_hash": digest(report), "predicate": predicate, "budget": budget,
        "evaluations": 2, "subsequence": _subsequence(original, candidate),
        "failure_preserved": _keeps_failure(base, reduced, rule, at),
        "audit_verified": False, "one_minimal": None, "singleton_checks": [],
    }

    def finish(status, reason):
        return {**verdict, "status": status, "reason": reason}

    if not verdict["subsequence"]:
        return finish("invalid", "not_a_deletion")
    if not verdict["failure_preserved"]:
        return finish("invalid", "failure_changed")
    error = _header_error(report, base, reduced, predicate)
    if error:
        return finish("invalid", error)

    # Enumerate directly, without using the reducer's block schedule, saved
    # trial outcomes or claimed list of previously checked IDs.
    steps = candidate["steps"]
    if report["one_minimal"] is True:
        for i, step in enumerate(steps):
            if verdict["evaluations"] >= budget:
                return finish("unverified", "singleton_budget_exhausted")
            verdict["evaluations"] += 1
            trial = dict(candidate, steps=steps[:i] + steps[i + 1:])
            try:
                outcome = score(case, oracle, trial)
            except Invalid as exc:
                if exc.code != "E_REPLAY":
                    raise
                result = "stale_observation"
            else:
                result = ("removable" if _keeps_failure(base, outcome, rule, at)
                          else "failure_changed")
            verdict["singleton_checks"].append({"id": step["id"], "outcome": result})
            if result == "removable":
                verdict["one_minimal"] = False
                verdict["removable_id"] = step["id"]
                return finish("invalid", "still_reducible")

    # Check every audit entry by reconstructing the deterministic search. A
    # dishonest count must never make us exceed the independent verification cap.
    remaining = budget - verdict["evaluations"]
    if remaining < report["evaluations"]:
        return finish("unverified", "audit_budget_exhausted")
    limit = min(remaining, report["budget"])
    actual, audit = reduce_trace(case, oracle, original, rule=rule, at=at, budget=limit)
    verdict["evaluations"] += audit["evaluations"]
    if audit["status"] != "budget_exhausted":
        # An already complete search is identical under any larger budget.
        audit["budget"] = report["budget"]
    if canonical(actual) != canonical(candidate) or canonical(report) != canonical(audit):
        return finish("invalid", "audit_mismatch")

    verdict["audit_verified"] = True
    verdict["reduction_status"] = audit["status"]
    if audit["one_minimal"] is True:
        verdict["one_minimal"] = True
        return finish("consistent", "single_deletions_verified")
    return finish("consistent", "no_minimality_claim")
