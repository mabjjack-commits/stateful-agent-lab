"""Verify handoffs without relying on a reducer's stated verdict."""

import itertools
import unittest
from copy import deepcopy
from unittest.mock import patch

from stateful_agent_lab.evaluation import score
from stateful_agent_lab.players import play
from stateful_agent_lab.reduction import reduce_trace
from stateful_agent_lab.verification import MAX_CHECKS, verify_reduction
from stateful_agent_lab.wire import Invalid, read
from tests.support import ROOT, action, fixture
from tests.test_reduction import noisy, preserves, trial_result

FIXTURES = ROOT / "examples" / "verification"


class TestVerification(unittest.TestCase):
    def setUp(self):
        self.case, self.oracle = fixture("stock")
        self.original = noisy()
        self.candidate = read(FIXTURES / "candidate.json")
        self.report = read(FIXTURES / "report.json")

    def check(self, candidate, report, **options):
        return verify_reduction(self.case, self.oracle, self.original, candidate, report, **options)

    def test_legacy_bundle_and_input_immutability(self):
        before = deepcopy((self.case, self.oracle, self.original, self.candidate, self.report))
        result = self.check(self.candidate, self.report)
        self.assertEqual(result["status"], "consistent")
        self.assertTrue(result["one_minimal"])
        self.assertTrue(result["audit_verified"])
        self.assertEqual([e["id"] for e in result["singleton_checks"]], ["c1", "c2", "c3", "c4", "end"])
        self.assertIn("stale_observation", {e["outcome"] for e in result["singleton_checks"]})
        self.assertEqual(before, (self.case, self.oracle, self.original, self.candidate, self.report))
        self.assertEqual(result, self.check(self.candidate, self.report))

    def test_all_original_reduction_cutoffs(self):
        for n in range(1, 28):
            reduced, audit = reduce_trace(self.case, self.oracle, self.original, budget=n)
            result = self.check(reduced, audit, budget=2 + min(n, 26) + (5 if n >= 26 else 0))
            self.assertEqual(result["status"], "consistent")
            self.assertEqual(result["reduction_status"], "budget_exhausted" if n < 26 else "verified")
            self.assertIs(result["one_minimal"], None if n < 26 else True)

    def test_verifier_budget_is_independent_and_hard(self):
        for budget in range(2, 35):
            with patch("stateful_agent_lab.verification.score", wraps=score) as direct, \
                    patch("stateful_agent_lab.reduction.score", wraps=score) as search:
                result = self.check(self.candidate, self.report, budget=budget)
            self.assertEqual(direct.call_count + search.call_count, result["evaluations"])
            self.assertLessEqual(result["evaluations"], budget)
            if budget < 33:
                self.assertEqual(result["status"], "unverified")
                self.assertIsNone(result["one_minimal"])
                self.assertFalse(result["audit_verified"])
            else:
                self.assertEqual(direct.call_count, 7)
                self.assertEqual(search.call_count, 26)
                self.assertTrue(result["one_minimal"])
        for budget in (True, 0, 1, MAX_CHECKS + 1):
            with self.assertRaisesRegex(Invalid, "E_SCHEMA"):
                self.check(self.candidate, self.report, budget=budget)

    def test_dishonest_cost_cannot_exceed_cap_or_pass(self):
        report = dict(self.report, evaluations=1, attempts=[])
        result = self.check(self.candidate, report, budget=8)
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["reason"], "audit_mismatch")
        self.assertEqual(result["evaluations"], 8)
        self.assertIsNone(result["one_minimal"])

    def test_explicit_rule_and_id_cannot_be_downgraded(self):
        target = dict(rule="duplicate_effect", at="c4")
        candidate, audit = reduce_trace(self.case, self.oracle, self.original, **target)
        result = self.check(candidate, audit, **target)
        self.assertTrue(result["one_minimal"])
        self.assertEqual(result["evaluations"], 19)
        self.assertEqual(self.check(candidate, audit)["reason"], "failure_changed")
        self.assertEqual(self.check(candidate, audit, rule="duplicate_effect")["reason"],
                         "predicate_mismatch")
        with self.assertRaisesRegex(Invalid, "E_PREDICATE"):
            self.check(candidate, audit, rule="duplicate_effect", at="c2")
        with self.assertRaisesRegex(Invalid, "E_PREDICATE"):
            self.check(candidate, audit, at="c4")
        # Same domain, valid subsequence, but the offending write is gone.
        unrelated = dict(candidate, steps=candidate["steps"][:1])
        self.assertEqual(self.check(unrelated, audit, **target)["reason"], "failure_changed")

    def test_identical_score_is_insufficient(self):
        edited = read(FIXTURES / "edited-call.json")
        no_observation = deepcopy(self.candidate)
        del no_observation["steps"][0]["observation"]
        changed_reader = deepcopy(self.candidate)
        changed_reader["steps"][0]["tool"] = "snapshot"
        renamed = deepcopy(self.candidate)
        renamed["steps"][0]["id"] = "altered"
        for candidate in (edited, no_observation, changed_reader, renamed):
            result = self.check(candidate, self.report)
            self.assertTrue(result["failure_preserved"])
            self.assertEqual(result["reason"], "not_a_deletion")
        changed_answer = dict(self.candidate, answer="edited")
        self.assertFalse(self.check(changed_answer, self.report)["subsequence"])
        reordered = deepcopy(self.original)
        reordered["steps"][:2] = reversed(reordered["steps"][:2])
        self.assertFalse(self.check(reordered, self.report)["subsequence"])

    def test_partial_claim_gets_an_independent_counterexample(self):
        partial = read(FIXTURES / "partial.json")
        forgery = read(FIXTURES / "false-minimal.json")
        with patch("stateful_agent_lab.verification.reduce_trace",
                   side_effect=AssertionError("must find removable ID before rerunning search")):
            result = self.check(partial, forgery)
        self.assertIs(result["one_minimal"], False)
        self.assertEqual(result["reason"], "still_reducible")
        self.assertEqual(result["removable_id"], "start")
        trial = dict(partial, steps=partial["steps"][1:])
        base = score(self.case, self.oracle, self.original)
        self.assertTrue(preserves(base, score(self.case, self.oracle, trial)))

    def test_report_mutations_fail_closed(self):
        for key, value in (
            ("scenario_hash", "0" * 64), ("oracle_hash", None), ("scenario", "other"),
            ("original", {}), ("reduced", []), ("predicate", {"mode": "rule"}),
            ("evaluations", 25), ("status", "budget_exhausted"), ("one_minimal", 1),
            ("checked_singletons", ["c4"]), ("attempts", list(reversed(self.report["attempts"]))),
        ):
            with self.subTest(field=key):
                result = self.check(self.candidate, dict(self.report, **{key: value}))
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["audit_verified"])
        for key, value in (("accepted", 0), ("reason", "fabricated"), ("removed_ids", []),
                           ("candidate_hash", None), ("extra", 0)):
            report = deepcopy(self.report)
            report["attempts"][0][key] = value
            self.assertEqual(self.check(self.candidate, report)["reason"], "audit_mismatch")
        forged = read(FIXTURES / "forged-signature.json")
        self.assertEqual(self.check(self.candidate, forged)["reason"], "reduced_summary_mismatch")

    def test_invalid_inputs_and_empty_trace(self):
        for bad in (None, [], {}, dict(self.report, version=True), dict(self.report, budget=0),
                    dict(self.report, algorithm="unknown"), dict(self.report, evaluations=True),
                    dict(self.report, budget=2049), dict(self.report, attempts="trace"),
                    dict(self.report, extra="ignored")):
            with self.assertRaisesRegex(Invalid, "E_SCHEMA"):
                self.check(self.candidate, bad)
        candidate = deepcopy(self.candidate)
        candidate["steps"][0]["observation"]["code"] = "BUSY"
        with self.assertRaisesRegex(Invalid, "E_REPLAY"):
            self.check(candidate, self.report)
        with self.assertRaisesRegex(Invalid, "E_BINDING"):
            self.check(dict(candidate, scenario_hash="wrong"), self.report)
        with self.assertRaisesRegex(Invalid, "E_NO_FAILURE"):
            verify_reduction(self.case, self.oracle, play(self.case, "careful"), candidate, self.report)
        empty = play(self.case, "answer-only")
        reduced, audit = reduce_trace(self.case, self.oracle, empty)
        result = verify_reduction(self.case, self.oracle, empty, reduced, audit, budget=3)
        self.assertEqual(result["status"], "consistent")
        self.assertEqual(result["reduction_status"], "empty")
        self.assertIsNone(result["one_minimal"])

    def test_all_small_subsequences_against_independent_oracle(self):
        calendar, _ = fixture("calendar")
        fallback = play(calendar, "careful")
        fallback["steps"].insert(1, action(9))
        cases = [
            ("stock", self.original, "duplicate_effect", "c4"),
            ("library", read(ROOT / "examples/library-early.json"), "out_of_order", "a1"),
            ("calendar", fallback, "missing_fallback", "c1"),
        ]
        count = 0
        for name, source, rule, at in cases:
            case, oracle = fixture(name)
            base = score(case, oracle, source)
            for options in ({}, dict(rule=rule, at=at)):
                accepted, audit = reduce_trace(case, oracle, source, **options)
                matching = set()
                for mask in itertools.product([0, 1], repeat=len(source["steps"])):
                    count += 1
                    steps = list(itertools.compress(source["steps"], mask))
                    trial = dict(source, steps=steps)
                    scored = trial_result(case, oracle, trial)
                    if scored is None:
                        with self.assertRaisesRegex(Invalid, "E_REPLAY"):
                            verify_reduction(case, oracle, source, trial, audit, **options)
                        continue
                    expected = preserves(base, scored, **options)
                    result = verify_reduction(case, oracle, source, trial, audit, **options)
                    self.assertTrue(result["subsequence"])
                    self.assertEqual(result["failure_preserved"], expected)
                    if expected:
                        matching.add(tuple(s["id"] for s in steps))
                    self.assertEqual(result["status"] == "consistent", trial == accepted)
                ids = tuple(s["id"] for s in accepted["steps"])
                self.assertIn(ids, matching)
                for i in range(len(ids)):
                    self.assertNotIn(ids[:i] + ids[i + 1:], matching)
        self.assertEqual(count, 1280)
