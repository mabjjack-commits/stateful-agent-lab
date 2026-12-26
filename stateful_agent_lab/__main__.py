"""Command-line entry point. All output goes to stdout or stderr."""

import argparse
import json
import sys
from pathlib import Path

from .engine import validate_case
from .players import POLICIES, play
from .wire import Invalid, canonical, digest, read


def summary(rows):
    from .evaluation import METRICS
    print("Scenario        Policy       Answer State Rules Task  Calls Writes Hits  Issues")
    for row in rows:
        marks = ["yes" if row[m] else "no" for m in METRICS]
        rules = ", ".join(dict.fromkeys(p["rule"] for p in row["violations"]))
        print(f"{row['scenario']:<15} {row.get('policy', 'trace'):<12} "
              f"{marks[0]:<6} {marks[1]:<5} {marks[2]:<5} {marks[3]:<5} "
              f"{row['calls']:>5} {row['commits']:>6} {row['cache_hits']:>4}  {rules}".rstrip())


def display(report, as_json):
    if as_json:
        print(json.dumps(report, sort_keys=True, indent=2))
    elif "sweep" in report:
        from .evaluation import METRICS
        print("Scenario        Policy       Runs Answer State Rules Task  First failing schedule")
        for row in report["sweep"]:
            witness = row["first_failure"]
            cause = "-"
            if witness:
                case = witness["scenario"]
                cause = canonical({k: case[k] for k in ("unavailable", "faults")})
            counts = " ".join(f"{row['totals'][k]:>5}" for k in METRICS)
            print(f"{row['scenario']:<15} {row['policy']:<12} {row['schedules']:>4} "
                  f"{counts}  {cause}")
        print(f"{report['episodes']} synthetic episodes")
    elif "rows" in report:
        summary(report["rows"])
        print(f"\n{report['episodes']} synthetic episodes")
        print("  ".join(f"{k}={v}" for k, v in report["totals"].items()))
    else:
        summary([report])
        for event in report["events"]:
            effect = "commit" if event["changed"] else "cache" if event["cached"] else "-"
            print(f"  {event['id']:<6} {event['tool']:<10} {event['code']:<14} {effect:<7} "
                  f"{event['before'][:10]} -> {event['after'][:10]}")
        print(f"Observations verified: {report['checked_observations']}/{report['calls']}")
        print("Final:   ", canonical(report["final_state"]))
        print("Expected:", canonical(report["expected_state"]))


class CommandParser(argparse.ArgumentParser):
    """Reject repeated options before argparse can overwrite a previous value."""

    def __init__(self, *args, **kwargs):
        self._single_use = {}
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def add_argument(self, *names, **kwargs):
        action = super().add_argument(*names, **kwargs)
        if kwargs.get("action") != "append":
            for name in action.option_strings:
                self._single_use[name] = action.dest
        return action

    def parse_known_args(self, args=None, namespace=None):
        # argparse invokes this on the selected subparser as well. Only inspect
        # option names. Values after '=' and filenames after '--' are data.
        tokens = list(sys.argv[1:] if args is None else args)
        seen = set()
        for token in tokens:
            if token == "--":
                break
            # The sole short switch is -h. Do not let argparse expand -hh
            # and exit successfully on the first help action.
            if token.startswith("-hh"):
                self.error("-h may only be specified once")
            name = token.partition("=")[0]
            dest = self._single_use.get(name)
            if dest is None:
                continue
            if dest in seen:
                self.error(f"{name} may only be specified once")
            seen.add(dest)
        return super().parse_known_args(tokens, namespace)


def parser():
    cli = CommandParser(prog="python3 -m stateful_agent_lab")
    sub = cli.add_subparsers(dest="command", required=True)
    for command, description in (
        ("fingerprint", "validate a scenario and print its SHA-256"),
        ("play", "run a scripted policy without loading labels"),
        ("reduce", "shrink a failing trace into a new output directory"),
        ("verify-reduction", "check a reduction bundle without writing any files"),
        ("score", "replay a JSON or .jsonl trace against an oracle"),
        ("sweep", "enumerate bounded tool outage and fault schedules"),
        ("compare", "run all bundled scenarios and policies"),
    ):
        child = sub.add_parser(command, help=description)
        if command not in ("compare", "sweep"):
            child.add_argument("scenario")
        if command == "play":
            child.add_argument("--policy", choices=POLICIES, default="careful")
            child.add_argument("--jsonl", action="store_true")
        if command in ("score", "reduce", "verify-reduction"):
            child.add_argument("oracle")
            if command == "verify-reduction":
                child.add_argument("trace", metavar="original", help="original failing trace file")
            else:
                child.add_argument("trace")
        if command == "reduce":
            child.add_argument("--output", required=True, help="new directory for trace and report")
            child.add_argument("--rule", help="keep one original violation, allow other changes")
            child.add_argument("--at", help="require this original call ID with --rule")
            child.add_argument("--budget", type=int,
                               help="1..2048 evaluations including baseline (default 256)")
        if command == "verify-reduction":
            child.add_argument("candidate", help="reduced trace file")
            child.add_argument("report", help="reduction report JSON file")
            child.add_argument("--rule", help="expected rule, default is the full signature")
            child.add_argument("--at", help="expected original call ID with --rule")
            child.add_argument("--budget", type=int,
                               help="verification replay limit including audit (2..2082)")
        if command == "score":
            child.add_argument("--require-success", action="store_true",
                               help="exit 1 on a valid but unsuccessful episode")
        if command in ("score", "compare", "sweep", "reduce", "verify-reduction"):
            child.add_argument("--json", action="store_true")
    return cli


