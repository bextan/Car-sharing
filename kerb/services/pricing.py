"""Pricing: tariffs and the price of a trip. All amounts are whole cents."""
import math
import time

from ..kit.db import Database
from ..kit.web import INTERNAL, PUBLIC, STAFF, Service, Problem

db = Database("pricing", """
CREATE TABLE IF NOT EXISTS tariff(
  id INTEGER PRIMARY KEY AUTOINCREMENT, unlock INTEGER NOT NULL, per_minute INTEGER NOT NULL, day_cap INTEGER NOT NULL,
  valid_from REAL NOT NULL);
""")
DAY_MINUTES = 24 * 60
service = Service("pricing")


def current() -> dict:
    tariff = db.one("SELECT * FROM tariff WHERE valid_from<=? ORDER BY valid_from DESC, id DESC LIMIT 1", (time.time(),))
    if tariff is None:
        raise Problem(409, "there is no valid tariff")
    return tariff


def price(tariff: dict, minutes: int) -> int:
    """Unlocking fee plus minutes, with a maximum for each started day."""
    days, rest = divmod(minutes, DAY_MINUTES)
    return tariff["unlock"] + days * tariff["day_cap"] + min(rest * tariff["per_minute"], tariff["day_cap"])


def started_minutes(seconds: float) -> int:
    return max(1, math.ceil(seconds / 60))


@service.route("POST", "/tariffs", STAFF)
def add_tariff(req):
    values = [req.number(f, 0, 1_000_000, whole=True) for f in ("unlock", "per_minute", "day_cap")]
    with db.transaction() as con:
        tariff = con.execute("INSERT INTO tariff(unlock, per_minute, day_cap, valid_from) VALUES(?,?,?,?)",
                             (*values, req.body.get("valid_from") or time.time())).lastrowid
    return {"tariff": tariff}


@service.route("GET", "/tariffs/current", PUBLIC)
def show_current(req):
    return current()


@service.route("GET", "/internal/tariffs/current", INTERNAL)
def current_for_trip(req):
    return current()


@service.route("POST", "/internal/quotes", INTERNAL)
def quote(req):
    tariff = db.one("SELECT * FROM tariff WHERE id=?", (req.number("tariff", 1, 2**31, whole=True),))
    if tariff is None:
        raise Problem(404, "no such tariff")
    minutes = started_minutes(req.number("seconds", 0, 10**9))
    return {"minutes": minutes, "price": price(tariff, minutes)}


if __name__ == "__main__":
    service.main()
