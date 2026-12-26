"""Cross-check deletion results independently of the reducer's search and predicates."""

import itertools
import random
import unittest
from copy import deepcopy
from unittest.mock import patch

from stateful_agent_lab.evaluation import score
from stateful_agent_lab.players import play
from stateful_agent_lab.reduction import reduce_trace
from stateful_agent_lab.wire import Invalid, digest, read
from tests.support import ROOT, action, fixture


def noisy():
    return read(ROOT / "examples/reduction/stock-noisy.jsonl", lines=True)


def witnesses(result):
    # Reconstruct the relevant facts independently, directly from simulator events.
    for item in result["violations"]:
        call = item["id"]
        event = next((e for e in result["events"] if e["id"] == call), {})
        yield (item["rule"], call, event.get("tool"), event.get("code"),
               event.get("changed"), event.get("cached"))


def preserves(base, result, rule=None, at=None):
    if result["task_success"]:
        return False
    if rule:
        allowed = {w for w in witnesses(base) if w[0] == rule and (at is None or w[1] == at)}
        return bool(allowed.intersection(witnesses(result)))
    # Compare full state values rather than relying on the reducer's state digest.
    return (result["final_state"] == base["final_state"]
            and result["answer_match"] == base["answer_match"]
            and result["protocol_ok"] == base["protocol_ok"]
            and result["state_match"] == base["state_match"]
            and list(witnesses(result)) == list(witnesses(base)))


def trial_result(case, oracle, trial):
    try:
        return score(case, oracle, trial)
    except Invalid as exc:
        if exc.code != "E_REPLAY":
            raise
        return None


