"""The recipient's options must survive composition of CLI argument lists."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stateful_agent_lab.__main__ import CommandParser, main, parser
from tests.support import ROOT, fixture

CASE = "cases/stock.json"
ORACLE = "oracles/stock.json"
NOISY = "examples/reduction/stock-noisy.jsonl"
REDUCE = ("reduce", CASE, ORACLE, NOISY)
VERIFY = ("verify-reduction", CASE, ORACLE, NOISY,
          "examples/verification/candidate.json", "examples/verification/report.json")
SCORE = ("score", CASE, ORACLE, NOISY)


class TestCLIOptions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-m", "stateful_agent_lab", *map(str, args)],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=20,
        )
        self.assertEqual(proc.returncode, status, (args, proc.stderr, proc.stdout[:180]))
        self.assertNotIn("Traceback", proc.stderr)
        if status == 2:
            self.assertEqual(proc.stdout, "")
            self.assertIn("usage:", proc.stderr)
            return proc.stderr
        self.assertEqual(proc.stderr, "")
        return proc.stdout

    def handoff(self, second_key, *flags):
        case, _ = fixture("stock")
        original = json.loads(self.cli("play", CASE, "--policy=answer-only"))
        original["steps"] = [
            dict(id=call, tool="transfer", key=key, args=case["request"])
            for call, key in (("a", "x"), ("b", second_key))
        ]
        source = self.folder / "source.json"
        source.write_text(json.dumps(original))
        dest = self.folder / "bundle"
        self.cli("reduce", CASE, ORACLE, source, "--output", dest, *flags)
        return "verify-reduction", CASE, ORACLE, source, dest / "trace.json", dest / "report.json"

    def test_call_target_cannot_be_replaced(self):
        args = self.handoff("x", "--rule", "write_before_read", "--at", "a")
        self.assertEqual([s["id"] for s in json.loads(args[-2].read_bytes())["steps"]], ["a"])
        args += ("--rule", "write_before_read")
        self.cli(*args, "--at", "b", status=1)
        self.cli(*args, "--at=a")
        self.cli(*args, "--at", "b", "--at=a", status=2)
        self.cli(*args, "--at=a", "--at", "b", status=2)

    def test_rule_cannot_be_replaced_by_episode_omission(self):
        args = self.handoff("y", "--rule=missing_final_read")
        self.assertEqual(json.loads(args[-2].read_bytes())["steps"], [])
        self.cli(*args, "--rule", "duplicate_effect", status=1)
        self.cli(*args, "--rule=missing_final_read")
        self.cli(*args, "--rule", "duplicate_effect", "--rule=missing_final_read", status=2)
        self.cli(*args, "--rule=missing_final_read", "--rule", "duplicate_effect", status=2)

    def test_verification_budget_cannot_be_raised_or_masked(self):
        short = json.loads(self.cli(*VERIFY, "--budget", "4", "--json", status=3))
        self.assertEqual(short["evaluations"], 4)
        passed = json.loads(self.cli(*VERIFY, "--budget=33", "--json"))
        self.assertEqual(passed["evaluations"], 33)
        for first, second in (("4", "33"), ("33", "4"), ("1", "33"), ("33", "33")):
            self.cli(*VERIFY, "--budget", first, "--budget=" + second, status=2)

    def test_all_value_options_both_orders_and_repeated_values(self):
        dest = self.folder / "first"
        other = self.folder / "second"
        reduce = REDUCE + ("--output", str(dest))
        cases = [
            (("play", CASE), "--policy", "careful", "blind"),
            (REDUCE, "--output", str(dest), str(other)),
            (reduce, "--budget", "1", "26"),
            (reduce, "--rule", "new_key_for_operation", "duplicate_effect"),
            (reduce + ("--rule=duplicate_effect",), "--at", "c3", "c4"),
            (VERIFY, "--budget", "4", "33"),
            (VERIFY, "--rule", "new_key_for_operation", "duplicate_effect"),
            (VERIFY + ("--rule=duplicate_effect",), "--at", "c3", "c4"),
        ]
        for args, flag, first, second in cases:
            variants = [(flag, first, flag + "=" + second),
                        (flag + "=" + second, flag, first),
                        (flag + "=" + first, flag + "=" + first),
                        (flag, second, flag, second),
                        (flag[:-1], first, flag + "=" + second),
                        (flag + "=" + first, flag[:-1] + "=" + second)]
            for variant in variants:
                with self.subTest(command=args[0], options=variant):
                    self.cli(*args, *variant, status=2)
                    self.assertEqual(list(self.folder.iterdir()), [])

    def test_boolean_gates_and_help(self):
        for args, flag in [
            (("play", CASE), "--jsonl"), (SCORE, "--require-success"), (SCORE, "--json"),
            (REDUCE + ("--output", self.folder / "no-write"), "--json"),
            (VERIFY, "--json"), (("compare",), "--json"), (("sweep",), "--json"),
        ]:
            self.cli(*args, flag, flag, status=2)
            self.cli(*args, flag[:-1], status=2)
        for command in ("fingerprint", "play", "score", "reduce", "verify-reduction", "compare", "sweep"):
            self.cli(command, "-h", "--help", status=2)
        self.cli("-hh", status=2)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_rejection_precedes_reads_and_dispatch(self):
        for args in [
            ("reduce", "--budget=7", "missing", "missing", "missing", "--output=a", "--budget", "8"),
            ("verify-reduction", "--at=a", *VERIFY[1:], "--rule=duplicate_effect", "--at", "b"),
            ("score", "--require-success", *SCORE[1:], "--require-success"),
            ("play", "--policy=blind", CASE, "--policy=blind"),
        ]:
            out = io.StringIO()
            with patch.object(sys, "argv", ["lab", *args]), \
                    patch("stateful_agent_lab.__main__.read", side_effect=AssertionError("early I/O")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(out.getvalue(), "")

    def test_equals_values_end_marker_and_parser_reuse(self):
        cli = parser()
        for _ in range(2):
            args = cli.parse_args([*REDUCE, "--output=--budget=5", "--budget=7"])
            self.assertEqual((args.output, args.budget), ("--budget=5", 7))
        paths = cli.parse_args(["score", "--", "--json", "--json", "--json"])
        self.assertEqual((paths.scenario, paths.oracle, paths.trace), ("--json",) * 3)
        self.assertFalse(paths.json)

    def test_aliases_share_a_slot_and_explicit_append_can_repeat(self):
        # No current lab option accumulates. Exercise the parser contract alone.
        cli = CommandParser()
        cli.add_argument("--limit", "--cap", type=int)
        cli.add_argument("--item", action="append")
        self.assertEqual(cli.parse_args(["--item=a", "--item", "b"]).item, ["a", "b"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.parse_args(["--cap", "2", "--limit=4"])
