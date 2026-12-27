"""Tiny synchronous inventory service for the bundled stock request only."""

import sqlite3
from contextlib import closing


def initialize(path, bins):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE stock (
            bin TEXT PRIMARY KEY NOT NULL,
            units INTEGER NOT NULL CHECK (units BETWEEN 0 AND 1000)
        )""")
        db.execute("""CREATE TABLE receipts (
            token TEXT PRIMARY KEY NOT NULL,
            source TEXT NOT NULL, target TEXT NOT NULL, quantity INTEGER NOT NULL
        )""")
        db.executemany("INSERT INTO stock VALUES (?, ?)", bins.items())


def snapshot(path):
    """Read committed data over a new connection, even after a lost reply."""
    with closing(sqlite3.connect(path)) as db:
        bins = dict(db.execute("SELECT bin, units FROM stock"))
        receipts = {key: {"source": src, "target": dst, "quantity": qty}
                    for key, src, dst, qty in db.execute(
                        "SELECT token, source, target, quantity FROM receipts")}
    return {"bins": bins, "receipts": receipts}


def transfer(path, token, *, source, target, quantity):
    """Every committed receipt represents an OK. Reusing it requires an exact match."""
    if type(quantity) is not int or not 1 <= quantity <= 1000 or source == target:
        raise ValueError("invalid transfer")
    payload = (source, target, quantity)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT source, target, quantity FROM receipts WHERE token = ?",
                           (token,)).fetchone()
        if prior is not None:
            return "OK" if prior == payload else "KEY_CONFLICT"
        for name, delta in ((source, -quantity), (target, quantity)):
            cursor = db.execute("UPDATE stock SET units = units + ? WHERE bin = ?",
                                (delta, name))
            if cursor.rowcount != 1:
                raise ValueError("unknown bin")
        # Any exception here also rolls back both balance updates.
        db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?)", (token, *payload))
    return "OK"
