"""Exercise the full evaluator under structured JSON substitutions."""

import unittest

from stateful_agent_lab.evaluation import score
from stateful_agent_lab.experiment import bundled
from stateful_agent_lab.players import play
from stateful_agent_lab.wire import Invalid


def substitutions(obj):
    yield from (None, True, False, 0, -1, 2, [], {}, "tool", "", ".", [{}], {"k": []})
    if type(obj) in (dict, list):
        for key in obj if type(obj) is dict else range(len(obj)):
            for item in substitutions(obj[key]):
                changed = obj.copy()
                changed[key] = item
                yield changed


class TestMutations(unittest.TestCase):
    def test_schema_or_valid_replay(self):
        total = 0
        for case, oracle in bundled():
            trace = play(case, "careful")
            for i, obj in enumerate((case, oracle, trace)):
                for changed in substitutions(obj):
                    args = [case, oracle, trace]
                    args[i] = changed
                    total += 1
                    try:
                        result = score(*args)
                    except Invalid:
                        continue
                    # Replacing the entire step list with [] is a valid claim-only trace.
                    # Other accepted edits retain the original checked final read.
                    if result["calls"] == 0:
                        self.assertFalse(result["task_success"])
                        self.assertEqual(result["final_state"], case["initial"])
                    else:
                        self.assertEqual(result["final_state"], oracle["expected"])
                    self.assertEqual(result["calls"], result["checked_observations"])
        self.assertGreaterEqual(total, 3700)
