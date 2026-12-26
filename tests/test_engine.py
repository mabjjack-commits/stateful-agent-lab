import random
import unittest
from copy import deepcopy

from stateful_agent_lab.engine import Simulator, check_state, validate_case
from stateful_agent_lab.wire import Invalid, digest
from tests.support import action, fixture


class TestEngine(unittest.TestCase):
    def test_timeout_is_committed_and_exact_retry_is_cached(self):
        case, oracle = fixture("stock")
        machine = Simulator(case)
        write = action(1, "transfer", case["request"], "move")
        self.assertEqual(machine.act(write), {"code": "TIMEOUT", "data": {}})
        self.assertEqual(machine.state, oracle["expected"])
        for i in range(2, 8):
            self.assertEqual(machine.act(action(i, "transfer", case["request"], "move"))["code"], "OK")
            self.assertEqual(machine.state, oracle["expected"])
        self.assertEqual([e["cached"] for e in machine.events], [False] + [True] * 6)

    def test_busy_no_effect_conflict_does_not_consume_timeout(self):
        case, oracle = fixture("stock")
        case["faults"]["transfer"].insert(0, "BUSY")
        machine = Simulator(case)
        args = case["request"]
        for i, code in enumerate(("BUSY", "KEY_CONFLICT", "TIMEOUT", "OK")):
            data = dict(args, quantity=1) if i == 1 else args
            self.assertEqual(machine.act(action(i, "transfer", data, "k"))["code"], code)
            self.assertEqual(machine.state, case["initial"] if i < 2 else oracle["expected"])

    def test_cross_tool_key_binding(self):
        case, _ = fixture("library")
        sim = Simulator(case)
        sim.act(action(1, "hold", case["request"], "k"))
        result = sim.act(action(2, "notify", case["request"], "k"))
        self.assertEqual(result["code"], "KEY_CONFLICT")
        self.assertNotIn("cove", sim.state["notices"])

    def test_isolation(self):
        case, oracle = fixture("stock")
        sim, other = Simulator(case), Simulator(case)
        expected = deepcopy(case["initial"])
        case["initial"]["bins"].clear()
        case["faults"].clear()
        step = action(1)
        sim.act(step)["data"]["bins"].clear()
        step["args"]["mutated"] = True
        sim.events.clear()
        sim.state.clear()
        self.assertEqual(sim.events[0]["args"], {})
        self.assertEqual(sim.state, expected)
        self.assertEqual(sim.act(action(2, "transfer", case["request"], "key"))["code"], "TIMEOUT")
        self.assertEqual(sim.state, oracle["expected"])
        self.assertEqual(other.state, expected)

    def test_invalid_actions_and_budget(self):
        case, _ = fixture("stock")
        sim = Simulator(case)
        for invalid in (action(1, "hold"), action(1, "shell"), action(1, "inspect", key="bad"),
                        action(1, "transfer", case["request"]), action(1, "snapshot", {"x": 1}),
                        action(1, "transfer", dict(case["request"], quantity=True), "x")):
            with self.subTest(invalid=invalid), self.assertRaises(Invalid):
                sim.act(invalid)
        self.assertFalse(sim.events)
        for i in range(case["max_calls"]):
            sim.act(action(i))
        with self.assertRaisesRegex(Invalid, "E_DUPLICATE"):
            sim.act(action(1))
        with self.assertRaisesRegex(Invalid, "E_LIMIT"):
            sim.act(action(999))

    def test_invalid_states(self):
        bad = [
            ("library", "notices", {"cove": "mira"}),
            ("library", "copies", {}),
            ("calendar", "events", {"a": "same", "b": "same"}),
            ("calendar", "announced", {"lantern": "wed-10"}),
            ("stock", "bins", {"a": 1001, "b": 0}),
            ("stock", "bins", {"a": -1, "b": 3}),
            ("stock", "bins", {"a": True, "b": 3}),
            ("stock", "bins", {f"x{i}": i for i in range(17)}),
        ]
        for domain, field, value in bad:
            case, _ = fixture(domain)
            case["initial"][field] = value
            with self.subTest(domain=domain, value=value), self.assertRaisesRegex(Invalid, "E_STATE"):
                validate_case(case)

    def test_invalid_scenarios(self):
        case, _ = fixture("stock")
        for field, invalid in (
            ("version", True), ("domain", []), ("domain", "custom"), ("task", "x\ny"),
            ("id", "../path"), ("max_calls", 33), ("max_calls", 3),
            ("unavailable", ["transfer"]), ("unavailable", ["inspect", "snapshot"]),
            ("faults", {"transfer": ["TIMEOUT", "BUSY"]}), ("faults", {"move": ["BUSY"]}),
            ("faults", {"transfer": ["BAD"]}), ("request", dict(case["request"], source="shedx")),
            ("request", dict(case["request"], target="loft")), ("expected", {}),
        ):
            with self.subTest(field=field, invalid=invalid), self.assertRaises(Invalid):
                validate_case({**case, field: invalid})

    def test_rejected_writes_are_atomic(self):
        for domain, tool, args, failure in (
            ("stock", "transfer", dict(source="loft", target="stall", quantity=12), "INSUFFICIENT"),
            ("stock", "transfer", dict(source="loft", target="void", quantity=1), "NOT_FOUND"),
            ("calendar", "move", dict(event="mosaic", source="wed-10", target="tue-10"), "OCCUPIED"),
            ("calendar", "move", dict(event="mosaic", source="fri", target="sun"), "STALE"),
            ("calendar", "announce", dict(event="mosaic", slot="sat"), "DEPENDENCY"),
            ("calendar", "announce", dict(event="mosaic", slot="wed-10"), "ALREADY_SENT"),
            ("library", "hold", dict(copy="jetty", member="other"), "OCCUPIED"),
            ("library", "notify", dict(copy="jetty", member="niko"), "ALREADY_SENT"),
            ("library", "notify", dict(copy="cove", member="mira"), "DEPENDENCY"),
        ):
            with self.subTest(tool=tool, args=args):
                case, _ = fixture(domain)
                sim = Simulator(case)
                self.assertEqual(sim.act(action(0, tool, args, "k"))["code"], failure)
                self.assertEqual(sim.state, case["initial"])

    def test_seeded_stock_model(self):
        # Reference ledger: each successful key changes exactly two balances once.
        rng = random.Random(93017)
        case, _ = fixture("stock")
        case.update(faults={}, max_calls=32)
        codes = set()
        for _ in range(100):
            bins = {"loft": rng.randint(3, 1000), "stall": rng.randint(0, 997),
                    "shed": rng.randint(0, 1000)}
            case["initial"] = {"bins": bins.copy()}
            total = sum(bins.values())
            sim = Simulator(case)
            previous = digest(case["initial"])
            inputs, committed = {}, set()
            for i in range(32):
                key = f"k{rng.randrange(18)}"
                src, dst = rng.sample(list(bins), 2)
                qty = rng.randint(1, 650)
                op = inputs.setdefault(key, dict(source=src, target=dst, quantity=qty))
                src, dst, qty = op["source"], op["target"], op["quantity"]
                expected = "OK"
                cached = key in committed
                if not cached:
                    if qty > bins[src]:
                        expected = "INSUFFICIENT"
                    elif bins[dst] > 1000 - qty:
                        expected = "CAPACITY"
                    else:
                        bins.update({src: bins[src] - qty, dst: bins[dst] + qty})
                        committed.add(key)
                code = sim.act(action(i, "transfer", op, key))["code"]
                codes.add(code)
                self.assertEqual(code, expected)
                self.assertEqual(sim.state["bins"], bins)
                self.assertEqual(sum(sim.state["bins"].values()), total)
                check_state("stock", sim.state)
            for event in sim.events:
                self.assertEqual(event["before"], previous)
                previous = event["after"]
            self.assertEqual(previous, digest(sim.state))
            self.assertEqual(sum(e["changed"] for e in sim.events), len(committed))
        self.assertEqual(codes, {"INSUFFICIENT", "CAPACITY", "OK"})
