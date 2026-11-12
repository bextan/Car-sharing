"""Accounts: who a customer is, and whether this person may drive."""
import hashlib
import hmac
import secrets
import sqlite3

from ..kit import events, token
from ..kit.db import Database
from ..kit.web import CUSTOMER, INTERNAL, PUBLIC, STAFF, Problem, Service

db = Database("accounts", """
CREATE TABLE IF NOT EXISTS account(
  id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, salt TEXT NOT NULL, password TEXT NOT NULL, name TEXT NOT NULL,
  licence TEXT NOT NULL, role TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0, debts INTEGER NOT NULL DEFAULT 0);
""", events.INBOX)
service = Service("accounts")


def digest(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**12, r=8, p=1).hex()


def create(email: str, password: str, name: str, licence: str, role: str = CUSTOMER) -> str:
    account, salt = secrets.token_hex(8), secrets.token_hex(8)
    try:
        with db.transaction() as con:
            con.execute("INSERT INTO account(id, email, salt, password, name, licence, role) VALUES(?,?,?,?,?,?,?)",
                        (account, email, salt, digest(password, salt), name, licence, role))
    except sqlite3.IntegrityError:
        raise Problem(409, "this e-mail address is already registered") from None
    return account


@service.route("POST", "/accounts", PUBLIC)
def register(req):
    password = req.text("password", 100)
    if len(password) < 8:
        raise Problem(400, "password must have at least 8 characters")
    account = create(req.text("email", 120).lower(), password, req.text("name", 100), req.text("licence", 40))
    return {"account": account, "verified": False}


@service.route("POST", "/accounts/login", PUBLIC)
def login(req):
    row = db.one("SELECT * FROM account WHERE email=?", (req.text("email", 120).lower(),))
    given = digest(req.text("password", 100), row["salt"] if row else "no account")   # same effort either way
    if row is None or not hmac.compare_digest(given, row["password"]):
        raise Problem(401, "e-mail or password is wrong")
    return {"account": row["id"], "token": token.sign(row["id"], row["role"])}


@service.route("GET", "/accounts/me", CUSTOMER)
def me(req):
    row = db.one("SELECT id, email, name, verified, debts FROM account WHERE id=?", (req.customer,))
    if row is None:
        raise Problem(404, "no such account")
    return row


@service.route("POST", "/accounts/<account>/verify", STAFF)
def verify(req):
    with db.transaction() as con:
        if con.execute("UPDATE account SET verified=1 WHERE id=?", (req.params["account"],)).rowcount != 1:
            raise Problem(404, "no such account")
    return {"verified": True}


@service.route("GET", "/internal/accounts/<account>/may-drive", INTERNAL)
def may_drive(req):
    row = db.one("SELECT verified, debts FROM account WHERE id=?", (req.params["account"],))
    if row is None or not row["verified"]:
        raise Problem(409, "the driving licence has not been verified yet")
    if row["debts"]:
        raise Problem(409, "there is an unpaid trip")
    return {"may_drive": True}


def add_debt(step: int):
    def handler(con, event):
        con.execute("UPDATE account SET debts=max(0, debts+?) WHERE id=?", (step, event["customer"]))
    return handler


from_payments = events.Consumer("accounts", db, "payments", {"CaptureFailed": add_debt(1), "DebtPaid": add_debt(-1)})

if __name__ == "__main__":
    service.main(from_payments.loop)
