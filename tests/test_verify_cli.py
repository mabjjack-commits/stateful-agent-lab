"""Exercise the public verification CLI with explicit files and no output path."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT

STOCK = ("cases/stock.json", "oracles/stock.json", "examples/reduction/stock-noisy.jsonl")
BUNDLES = ROOT / "examples/verification"


class TestVerifyCLI(unittest.TestCase):
    def cli(self, *args, status=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-m", "stateful_agent_lab", *map(str, args)],
            cwd=ROOT, text=True, capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, status, proc.stderr or proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        if status == 2:
            self.assertFalse(proc.stdout)
            return json.loads(proc.stderr)["error"]
        self.assertFalse(proc.stderr)
        return proc.stdout

    def test_example_handoffs(self):
        for candidate, report, budget, code, reason in (
            ("candidate", "report", 33, 0, "single_deletions_verified"),
            ("candidate", "forged-signature", 33, 1, "reduced_summary_mismatch"),
            ("edited-call", "report", 33, 1, "not_a_deletion"),
            ("partial", "false-minimal", 33, 1, "still_reducible"),
            ("partial", "cutoff", 9, 0, "no_minimality_claim"),
            ("candidate", "report", 4, 3, "singleton_budget_exhausted"),
            ("candidate", "report", 32, 3, "audit_budget_exhausted"),
        ):
            args = ("verify-reduction", *STOCK, BUNDLES / (candidate + ".json"),
                    BUNDLES / (report + ".json"), "--budget", budget)
            result = json.loads(self.cli(*args, "--json", status=code))
            self.assertEqual(result["reason"], reason)
            self.assertLessEqual(result["evaluations"], budget)
            text = self.cli(*args, status=code)
            self.assertEqual("1-minimal" in text, result["one_minimal"] is True)
            if code == 3:
                self.assertIn("unverified", text)
            if reason == "still_reducible":
                self.assertIn("Removable call: start", text)

    def test_read_only_and_legacy_roundtrip(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            inputs = [Path(shutil.copyfile(ROOT / p, root / f"{i}-{Path(p).name}"))
                      for i, p in enumerate(STOCK)]
            target = root / "handoff"
            options = ("--rule", "duplicate_effect", "--at", "c4")
            self.cli("reduce", *inputs, "--output", target, *options)
            candidate, report = target / "trace.json", target / "report.json"
            score = json.loads(self.cli("score", *inputs[:2], candidate, "--json"))
            self.assertFalse(score["task_success"])
            # File format is a transport choice. The parsed record is authoritative.
            trace = json.loads(candidate.read_bytes())
            lines = root / "candidate.jsonl"
            header = {k: trace[k] for k in ("version", "scenario_hash")}
            records = [header, *trace["steps"], {"answer": trace["answer"]}]
            lines.write_text("\n".join(map(json.dumps, records)))

            def snapshot():
                return {p: (p.read_bytes(), p.stat().st_mtime_ns)
                        for p in root.rglob("*") if p.is_file()}

            before = snapshot()
            for path in (candidate, lines):
                result = json.loads(self.cli("verify-reduction", *inputs, path, report, *options, "--json"))
                self.assertEqual(result["candidate_hash"], score["trace_hash"])
                self.assertEqual(result["status"], "consistent")
                self.assertTrue(result["one_minimal"])
                self.cli("verify-reduction", *inputs, path, report, status=1)
                self.cli("verify-reduction", *inputs, path, report, *options, "--budget", 2, status=3)
            self.assertEqual(snapshot(), before)

    def test_parser_limits_and_error_codes(self):
        prefix = ("verify-reduction", *STOCK, BUNDLES / "candidate.json")
        with tempfile.TemporaryDirectory() as name:
            bad = Path(name) / "invalid.json"
            self.assertEqual(self.cli(*prefix, bad, status=2), "E_IO")
            for raw, code in [(b"{", "E_JSON"), (b'{"t":0,"t":1}', "E_DUPLICATE"),
                              (b"[" * 14 + b"]" * 14, "E_LIMIT"), (b"x" * 524289, "E_LIMIT")]:
                bad.write_bytes(raw)
                self.assertEqual(self.cli(*prefix, bad, status=2), code)
            self.assertEqual(self.cli(*prefix, BUNDLES / "report.json", "--budget", "1", status=2),
                             "E_SCHEMA")
