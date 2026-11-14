"""Simulated card bank. It stands for the outside world: only Payments talks to it, and it keeps its own books.

Like real payment providers, it recognises a repeated key and does not carry out the operation twice.
A void without a hold has nothing to do and is not recorded, so the same key still works when a late hold has arrived.
Test cards: tok_ok, tok_declined (no hold possible), tok_broke (hold works, charge is refused).
"""
from .kit.db import Database

db = Database("bank", """
CREATE TABLE IF NOT EXISTS entry(
  key TEXT PRIMARY KEY, trip TEXT NOT NULL, kind TEXT NOT NULL, amount INTEGER NOT NULL, approved INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS entry_trip ON entry(trip);
""")
CARDS = ("tok_ok", "tok_declined", "tok_broke")


def carry_out(key: str, trip: str, kind: str, card: str, amount: int) -> bool:
    approved = card == "tok_ok" or (card == "tok_broke" and kind == "hold") or kind == "void"
    with db.transaction() as con:
        if kind == "void" and not con.execute("SELECT 1 FROM entry WHERE trip=? AND kind='hold' AND approved=1", (trip,)).fetchone():
            return True
        con.execute("INSERT OR IGNORE INTO entry VALUES(?,?,?,?,?)", (key, trip, kind, amount, approved))
        return bool(con.execute("SELECT approved FROM entry WHERE key=?", (key,)).fetchone()[0])


def open_holds() -> list[str]:
    """Trips whose money is still blocked on the card."""
    return [r["trip"] for r in db.query("SELECT trip FROM entry h WHERE kind='hold' AND approved=1 AND NOT EXISTS("
                                        "SELECT 1 FROM entry e WHERE e.trip=h.trip AND e.kind IN ('void','charge') AND e.approved=1)")]


def charges(trip: str) -> list[int]:
    return [r["amount"] for r in db.query("SELECT amount FROM entry WHERE trip=? AND kind='charge' AND approved=1", (trip,))]
