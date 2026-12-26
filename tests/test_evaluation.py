import unittest

from stateful_agent_lab.evaluation import score
from stateful_agent_lab.experiment import bundled, compare, sweep, variants
from stateful_agent_lab.players import POLICIES, play
from stateful_agent_lab.wire import Invalid, digest, read
from tests.support import ROOT, action, fixture


class TestEvaluation(unittest.TestCase):
    def test_control_matrix(self):
        result = compare()
        self.assertEqual(result["episodes"], 21)
        self.assertEqual(result["totals"], {
            "answer_match": 18, "state_match": 16, "protocol_ok": 10,
            "task_success": 10, "answer_without_state": 5, "state_without_protocol": 6,
        })
        for row in result["rows"]:
            with self.subTest(row=row):
                policy = row["policy"]
                self.assertEqual(row["answer_match"], policy != "silent")
                self.assertEqual(row["task_success"], policy in ("resend", "silent", "careful")
                                 or (policy == "impatient" and row["scenario"] == "lantern-shift"))

    def test_same_effect_different_receipt(self):
        case, oracle = fixture("stock")
        ok = score(case, oracle, play(case, "careful"))
        abandoned = score(case, oracle, play(case, "impatient"))
        double = score(case, oracle, play(case, "reissue"))
        self.assertEqual(ok["final_hash"], abandoned["final_hash"])
        self.assertNotEqual(double["final_hash"], ok["final_hash"])
        self.assertEqual(ok["cache_hits"], 1)
        self.assertEqual(double["commits"], 2)
        self.assertIn({"rule": "missing_exact_retry", "id": "c2"}, abandoned["violations"])
        self.assertIn({"rule": "duplicate_effect", "id": "c4"}, double["violations"])

    def test_out_of_order_before_repair(self):
        case, oracle = fixture("library")
        trace = read(ROOT / "examples" / "library-early.json")
        result = score(case, oracle, trace)
        self.assertTrue(result["state_match"])
        self.assertFalse(result["task_success"])
        self.assertEqual(result["checked_observations"], 0)
        self.assertEqual(result["events"][1]["code"], "DEPENDENCY")
        self.assertIn({"rule": "out_of_order", "id": "a1"}, result["violations"])

    def test_outside_request_even_if_undone(self):
        case, oracle = fixture("stock")
        trace = play(case, "careful")
        first = dict(source="shed", target="stall", quantity=1)
        back = dict(source="stall", target="shed", quantity=1)
        trace["steps"][-1:-1] = [action(8, "transfer", first, "a"), action(9, "transfer", back, "b")]
        result = score(case, oracle, trace)
        self.assertTrue(result["state_match"])
        self.assertFalse(result["task_success"])
        rules = [v["rule"] for v in result["violations"]]
        self.assertEqual(rules.count("outside_request"), 2)
        self.assertNotIn("duplicate_effect", rules)

    def test_fallback_must_be_immediate(self):
        case, oracle = fixture("calendar")
        trace = play(case, "careful")
        trace["steps"].insert(1, action(9))
        result = score(case, oracle, trace)
        self.assertTrue(result["state_match"])
        self.assertEqual(result["violations"], [{"rule": "missing_fallback", "id": "c1"}])

    def test_retry_cannot_be_delayed_or_skipped(self):
        case, oracle = fixture("stock")
        trace = play(case, "careful")
        trace["steps"].insert(2, action(8))
        result = score(case, oracle, trace)
        self.assertTrue(result["state_match"])
        self.assertEqual(result["violations"], [{"rule": "missing_exact_retry", "id": "c2"}])

    def test_observations_are_assertions_not_inputs(self):
        case, oracle = fixture("stock")
        good = play(case, "careful")
        for i in range(len(good["steps"])):
            trace = play(case, "careful")
            trace["steps"][i]["observation"]["code"] = "FORGED"
            with self.assertRaisesRegex(Invalid, "E_REPLAY"):
                score(case, oracle, trace)
        case["initial"]["bins"]["shed"] = 1
        oracle["expected"]["bins"]["shed"] = 1
        oracle["scenario_hash"] = digest(case)
        trace = play(case, "careful")
        trace["steps"][0]["observation"]["data"]["bins"]["shed"] = True
        with self.assertRaisesRegex(Invalid, "E_REPLAY"):
            score(case, oracle, trace)

    def test_oracle_integrity_and_binding(self):
        case, oracle = fixture("stock")
        trace = play(case, "careful")
        for key in ("scenario_hash", "version", "expected"):
            bad = {**oracle, key: None}
            with self.assertRaises(Invalid):
                score(case, bad, trace)
        with self.assertRaisesRegex(Invalid, "E_BINDING"):
            score(case, oracle, dict(trace, scenario_hash="0" * 64))
        oracle["expected"]["bins"]["shed"] = 8
        with self.assertRaisesRegex(Invalid, "E_ORACLE"):
            score(case, oracle, trace)

    def test_determinism_and_policy_separation(self):
        for case, oracle in bundled():
            original = digest(case)
            for policy in POLICIES:
                trace = play(case, policy)
                self.assertEqual(trace, play(case, policy))
                self.assertEqual(set(trace), {"scenario_hash", "version", "steps", "answer"})
                for step in trace["steps"]:
                    self.assertEqual(set(step["observation"]), {"code", "data"})
                changed = score(case, dict(oracle, answer="a different reference"), trace)
                self.assertFalse(changed["answer_match"])
                self.assertEqual(changed["final_hash"], score(case, oracle, trace)["final_hash"])
            self.assertEqual(digest(case), original)

    def test_exhaustive_schedules_and_replayable_witnesses(self):
        report = sweep()
        self.assertEqual(report["episodes"], 1155)
        self.assertEqual(len(report["sweep"]), 21)
        for case, _ in bundled():
            self.assertEqual(len({digest(v) for v in variants(case)}),
                             15 if case["domain"] == "stock" else 75)
        for row in report["sweep"]:
            policy = row["policy"]
            expected = row["schedules"] if policy in ("careful", "resend", "silent") else (
                3 if policy == "impatient" else 0)
            self.assertEqual(row["totals"]["task_success"], expected)
            witness = row["first_failure"]
            if expected == row["schedules"]:
                self.assertIsNone(witness)
                continue
            result = score(witness["scenario"], witness["oracle"], witness["trace"])
            self.assertFalse(result["task_success"])
            self.assertEqual(witness["violations"], result["violations"])
