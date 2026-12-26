import tempfile
import unittest
from pathlib import Path

from stateful_agent_lab.wire import MAX_BYTES, Invalid, digest, parse, read


class TestWire(unittest.TestCase):
    def test_strict_json(self):
        for raw, code in [
            ('{"x":{"a":42,"a":43}}', "E_DUPLICATE"),
            ('{"x":NaN}', "E_JSON"), ("Infinity", "E_JSON"), ("0.3", "E_JSON"),
            ("2e3", "E_JSON"), ("99999999999", "E_LIMIT"),
            ('"\\ud800"', "E_JSON"), ('"' + "z" * 513 + '"', "E_LIMIT"),
            ("[" * 13 + "0" + "]" * 13, "E_LIMIT"), ("[", "E_JSON"),
        ]:
            with self.subTest(raw=raw), self.assertRaisesRegex(Invalid, code):
                parse(raw)

    def test_jsonl_bounds_crlf_and_blank_lines(self):
        header = b'{"version":1,"scenario_hash":"a"}\r\n'
        end = b'{"answer":""}\r\n'
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "trace.jsonl"
            p.write_bytes(header + end)
            self.assertEqual(read(p, lines=True)["steps"], [])
            for data, code in [
                (header, "E_LIMIT"), (header + b"\n" + end, "E_JSON"),
                (header + b"{}\n" * 33 + end, "E_LIMIT"), (end + header, "E_SCHEMA"),
                (header + b"\xff" + end, "E_JSON"), (b" " * (MAX_BYTES + 1), "E_LIMIT"),
            ]:
                p.write_bytes(data)
                with self.subTest(code=code), self.assertRaisesRegex(Invalid, code):
                    read(p, lines=True)
            with self.assertRaisesRegex(Invalid, "E_IO"):
                read(folder)

    def test_order_and_escaping(self):
        self.assertEqual(digest(parse('{"a":"潮","b":true}')),
                         digest(parse('{"b":true, "a":"\\u6f6e"}')))
        self.assertNotEqual(digest(True), digest(1))
