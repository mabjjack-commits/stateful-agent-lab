import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT, fixture


class TestCLI(unittest.TestCase):
    def cli(self, *args, status=0, cwd=ROOT):
        proc = subprocess.run(
            [sys.executable, "-B", "-S", "-m", "stateful_agent_lab", *map(str, args)],
            cwd=cwd, text=True, capture_output=True, timeout=20, check=False,
        )
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        if status == 2:
            self.assertFalse(proc.stdout)
            return json.loads(proc.stderr)["error"]
        self.assertFalse(proc.stderr)
        return proc.stdout

    def test_examples_and_exit_status(self):
        examples = {
            "stock-retry.jsonl": (True, True, True),
            "stock-double.jsonl": (True, False, False),
            "stock-claim.json": (True, False, False),
            "library-early.json": (True, True, False),
            "library-busy.json": (True, False, False),
            "calendar-fallback.jsonl": (True, True, True),
        }
        self.assertEqual(set(examples), {p.name for p in (ROOT / "examples").glob("*.json*")})
        for name, expected in examples.items():
            domain = name.split("-")[0] + ".json"
            args = ["score", "cases/" + domain, "oracles/" + domain, "examples/" + name]
            output = self.cli(*args, "--json", "--require-success", status=int(not expected[2]))
            report = json.loads(output)
            self.assertEqual(tuple(report[k] for k in ("answer_match", "state_match", "task_success")),
                             expected)
        text = self.cli("score", "cases/stock.json", "oracles/stock.json", "examples/stock-double.jsonl")
        self.assertIn("duplicate_effect", text)
        self.assertIn("TIMEOUT", text)

    def test_json_and_jsonl_roundtrip_without_evaluator(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "stateful_agent_lab"
            dest.mkdir()
            for item in ("__init__", "__main__", "domains", "engine", "players", "wire"):
                file = ROOT / "stateful_agent_lab" / (item + ".py")
                shutil.copyfile(file, dest / file.name)
            source = ROOT / "cases" / "stock.json"
            oracle = ROOT / "oracles" / "stock.json"
            fingerprint = self.cli("fingerprint", source, cwd=temp).strip()
            self.assertEqual(fingerprint, fixture("stock")[1]["scenario_hash"])
            hashes = set()
            for ext, flags in (("json", ()), ("jsonl", ("--jsonl",))):
                trace = self.cli("play", source, *flags, cwd=temp)
                self.assertNotIn("expected", trace)
                path = Path(temp) / ("episode." + ext)
                path.write_text(trace, encoding="utf-8")
                report = json.loads(self.cli("score", source, oracle, path, "--json"))
                self.assertTrue(report["task_success"])
                self.assertEqual(report["checked_observations"], report["calls"])
                hashes.add(report["trace_hash"])
            self.assertEqual(len(hashes), 1)

    def test_replay_invalid_inputs(self):
        source, oracle = "cases/stock.json", "oracles/stock.json"
        raw = self.cli("play", source)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            args = ["score", source, oracle, path]
            self.assertEqual(self.cli(*args, status=2), "E_IO")
            for field, value, error in [
                ("tool", "unknown", "E_TOOL"), ("tool", "move", "E_TOOL"),
                ("id", "c1", "E_DUPLICATE"), ("key", None, "E_SCHEMA"),
                ("observation", {"code": "OK", "data": {}}, "E_REPLAY"),
                ("after", "forged", "E_SCHEMA"), ("args", [], "E_SCHEMA"),
            ]:
                trace = json.loads(raw)
                trace["steps"][1][field] = value
                path.write_text(json.dumps(trace))
                with self.subTest(field=field):
                    self.assertEqual(self.cli(*args, status=2), error)
            trace = json.loads(raw)
            trace["steps"] *= 3
            path.write_text(json.dumps(trace))
            self.assertEqual(self.cli(*args, status=2), "E_LIMIT")

    def test_batch_modes(self):
        self.assertIn("answer_without_state=5", self.cli("compare"))
        self.assertEqual(json.loads(self.cli("compare", "--json"))["episodes"], 21)
        self.assertEqual(json.loads(self.cli("sweep", "--json"))["episodes"], 1155)

    def test_documented_trace_and_witness(self):
        doc = (ROOT / "docs" / "protocol.md").read_text(encoding="utf-8")
        snippet = doc.split("```jsonl\n", 1)[1].split("```", 1)[0]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manual.jsonl"
            path.write_text(snippet)
            report = json.loads(self.cli("score", "cases/stock.json", "oracles/stock.json",
                                         path, "--json", "--require-success"))
            self.assertEqual(report["checked_observations"], 0)
            self.assertTrue(report["task_success"])
            grid = json.loads(self.cli("sweep", "--json"))
            row = next(r for r in grid["sweep"] if r["policy"] == "impatient")
            files = []
            for key in ("scenario", "oracle", "trace"):
                file = Path(folder) / (key + ".json")
                file.write_text(json.dumps(row["first_failure"][key]))
                files.append(file)
            reproduced = json.loads(self.cli("score", *files, "--json", "--require-success", status=1))
            self.assertEqual(reproduced["violations"], row["first_failure"]["violations"])
