"""Payments: cards, holds, charges and debts. The only service that knows a card."""
import sqlite3

from .. import bank
from ..kit import events
from ..kit.db import Database
from ..kit.web import CUSTOMER, INTERNAL, Problem, Service

db = Database("payments", """
CREATE TABLE IF NOT EXISTS card(customer TEXT PRIMARY KEY, token TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payment(
  trip TEXT PRIMARY KEY, customer TEXT NOT NULL, state TEXT NOT NULL, hold INTEGER NOT NULL, amount INTEGER);
""", events.OUTBOX)
service = Service("payments")
events.offer_feed(service, db)


def payment(trip: str) -> dict | None:
    return db.one("SELECT * FROM payment WHERE trip=?", (trip,))


def card_of(customer: str) -> str:
    row = db.one("SELECT token FROM card WHERE customer=?", (customer,))
    if row is None:
        raise Problem(409, "there is no payment card")
    return row["token"]


@service.route("POST", "/cards", CUSTOMER)
def add_card(req):
    """Only a token of the payment provider is stored, never a card number."""
    with db.transaction() as con:
        con.execute("INSERT INTO card VALUES(?,?) ON CONFLICT(customer) DO UPDATE SET token=excluded.token",
                    (req.customer, req.choice("token", bank.CARDS)))
    return {"stored": True}


# -- steps of the trip saga, all of them repeatable -----------------------------------
@service.route("POST", "/internal/payments/<trip>/hold", INTERNAL)
def hold(req):
    trip, customer, amount = req.params["trip"], req.text("customer", 40), req.number("amount", 0, 1_000_000, whole=True)
    row = payment(trip)
    if row is None:
        if not bank.carry_out(f"{trip}:hold", trip, "hold", card_of(customer), amount):
            raise Problem(402, "the card was declined")
        try:
            with db.transaction() as con:
                con.execute("INSERT INTO payment(trip, customer, state, hold) VALUES(?,?,'HELD',?)", (trip, customer, amount))
        except sqlite3.IntegrityError:
            row = payment(trip)                       # a cancellation or a repetition was faster
    if row and row["state"] == "RELEASED":
        bank.carry_out(f"{trip}:void", trip, "void", "", 0)
        raise Problem(409, "this trip has already been cancelled")
    return {"trip": trip, "state": "HELD"}


@service.route("POST", "/internal/payments/<trip>/release", INTERNAL)
def release(req):
    """Compensation of hold. It leaves a mark, so that a delayed hold that arrives later is refused."""
    trip = req.params["trip"]
    with db.transaction() as con:
        con.execute("INSERT OR IGNORE INTO payment(trip, customer, state, hold) VALUES(?,?,'RELEASED',0)",
                    (trip, req.text("customer", 40)))
        con.execute("UPDATE payment SET state='RELEASED' WHERE trip=? AND state='HELD'", (trip,))
    if payment(trip)["state"] != "RELEASED":
        raise Problem(409, "this trip has already been charged")
    bank.carry_out(f"{trip}:void", trip, "void", "", 0)
    return {"trip": trip, "state": "RELEASED"}


@service.route("POST", "/internal/payments/<trip>/capture", INTERNAL)
def capture(req):
    trip, amount = req.params["trip"], req.number("amount", 0, 10_000_000, whole=True)
    row = payment(trip)
    if row is None or row["state"] == "RELEASED":
        raise Problem(409, "there is no hold for this trip")
    if row["state"] == "HELD":
        approved = bank.carry_out(f"{trip}:charge", trip, "charge", card_of(row["customer"]), amount)
        settle(trip, row["customer"], amount, "HELD", "CAPTURED" if approved else "FAILED",
               "Captured" if approved else "CaptureFailed")
        row = payment(trip)
    if row["state"] == "FAILED":
        bank.carry_out(f"{trip}:void", trip, "void", "", 0)      # the blocked money is given back, the debt remains
        raise Problem(402, "the charge was declined")
    return {"trip": trip, "state": "CAPTURED", "amount": row["amount"]}


def settle(trip: str, customer: str, amount: int, old: str, new: str, event: str) -> None:
    """State and event together; a repetition changes nothing and publishes nothing."""
    with db.transaction() as con:
        if con.execute("UPDATE payment SET state=?, amount=? WHERE trip=? AND state=?", (new, amount, trip, old)).rowcount:
            events.publish(con, event, trip=trip, customer=customer, amount=amount)


# -- debts ------------------------------------------------------------------------------
@service.route("GET", "/debts", CUSTOMER)
def debts(req):
    return {"debts": db.query("SELECT trip, amount FROM payment WHERE customer=? AND state='FAILED'", (req.customer,))}


@service.route("POST", "/debts/<trip>/pay", CUSTOMER)
def pay_debt(req):
    row = payment(req.params["trip"])
    if row is None or row["customer"] != req.customer or row["state"] != "FAILED":
        raise Problem(404, "there is no such debt")
    card = card_of(req.customer)
    # the card is part of the key: another card is another attempt, the same card is a repetition
    if not bank.carry_out(f"{row['trip']}:debt:{card}", row["trip"], "charge", card, row["amount"]):
        raise Problem(402, "the card was declined")
    settle(row["trip"], req.customer, row["amount"], "FAILED", "PAID_LATER", "DebtPaid")
    return {"trip": row["trip"], "paid": row["amount"]}


if __name__ == "__main__":
    service.main()