class TestReduction(unittest.TestCase):
    def test_exhaustive_subsequences(self):
        """All 512 + 64 + 64 subsequences, two independent predicates per trace."""
        case, _ = fixture("calendar")
        calendar = play(case, "careful")
        calendar["steps"].insert(1, action(9))
        inputs = [
            ("stock", noisy(), "duplicate_effect", "c4", 5, 2),
            ("library", read(ROOT / "examples/library-early.json"), "out_of_order", "a1", 6, 1),
            ("calendar", calendar, "missing_fallback", "c1", 6, 1),
        ]
        count = 0
        for domain, original, rule, at, strict_size, focused_size in inputs:
            case, oracle = fixture(domain)
            base = score(case, oracle, original)
            valid = {}
            for mask in itertools.product([False, True], repeat=len(original["steps"])):
                steps = list(itertools.compress(original["steps"], mask))
                result = trial_result(case, oracle, dict(original, steps=steps))
                count += 1
                if result:
                    valid[tuple(step["id"] for step in steps)] = result
            for options, expected in (({}, strict_size), (dict(rule=rule, at=at), focused_size)):
                with self.subTest(domain=domain, options=options):
                    matching = {ids for ids, outcome in valid.items()
                                if preserves(base, outcome, **options)}
                    candidate, report = reduce_trace(case, oracle, original, **options)
                    ids = tuple(step["id"] for step in candidate["steps"])
                    self.assertIn(ids, matching)
                    self.assertEqual(min(map(len, matching)), expected)
                    self.assertEqual(len(ids), expected)  # Only for these small fixtures.
                    self.assertTrue(report["one_minimal"])
                    self.assertEqual(list(ids), report["checked_singletons"])
                    for i in range(len(ids)):
                        self.assertNotIn(ids[:i] + ids[i + 1:], matching)
        self.assertEqual(count, 640)

    def test_audit_reconstruction_and_invalid_observations(self):
        case, oracle = fixture("stock")
        original = noisy()
        baseline = score(case, oracle, original)
        candidate, report = reduce_trace(case, oracle, original)
        self.assertEqual(report["original"]["signature"], report["reduced"]["signature"])
        self.assertEqual(report["evaluations"], 26)
        cursor = original
        reasons = set()
        for entry in report["attempts"]:
            self.assertEqual(digest(cursor), entry["base_hash"])
            removed = entry["removed_ids"]
            start = [s["id"] for s in cursor["steps"]].index(removed[0])
            self.assertEqual([s["id"] for s in cursor["steps"][start:start + len(removed)]], removed)
            trial = dict(cursor, steps=[s for s in cursor["steps"] if s["id"] not in removed])
            self.assertEqual(digest(trial), entry["candidate_hash"])
            result = trial_result(case, oracle, trial)
            if result is None:
                self.assertEqual(entry["error"], "E_REPLAY")
                self.assertEqual(entry["reason"], "invalid_replay")
                self.assertFalse(entry["accepted"])
            else:
                self.assertEqual(entry["accepted"], preserves(baseline, result))
                self.assertEqual(entry["final_hash"], result["final_hash"])
            reasons.add(entry["reason"])
            if entry["accepted"]:
                cursor = trial
        self.assertEqual(cursor, candidate)
        self.assertEqual(reasons, {"invalid_replay", "signature_changed",
                                   "signature_preserved", "task_succeeded"})

    def test_budget_is_a_hard_cap_including_invalid_replays(self):
        case, oracle = fixture("stock")
        original = noisy()
        _, complete = reduce_trace(case, oracle, original)
        for budget in range(1, complete["evaluations"] + 1):
            with patch("stateful_agent_lab.reduction.score", wraps=score) as replay:
                candidate, report = reduce_trace(case, oracle, original, budget=budget)
                self.assertEqual(replay.call_count, budget)
            self.assertEqual(report["attempts"], complete["attempts"][:budget - 1])
            self.assertEqual(report["evaluations"], budget)
            self.assertTrue(preserves(score(case, oracle, original), score(case, oracle, candidate)))
            if budget == complete["evaluations"]:
                self.assertTrue(report["one_minimal"])
            else:
                self.assertEqual(report["status"], "budget_exhausted")
                self.assertIsNone(report["one_minimal"])
        for bad in [True, 0, -1, 2049, 1.2, "10"]:
            with self.assertRaisesRegex(Invalid, "E_SCHEMA"):
                reduce_trace(case, oracle, original, budget=bad)

    def test_task_success_and_absent_witness(self):
        case, oracle = fixture("stock")
        for name in ("careful", "silent"):
            with self.assertRaisesRegex(Invalid, "E_NO_FAILURE"):
                reduce_trace(case, oracle, play(case, name))
        for options in (dict(rule="outside_request"), dict(at="c4"),
                        dict(rule="duplicate_effect", at="c3")):
            with self.assertRaisesRegex(Invalid, "E_PREDICATE"):
                reduce_trace(case, oracle, noisy(), **options)

    def test_empty_and_irreducible(self):
        case, oracle = fixture("stock")
        claim = play(case, "answer-only")
        same, report = reduce_trace(case, oracle, claim)
        self.assertEqual(same, claim)
        self.assertEqual(report["status"], "empty")
        self.assertIsNone(report["one_minimal"])
        self.assertEqual(report["evaluations"], 1)
        failed = play(case, "reissue")
        same, report = reduce_trace(case, oracle, failed)
        self.assertEqual(same, failed)
        self.assertTrue(report["one_minimal"])
        self.assertEqual(report["checked_singletons"], [s["id"] for s in failed["steps"]])
        read_only = dict(claim, steps=[action(1)])
        reduced, report = reduce_trace(case, oracle, read_only, rule="missing_transfer")
        self.assertEqual(reduced, claim)
        self.assertEqual(report["status"], "empty")
        self.assertFalse(report["checked_singletons"])

    def test_reject_new_causes_at_original_id(self):
        # At c3 the original move fails with STALE. Removing c2 would change
        # c3 into an OCCUPIED failure at the same ID with the same tool_error rule.
        case, oracle = fixture("calendar")
        trace = play(case, "answer-only")
        trace["steps"] = [
            action(1, "snapshot"),
            action(2, "move", case["request"], "first"),
            action(3, "move", dict(case["request"], target="wed-10"), "second"),
        ]
        reduced, report = reduce_trace(case, oracle, trace, rule="tool_error", at="c3")
        self.assertEqual([s["id"] for s in reduced["steps"]], ["c2", "c3"])
        self.assertEqual(report["predicate"]["eligible"][0]["code"], "STALE")
        self.assertEqual(score(case, oracle, dict(trace, steps=trace["steps"][2:]))
                         ["events"][0]["code"], "OCCUPIED")

    def test_invalid_baseline_cannot_be_repaired(self):
        case, oracle = fixture("stock")
        for key, value, error in (("observation", None, "E_REPLAY"), ("id", "start", "E_DUPLICATE"),
                                  ("tool", "bad", "E_TOOL")):
            trace = noisy()
            trace["steps"][1][key] = value
            with self.assertRaisesRegex(Invalid, error):
                reduce_trace(case, oracle, trace)

    def test_seeded_random_deletion_properties(self):
        rng = random.Random(712803)
        for i in range(120):
            domain = rng.choice(["stock", "library", "calendar"])
            case, oracle = fixture(domain)
            trace = play(case, rng.choice(["blind", "reissue", "answer-only"]))
            # Insert actual reads, then independently choose which original
            # observations to keep. Every retained assertion remains binding.
            for n in range(rng.randint(0, case["max_calls"] - len(trace["steps"]))):
                trace["steps"].insert(rng.randrange(1 + len(trace["steps"])),
                                      action(20 + n, rng.choice(["inspect", "snapshot"])))
            for step in trace["steps"]:
                if rng.random() < 0.5:
                    step.pop("observation", None)
            original = deepcopy(trace)
            baseline = score(case, oracle, trace)
            if baseline["task_success"]:
                # A randomly inserted preflight read can repair the blind policy.
                with self.assertRaisesRegex(Invalid, "E_NO_FAILURE"):
                    reduce_trace(case, oracle, trace)
                continue
            selected = rng.choice(baseline["violations"])
            options = {} if i % 2 else dict(rule=selected["rule"], at=selected["id"])
            output, report = reduce_trace(case, oracle, trace, **options)
            self.assertEqual(trace, original)
            self.assertEqual((output, report), reduce_trace(case, oracle, trace, **options))
            self.assertEqual(report["reduced"]["trace_hash"], digest(output))
            ids = {s["id"] for s in output["steps"]}
            self.assertEqual(output, dict(trace, steps=[s for s in trace["steps"] if s["id"] in ids]))
            self.assertTrue(preserves(baseline, score(case, oracle, output), **options))
            self.assertNotEqual(report["status"], "budget_exhausted")
            steps = output["steps"]
            for k in range(len(steps)):
                trial = dict(output, steps=steps[:k] + steps[k + 1:])
                result = trial_result(case, oracle, trial)
                self.assertFalse(result and preserves(baseline, result, **options))

    def test_single_deletion_certificate_is_not_a_global_optimum(self):
        case, oracle = fixture("stock")
        trace = play(case, "answer-only")
        trace["steps"] = [action(i, "transfer", case["request"], "k") for i in range(4)]
        reduced, report = reduce_trace(case, oracle, trace, rule="write_before_read")
        self.assertEqual(report["reduced"]["ids"], ["c2", "c3"])
        self.assertTrue(report["one_minimal"])
        baseline = score(case, oracle, trace)
        for step in reduced["steps"]:
            outcome = score(case, oracle, dict(trace, steps=[step]))
            self.assertFalse(preserves(baseline, outcome, rule="write_before_read"))
        shorter = score(case, oracle, dict(trace, steps=trace["steps"][:1]))
        self.assertTrue(preserves(baseline, shorter, rule="write_before_read"))

    def test_maximum_length_and_multiple_eligible_witnesses(self):
        case, oracle = fixture("stock")
        case["max_calls"] = 32
        oracle["scenario_hash"] = digest(case)
        trace = play(case, "answer-only")
        trace["steps"] = [action(i, "transfer", case["request"], "k") for i in range(32)]
        # Every call is a distinct witness, so the strict signature cannot shrink.
        reduced, report = reduce_trace(case, oracle, trace)
        self.assertEqual(reduced, trace)
        self.assertEqual(report["checked_singletons"], [f"c{i}" for i in range(32)])
        self.assertTrue(report["one_minimal"])
        focused, selected = reduce_trace(case, oracle, trace, rule="write_before_read", at="c0")
        self.assertEqual(focused["steps"], trace["steps"][:1])
        self.assertTrue(selected["one_minimal"])
