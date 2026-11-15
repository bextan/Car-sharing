"""Trips: conducts a trip across the other services (orchestrated saga).

    STARTING --> ACTIVE --> LOCKING --> BILLING --> COMPLETED
        |          ^           |           |
        v          +-----------+           +------> UNPAID
    CANCELLING --> CANCELLED      outside the area

The state is stored before anything is asked of another service, and every step of every
participant may be repeated. Whatever is interrupted is therefore continued by advance(),
by the same request, by the recovery loop, or after a restart.
"""
import sqlite3
import sys
import time
import uuid

from ..kit import events, rpc
from ..kit.db import Database
from ..kit.rpc import Refused, Unavailable
from ..kit.web import CUSTOMER, STAFF, Problem, Service

db = Database("trips", """
CREATE TABLE IF NOT EXISTS trip(
  id TEXT PRIMARY KEY, customer TEXT NOT NULL, car INTEGER NOT NULL, state TEXT NOT NULL, tariff INTEGER,
  created REAL NOT NULL, started REAL, ended REAL, lat REAL, lon REAL, minutes INTEGER, price INTEGER, reason TEXT,
  next REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_trip ON trip(customer) WHERE state IN ('STARTING','CANCELLING','ACTIVE','LOCKING');
CREATE INDEX IF NOT EXISTS trip_work ON trip(state, next);
CREATE INDEX IF NOT EXISTS trip_customer ON trip(customer, created);
""", events.OUTBOX)
HOLD_CENTS = 5000
START_LIMIT_S = 8.0            # a start that takes longer is cancelled: nobody waits in the rain any longer
GRACE_S = 1.5                  # the recovery loop leaves a trip alone while the request still works on it
MAX_BACKOFF_S = 10.0
WORKING = ("STARTING", "CANCELLING", "LOCKING", "BILLING")
service = Service("trips")
events.offer_feed(service, db)


def ask(target: str, method: str, path: str, body=None) -> dict:
    return rpc.call("trips", target, method, path, body)


def load(trip: str) -> dict:
    return db.one("SELECT * FROM trip WHERE id=?", (trip,))


def become(trip: str, old: str, new: str, event: str | None = None, **values) -> bool:
    """Conditional change of state, so that two workers on one trip cannot contradict each other."""
    fields = {"state": new, "tries": 0, "next": time.time(), "reason": None, **values}
    with db.transaction() as con:
        sql = f"UPDATE trip SET {', '.join(f'{k}=?' for k in fields)} WHERE id=? AND state=?"
        if con.execute(sql, (*fields.values(), trip, old)).rowcount != 1:
            return False
        if event:
            row = con.execute("SELECT id, car, customer, price FROM trip WHERE id=?", (trip,)).fetchone()
            events.publish(con, event, trip=row["id"], car=row["car"], customer=row["customer"], price=row["price"])
    return True


# -- the saga -----------------------------------------------------------------------------
def start(t: dict) -> None:
    try:
        ask("accounts", "GET", f"/internal/accounts/{t['customer']}/may-drive")
        tariff = ask("pricing", "GET", "/internal/tariffs/current")["id"]
        ask("payments", "POST", f"/internal/payments/{t['id']}/hold", {"customer": t["customer"], "amount": HOLD_CENTS})
        ask("fleet", "POST", f"/internal/cars/{t['car']}/take", {"trip": t["id"], "customer": t["customer"]})
        become(t["id"], "STARTING", "ACTIVE", "TripStarted", tariff=tariff, started=time.time())
    except Refused as exc:
        become(t["id"], "STARTING", "CANCELLING", reason=str(exc))
    except Unavailable:
        if time.time() - t["created"] > START_LIMIT_S:
            become(t["id"], "STARTING", "CANCELLING", reason="the start took too long")
        raise


def cancel(t: dict) -> None:
    """Undo in reverse order. Both steps are harmless if there is nothing to undo."""
    ask("fleet", "POST", f"/internal/cars/{t['car']}/untake", {"trip": t["id"]})
    ask("payments", "POST", f"/internal/payments/{t['id']}/release", {"customer": t["customer"]})
    become(t["id"], "CANCELLING", "CANCELLED", reason=t["reason"])


def lock(t: dict) -> None:
    try:
        ask("fleet", "POST", f"/internal/cars/{t['car']}/give-back", {"trip": t["id"], "lat": t["lat"], "lon": t["lon"]})
    except Refused as exc:
        become(t["id"], "LOCKING", "ACTIVE", ended=None, reason=str(exc))     # the trip goes on
        return
    become(t["id"], "LOCKING", "BILLING", "TripEnded")


