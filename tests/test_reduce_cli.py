"""Use only the public CLI and files created in a fresh temporary directory."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT

STOCK = ("cases/stock.json", "oracles/stock.json")
SOURCE = "examples/reduction/stock-noisy.jsonl"


class TestReduceCLI(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            [sys.executable, "-S", "-B", "-m", "stateful_agent_lab", *map(str, args)],
            cwd=ROOT, text=True, capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, status, proc.stderr)
        if status == 2:
            self.assertFalse(proc.stdout)
            return json.loads(proc.stderr)["error"]
        self.assertFalse(proc.stderr)
        return proc.stdout

    def test_reduce_then_rescore(self):
        destination = self.folder / "focus"
        arguments = ("reduce", *STOCK, SOURCE, "--rule", "duplicate_effect", "--at", "c4")
        raw = self.cli(*arguments, "--output", destination, "--json")
        report = json.loads(raw)
        self.assertEqual(report, json.loads((destination / "report.json").read_bytes()))
        self.assertEqual(report["original"]["calls"], 9)
        self.assertEqual(report["reduced"]["ids"], ["c2", "c4"])
        self.assertEqual(report["evaluations"], 15)
        self.assertTrue(report["one_minimal"])
        trace = destination / "trace.json"
        result = json.loads(self.cli("score", *STOCK, trace, "--require-success", "--json", status=1))
        self.assertEqual(result["trace_hash"], report["reduced"]["trace_hash"])
        self.assertIn({"rule": "duplicate_effect", "id": "c4"}, result["violations"])
        self.assertEqual(result["checked_observations"], 2)
        self.assertNotIn(str(self.folder), raw)
        self.assertEqual(raw, self.cli(*arguments, "--output", self.folder / "again", "--json"))

    def test_budget_message_and_partial_candidate(self):
        dest = self.folder / "cutoff"
        text = self.cli("reduce", *STOCK, SOURCE, "--budget", "7", "--output", dest)
        self.assertIn("Budget exhausted", text)
        self.assertNotIn("1-minimal", text)
        report = json.loads((dest / "report.json").read_bytes())
        self.assertEqual(report["reduced"]["calls"], 7)
        self.assertEqual(report["evaluations"], 7)
        self.assertIsNone(report["one_minimal"])
        self.assertEqual(report["status"], "budget_exhausted")
        recovered = self.cli("reduce", *STOCK, dest / "trace.json", "--output", self.folder / "more")
        self.assertIn("Calls 7 -> 5", recovered)
        self.assertIn("1-minimal", recovered)

    def test_no_clobber_or_directory_reuse(self):
        original = (ROOT / SOURCE).read_bytes()
        copy = self.folder / "input.jsonl"
        copy.write_bytes(original)
        alias = self.folder / "alias"
        alias.symlink_to(copy)
        directory = self.folder / "existing"
        directory.mkdir()
        guard = directory / "trace.json"
        guard.write_text("keep")
        for path in (copy, alias, directory, self.folder / "absent" / "out"):
            error = self.cli("reduce", *STOCK, copy, "--output", path, status=2)
            self.assertEqual(error, "E_OUTPUT")
            self.assertEqual(copy.read_bytes(), original)
            self.assertEqual(guard.read_text(), "keep")
        self.assertFalse((directory / "report.json").exists())

    def test_no_bundle_for_invalid_or_nonmatching_inputs(self):
        dest = self.folder / "unused"
        forged = self.folder / "forged.jsonl"
        forged.write_bytes((ROOT / SOURCE).read_bytes().replace(b"TIMEOUT", b"OK"))
        for source, flags, error in (
                (forged, (), "E_REPLAY"),
                ("examples/stock-retry.jsonl", (), "E_NO_FAILURE"),
                (SOURCE, ("--rule", "out_of_order"), "E_PREDICATE"),
                (SOURCE, ("--at", "c4"), "E_PREDICATE"),
                (SOURCE, ("--budget", "0"), "E_SCHEMA"),
                (SOURCE, ("--budget", "2049"), "E_SCHEMA")):
            with self.subTest(source=source, flags=flags):
                result = self.cli("reduce", *STOCK, source, "--output", dest, *flags, status=2)
                self.assertEqual(result, error)
                self.assertFalse(dest.exists())
