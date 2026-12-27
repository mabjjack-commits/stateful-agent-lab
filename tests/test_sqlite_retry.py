"""Exercise both the SQLite boundary and the public Lab handoff."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from examples.sqlite_retry.__main__ import LostReply, Session, client, cross_check
from examples.sqlite_retry.inventory import initialize, snapshot, transfer
from stateful_agent_lab.wire import Invalid, read
from tests.support import ROOT, fixture


class TestSQLiteRetry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "inventory.db"
        self.case, self.oracle = fixture("stock")
        self.request = self.case["request"]

    def test_timeout_after_commit_and_key_binding(self):
        session = Session(self.db, self.case)
        with self.assertRaises(LostReply):
            session.dispatch("transfer", self.request, "ticket")
        committed = snapshot(self.db)
        self.assertEqual(committed, {**self.oracle["expected"],
                                     "receipts": {"ticket": self.request}})
        self.assertEqual(transfer(self.db, "ticket", **self.request), "OK")
        for change in ({"quantity": 1}, {"source": "shed"}, {"target": "shed"}):
            with self.subTest(change=change):
                altered = {**self.request, **change}
                self.assertEqual(transfer(self.db, "ticket", **altered), "KEY_CONFLICT")
                self.assertEqual(snapshot(self.db), committed)
        self.assertEqual(transfer(self.db, "another", **self.request), "OK")
        self.assertEqual(snapshot(self.db)["bins"], {"loft": 5, "stall": 8, "shed": 7})

    def test_receipt_failure_rolls_back_both_balance_writes(self):
        initialize(self.db, self.case["initial"]["bins"])
        before = snapshot(self.db)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TRIGGER fail BEFORE INSERT ON receipts
                BEGIN SELECT RAISE(ABORT, 'receipt failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "receipt failure"):
            transfer(self.db, "ticket", **self.request)
        self.assertEqual(snapshot(self.db), before)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP TRIGGER fail")
        self.assertEqual(transfer(self.db, "ticket", **self.request), "OK")
        self.assertEqual(snapshot(self.db)["bins"], self.oracle["expected"]["bins"])

    def test_failed_transfer_never_leaves_a_partial_debit_or_receipt(self):
        initialize(self.db, self.case["initial"]["bins"])
        before = snapshot(self.db)
        for change in ({"target": "absent"}, {"quantity": 12}, {"quantity": -1},
                       {"quantity": True}, {"target": "loft"}):
            with self.subTest(change=change):
                with self.assertRaises((ValueError, sqlite3.IntegrityError)):
                    transfer(self.db, "ticket", **{**self.request, **change})
                self.assertEqual(snapshot(self.db), before)

    def test_cross_check_catches_hidden_drift_even_when_final_state_matches(self):
        session = Session(self.db, self.case)
        answer = client(session.call, self.request, stable=True)
        trace = session.trace(self.case, answer)
        self.assertTrue(cross_check(self.case, self.oracle, trace, session.audit)["task_success"])
        after_send = session.audit[3]
        for field in ("bins", "receipts"):
            with self.subTest(field=field):
                changed = session.audit.copy()
                changed[3] = {**after_send, field: session.audit[0][field]}
                with self.assertRaisesRegex(RuntimeError, "after send"):
                    cross_check(self.case, self.oracle, trace, changed)
        del trace["steps"][2]["observation"]
        with self.assertRaisesRegex(RuntimeError, "incomplete capture"):
            cross_check(self.case, self.oracle, trace, session.audit)

    def test_lost_receipt_breaks_even_a_stable_client(self):
        session = Session(self.db, self.case)

        def forget(action):
            reply = session.call(action)
            if reply["code"] == "TIMEOUT":
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute("DELETE FROM receipts")
            return reply

        answer = client(forget, self.request, stable=True)
        self.assertEqual(answer, self.oracle["answer"])
        self.assertEqual(snapshot(self.db)["bins"]["stall"], 8)
        # Lab assumes same-key deduplication. Never report a simulated success
        # when the SQL application dropped that guarantee.
        with self.assertRaises(Invalid) as caught:
            cross_check(self.case, self.oracle, session.trace(self.case, answer), session.audit)
        self.assertEqual(caught.exception.code, "E_REPLAY")

    def cli(self, module, *args, status=0):
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", module, *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stdout

    def test_export_score_and_verify_through_cli(self):
        dest = self.folder / "evidence"
        text = self.cli("examples.sqlite_retry", dest)
        self.assertEqual(self.cli("examples.sqlite_retry"), text)
        self.assertIn("6 -> 4", text)
        self.assertEqual(text.count("moved 3 to stall"), 2)
        base = ["cases/stock.json", "oracles/stock.json"]
        for name, code, commits in (("unsafe", 1, 2), ("fixed", 0, 1)):
            result = json.loads(self.cli("stateful_agent_lab", "score", *base,
                                         dest / (name + ".json"), "--json",
                                         "--require-success", status=code))
            self.assertTrue(result["answer_match"])
            self.assertEqual(result["commits"], commits)
            self.assertEqual(result["cache_hits"], 2 - commits)
            self.assertEqual([e["code"] for e in result["events"] if e["tool"] == "transfer"],
                             ["TIMEOUT", "OK"])
            audit = read(dest / (name + "-sqlite.json"))
            self.assertEqual(audit[3]["bins"], self.oracle["expected"]["bins"])
            self.assertEqual(len(audit[-1]["receipts"]), commits)
            self.assertEqual(audit[-1]["bins"], result["final_state"]["bins"])

        verdict = json.loads(self.cli("stateful_agent_lab", "verify-reduction", *base,
                                      dest / "unsafe.json", dest / "reduced/trace.json",
                                      dest / "reduced/report.json", "--json"))
        self.assertEqual(verdict, read(dest / "verification.json"))
        self.assertEqual(verdict["status"], "consistent")
        for flag in ("one_minimal", "failure_preserved", "audit_verified", "subsequence"):
            self.assertIs(verdict[flag], True)
        self.assertEqual(len(verdict["singleton_checks"]), 4)
        self.assertEqual(read(dest / "reduced-sqlite.json")[-1], read(dest / "unsafe-sqlite.json")[-1])
        self.assertFalse(list(dest.rglob("*.db")))

    def test_never_overwrite_a_previous_bundle(self):
        dest = self.folder / "saved"
        dest.mkdir()
        sentinel = dest / "unsafe.json"
        sentinel.write_bytes(b"keep")
        self.assertEqual(self.cli("examples.sqlite_retry", dest, status=1), "")
        self.assertEqual(list(dest.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep")