def bill(t: dict) -> None:
    quote = ask("pricing", "POST", "/internal/quotes", {"tariff": t["tariff"], "seconds": max(0, t["ended"] - t["started"])})
    try:
        ask("payments", "POST", f"/internal/payments/{t['id']}/capture", {"amount": quote["price"]})
    except Refused as exc:
        become(t["id"], "BILLING", "UNPAID", "TripUnpaid", reason=str(exc), **quote)
        return
    become(t["id"], "BILLING", "COMPLETED", "TripPaid", **quote)


STEPS = {"STARTING": start, "CANCELLING": cancel, "LOCKING": lock, "BILLING": bill}


def advance(trip: str, until: str = "") -> dict:
    """Carry the trip on as far as possible. If somebody does not answer, remember when to try again."""
    while (t := load(trip))["state"] in STEPS and t["state"] != until:
        try:
            STEPS[t["state"]](t)
        except (Unavailable, Refused) as exc:   # a refusal here is unexpected: keep trying, and keep it visible
            wait = min(MAX_BACKOFF_S, 0.25 * 2 ** t["tries"])
            with db.transaction() as con:
                con.execute("UPDATE trip SET tries=tries+1, next=?, reason=coalesce(reason, ?) WHERE id=?",
                            (time.time() + wait, str(exc), trip))
            break
        if load(trip)["state"] == t["state"]:
            break                                   # another worker is on it
    return load(trip)


def recover_once(now: float | None = None) -> int:
    marks = ",".join("?" * len(WORKING))
    rows = db.query(f"SELECT id FROM trip WHERE state IN ({marks}) AND next<=? ORDER BY next LIMIT 100",
                    (*WORKING, time.time() if now is None else now))
    for row in rows:
        advance(row["id"])
    return len(rows)


def recovery_loop() -> None:
    while True:
        try:
            recover_once()
        except Exception as exc:
            print("trips:", repr(exc), file=sys.stderr, flush=True)
        time.sleep(0.2)


# -- interface ----------------------------------------------------------------------------
def view(t: dict) -> dict:
    return {k: t[k] for k in ("id", "car", "state", "started", "ended", "minutes", "price", "reason")}


def own(req) -> dict:
    t = load(req.params["trip"])
    if t is None or t["customer"] != req.customer:
        raise Problem(404, "no such trip")
    return t


@service.route("POST", "/trips", CUSTOMER)
def begin(req):
    car, now = req.number("car", 1, 2**31, whole=True), time.time()
    trip = uuid.uuid4().hex
    try:
        with db.transaction() as con:
            con.execute("INSERT INTO trip(id, customer, car, state, created, next) VALUES(?,?,?,'STARTING',?,?)",
                        (trip, req.customer, car, now, now + GRACE_S))
    except sqlite3.IntegrityError:
        # a double tap, or a repetition after a lost answer: the running trip is the answer
        running = db.one("SELECT * FROM trip WHERE customer=? AND state IN ('STARTING','CANCELLING','ACTIVE','LOCKING')",
                         (req.customer,))
        if running and running["car"] == car:
            return view(running)
        raise Problem(409, "there is already a running trip") from None
    return view(advance(trip))


@service.route("POST", "/trips/<trip>/end", CUSTOMER)
def end(req):
    t = own(req)
    lat, lon = req.number("lat", -90, 90), req.number("lon", -180, 180)
    if t["state"] in ("STARTING", "CANCELLING", "CANCELLED"):
        raise Problem(409, "this trip has not begun")
    if become(t["id"], "ACTIVE", "LOCKING", lat=lat, lon=lon, ended=time.time(), next=time.time() + GRACE_S):
        t = advance(t["id"], until="BILLING")     # the customer waits for the lock, not for the bill
        if t["state"] == "ACTIVE":
            raise Problem(422, t["reason"])
    return view(load(t["id"]))


@service.route("GET", "/trips", CUSTOMER)
def list_trips(req):
    return {"trips": [view(t) for t in db.query("SELECT * FROM trip WHERE customer=? ORDER BY created DESC LIMIT 20",
                                                (req.customer,))]}


@service.route("GET", "/trips/<trip>", CUSTOMER)
def show(req):
    return view(own(req))


@service.route("GET", "/unfinished-trips", STAFF)
def unfinished(req):
    """What the saga is still working on, with the reason: the first place to look when something is slow."""
    marks = ",".join("?" * len(WORKING))
    return {"trips": db.query(f"SELECT id, car, state, tries, reason FROM trip WHERE state IN ({marks}) ORDER BY created LIMIT 100",
                              WORKING)}


if __name__ == "__main__":
    service.main(recovery_loop)
