"""Shared fail-closed JSON and small schema primitives."""

import hashlib
import json
import re
from pathlib import Path

MAX_BYTES = 512 * 1024
MAX_CALLS = 32
MAX_RECORDS = 16


class Invalid(ValueError):
    def __init__(self, code, detail):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def require(condition, code, detail):
    if not condition:
        raise Invalid(code, detail)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "E_DUPLICATE", "duplicate JSON object key")
        obj[key] = value
    return obj


def _reject_number(_):
    raise Invalid("E_JSON", "only integer numbers are supported")


def _integer(token):
    require(len(token) <= 10, "E_LIMIT", "integer too long")
    return int(token)


def _walk(value, depth=0):
    require(depth <= 12, "E_LIMIT", "JSON nesting exceeds 12")
    if isinstance(value, dict):
        for key, item in value.items():
            _walk(key, depth + 1)
            _walk(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _walk(item, depth + 1)
    elif isinstance(value, str):
        require(len(value) <= 512, "E_LIMIT", "string exceeds 512 characters")
        value.encode("utf-8")  # Also reject unpaired escaped surrogates.


def parse(line):
    try:
        value = json.loads(line, object_pairs_hook=_unique, parse_int=_integer,
                           parse_float=_reject_number, parse_constant=_reject_number)
        _walk(value)
        return value
    except Invalid:
        raise
    except (ValueError, RecursionError) as exc:
        raise Invalid("E_JSON", "invalid JSON or Unicode") from exc


def read(path, *, lines=False):
    try:
        source = Path(path)
        require(source.is_file(), "E_IO", "expected a regular file")
        with source.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        require(len(data) <= MAX_BYTES, "E_LIMIT", "file exceeds 512 KiB")
        raw = data.decode("utf-8")
    except UnicodeError as exc:
        raise Invalid("E_JSON", "expected UTF-8") from exc
    except OSError as exc:
        raise Invalid("E_IO", "cannot read input file") from exc
    if not lines:
        return parse(raw)
    rows = raw.removesuffix("\n").split("\n")
    require(2 <= len(rows) <= MAX_CALLS + 2, "E_LIMIT", "expected 2..34 lines")
    first, *steps, last = [parse(row) for row in rows]
    shape(first, ("version", "scenario_hash"), "header")
    shape(last, ("answer",), "footer")
    return {**first, "steps": steps, **last}


def shape(value, fields, where, optional=()):
    keys = set(fields)
    require(type(value) is dict and keys <= value.keys() <= keys.union(optional),
            "E_SCHEMA", f"wrong fields in {where}")


def identifier(value, where):
    require(type(value) is str and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", value),
            "E_SCHEMA", f"invalid identifier in {where}")


def count(value, low, high, where):
    require(type(value) is int and low <= value <= high, "E_SCHEMA",
            f"{where} must be an integer from {low} to {high}")


def string(value, where, *, empty=False):
    require(type(value) is str and (empty or value.strip()) and len(value) <= 160
            and value.isprintable(), "E_SCHEMA", f"invalid text in {where}")