def run_reduction(args, case, oracle, trace):
    from .reduction import DEFAULT_BUDGET, reduce_trace, write_bundle
    budget = DEFAULT_BUDGET if args.budget is None else args.budget
    reduced, report = reduce_trace(case, oracle, trace, rule=args.rule, at=args.at, budget=budget)
    write_bundle(args.output, reduced, report)
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        before, after = report["original"], report["reduced"]
        print(f"Calls {before['calls']} -> {after['calls']}    "
              f"Evaluations {report['evaluations']}/{budget}    "
              f"Predicate {args.rule or 'signature'}")
        print("Kept calls:", ", ".join(after["ids"]) or "(empty)")
        for label, item in (("Original", before), ("Reduced", after)):
            signature = item["signature"]
            rules = [w["rule"] + "@" + (w["id"] or "episode") for w in signature["witnesses"]]
            print(f"{label} {signature['final_hash'][:12]}  {', '.join(rules)}")
        if args.rule:
            print("Rule mode allows changes to other violations and the final state.")
        messages = {
            "verified": "1-minimal for this predicate. All single deletions checked.",
            "budget_exhausted": "Budget exhausted. Current candidate only.",
            "empty": "Empty candidate. No calls to test.",
        }
        print(messages[report["status"]])
        # The bundle is already committed. Escape only the display path if the
        # output stream cannot represent it, leaving the filesystem path intact.
        path = args.output
        try:
            path.encode(sys.stdout.encoding or "utf-8")
        except UnicodeEncodeError:
            path = json.dumps(path, ensure_ascii=True)
        print("Saved trace.json and report.json in", path)
    return 0


def run_verification(args, case, oracle, trace):
    from .verification import EXIT, MAX_CHECKS, verify_reduction
    candidate = read(args.candidate, lines=Path(args.candidate).suffix.lower() == ".jsonl")
    report = read(args.report)
    budget = MAX_CHECKS if args.budget is None else args.budget
    result = verify_reduction(case, oracle, trace, candidate, report,
                              rule=args.rule, at=args.at, budget=budget)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"{result['status']}  {result['reason']}  "
              f"Evaluations {result['evaluations']}/{budget}")
        print(f"Subsequence {result['subsequence']}    Failure preserved {result['failure_preserved']}"
              f"    Audit verified {result['audit_verified']}")
        if result["one_minimal"] is True:
            print("1-minimal for this predicate. Shorter alternatives may exist.")
        elif result["one_minimal"] is False:
            print("Removable call:", result["removable_id"])
        elif result["status"] == "consistent":
            print("No minimality claim. Reduction status:", result["reduction_status"])
        else:
            print("Minimality unverified.")
    return EXIT[result["status"]]


def main():
    args = parser().parse_args()
    try:
        if args.command in ("compare", "sweep"):
            from .experiment import compare, sweep
            display(compare() if args.command == "compare" else sweep(), args.json)
            return 0
        case = read(args.scenario)
        validate_case(case)
        if args.command == "fingerprint":
            print(digest(case))
        elif args.command == "play":
            trace = play(case, args.policy)
            if args.jsonl:
                print(canonical({"version": 1, "scenario_hash": trace["scenario_hash"]}))
                for step in trace["steps"]:
                    print(canonical(step))
                print(canonical({"answer": trace["answer"]}))
            else:
                print(json.dumps(trace, indent=2, sort_keys=True, ensure_ascii=False))
        else:
            from .evaluation import score
            trace = read(args.trace, lines=Path(args.trace).suffix.lower() == ".jsonl")
            oracle = read(args.oracle)
            if args.command == "reduce":
                return run_reduction(args, case, oracle, trace)
            if args.command == "verify-reduction":
                return run_verification(args, case, oracle, trace)
            result = score(case, oracle, trace)
            display(result, args.json)
            if args.require_success and not result["task_success"]:
                return 1
    except Invalid as exc:
        print(canonical({"error": exc.code, "detail": exc.detail}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
