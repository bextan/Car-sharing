"""Fleet: where the cars are, who has reserved or taken which one, locking and unlocking."""
import sqlite3
import time

from ..kit import events
from ..kit.db import Database
from ..kit.web import CUSTOMER, INTERNAL, STAFF, Problem, Service

db = Database("fleet", """
CREATE TABLE IF NOT EXISTS car(
  id INTEGER PRIMARY KEY, plate TEXT NOT NULL UNIQUE, model TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  charge INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'AVAILABLE', customer TEXT, until REAL, trip TEXT,
  blocks INTEGER NOT NULL DEFAULT 0, offline INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS one_reservation ON car(customer) WHERE state='RESERVED';
CREATE INDEX IF NOT EXISTS car_until ON car(state, until);
CREATE TABLE IF NOT EXISTS use(trip TEXT PRIMARY KEY, car_id INTEGER NOT NULL, state TEXT NOT NULL);
""", events.OUTBOX, events.INBOX)
RESERVATION_S = 15 * 60
MIN_CHARGE = 15
ZONE = (51.28, 51.40, 12.28, 12.48)      # south, north, west, east: the area in which a trip may end
service = Service("fleet")
events.offer_feed(service, db)


def changed(con, car_id: int) -> None:
    car = con.execute("SELECT id, model, lat, lon, charge, state FROM car WHERE id=?", (car_id,)).fetchone()
    events.publish(con, "CarChanged", **dict(car))


def update(con, car_id: int, sql: str, *args) -> bool:
    """A conditional change of one car. The event is part of the same transaction."""
    if con.execute(f"UPDATE car SET {sql}", args).rowcount != 1:
        return False
    changed(con, car_id)
    return True


def expire(con, now: float) -> int:
    rows = con.execute("SELECT id FROM car WHERE state='RESERVED' AND until<?", (now,)).fetchall()
    return sum(update(con, r["id"], "state='AVAILABLE', customer=NULL, until=NULL WHERE id=? AND state='RESERVED'", r["id"])
               for r in rows)


# -- customers and staff --------------------------------------------------------------
@service.route("POST", "/cars", STAFF)
def add_car(req):
    with db.transaction() as con:
        car = con.execute("INSERT INTO car(plate, model, lat, lon, charge) VALUES(?,?,?,?,?)",
                          (req.text("plate", 12), req.text("model", 40), req.number("lat", -90, 90),
                           req.number("lon", -180, 180), req.number("charge", 0, 100, whole=True))).lastrowid
        changed(con, car)
    return {"car": car}


@service.route("GET", "/cars", STAFF)
def list_cars(req):
    return {"cars": db.query("SELECT id, plate, model, charge, state, blocks, offline FROM car ORDER BY id LIMIT 200")}


@service.route("POST", "/cars/<car>/offline", STAFF)
def set_offline(req):
    """The car cannot be reached by radio, for example in a garage."""
    with db.transaction() as con:
        con.execute("UPDATE car SET offline=? WHERE id=?", (req.number("offline", 0, 1, whole=True), int(req.params["car"])))
    return {"car": int(req.params["car"])}


@service.route("POST", "/cars/<car>/reserve", CUSTOMER)
def reserve(req):
    car, now = int(req.params["car"]), time.time()
    try:
        with db.transaction() as con:
            expire(con, now)
            if not update(con, car, "state='RESERVED', customer=?, until=? WHERE id=? AND state='AVAILABLE' AND blocks=0 "
                                    "AND charge>=?", req.customer, now + RESERVATION_S, car, MIN_CHARGE):
                raise Problem(409, "this car is not available")
    except sqlite3.IntegrityError:
        raise Problem(409, "only one car can be reserved at a time") from None
    return {"car": car, "until": now + RESERVATION_S}


@service.route("POST", "/cars/<car>/release", CUSTOMER)
def release(req):
    car = int(req.params["car"])
    with db.transaction() as con:
        if not update(con, car, "state='AVAILABLE', customer=NULL, until=NULL WHERE id=? AND state='RESERVED' AND customer=?",
                      car, req.customer):
            raise Problem(409, "this car is not reserved by this customer")
    return {"car": car}


# -- steps of the trip saga, all of them repeatable -----------------------------------
def use_of(con, trip: str):
    return con.execute("SELECT * FROM use WHERE trip=?", (trip,)).fetchone()


@service.route("POST", "/internal/cars/<car>/take", INTERNAL)
def take(req):
    car, trip, customer = int(req.params["car"]), req.text("trip", 40), req.text("customer", 40)
    with db.transaction() as con:
        use = use_of(con, trip)
        if use and use["state"] != "TAKEN":
            raise Problem(409, "this trip has already been cancelled or finished")
        if not use:
            if con.execute("SELECT offline FROM car WHERE id=?", (car,)).fetchone()["offline"]:
                raise Problem(409, "the car does not answer")
            if not update(con, car, "state='IN_USE', trip=?, until=NULL WHERE id=? AND state='RESERVED' AND customer=? "
                                    "AND until>=?", trip, car, customer, time.time()):
                raise Problem(409, "the car is not reserved by this customer any more")
            con.execute("INSERT INTO use VALUES(?,?,'TAKEN')", (trip, car))
    return {"car": car, "unlocked": True}


@service.route("POST", "/internal/cars/<car>/untake", INTERNAL)
def untake(req):
    """Compensation of take. It leaves a mark, so that a delayed take that arrives later is refused."""
    car, trip = int(req.params["car"]), req.text("trip", 40)
    with db.transaction() as con:
        use = use_of(con, trip)
        if use and use["state"] == "RETURNED":
            raise Problem(409, "this trip is already finished")
        if use and use["state"] == "TAKEN":
            free(con, car, trip)
        con.execute("INSERT INTO use VALUES(?,?,'CANCELLED') ON CONFLICT(trip) DO UPDATE SET state='CANCELLED'", (trip, car))
    return {"car": car, "locked": True}


def free(con, car: int, trip: str) -> None:
    update(con, car, "state=CASE WHEN blocks>0 THEN 'BLOCKED' ELSE 'AVAILABLE' END, customer=NULL, trip=NULL "
                     "WHERE id=? AND trip=?", car, trip)


@service.route("POST", "/internal/cars/<car>/give-back", INTERNAL)
def give_back(req):
    car, trip = int(req.params["car"]), req.text("trip", 40)
    lat, lon = req.number("lat", -90, 90), req.number("lon", -180, 180)
    with db.transaction() as con:
        use = use_of(con, trip)
        if use is None or use["state"] == "CANCELLED":
            raise Problem(409, "this trip does not have the car")
        if use["state"] == "TAKEN":
            if not (ZONE[0] <= lat <= ZONE[1] and ZONE[2] <= lon <= ZONE[3]):
                raise Problem(422, "the car is outside the service area")
            con.execute("UPDATE car SET lat=?, lon=? WHERE id=? AND trip=?", (lat, lon, car, trip))
            free(con, car, trip)
            con.execute("UPDATE use SET state='RETURNED' WHERE trip=?", (trip,))
    return {"car": car, "locked": True}


# -- reaction to damage reports ---------------------------------------------------------
def block(con, event) -> None:
    con.execute("UPDATE car SET blocks=blocks+1 WHERE id=?", (event["car"],))
    update(con, event["car"], "state='BLOCKED', customer=NULL, until=NULL WHERE id=? AND state IN ('AVAILABLE','RESERVED')",
           event["car"])


def unblock(con, event) -> None:
    con.execute("UPDATE car SET blocks=max(0, blocks-1) WHERE id=?", (event["car"],))
    update(con, event["car"], "state='AVAILABLE' WHERE id=? AND state='BLOCKED' AND blocks=0", event["car"])


from_damage = events.Consumer("fleet", db, "damage", {"SeriousDamage": block, "DamageRepaired": unblock})


def expiry_loop() -> None:
    while True:
        time.sleep(1)
        if db.one("SELECT 1 FROM car WHERE state='RESERVED' AND until<?", (time.time(),)):
            with db.transaction() as con:
                expire(con, time.time())


if __name__ == "__main__":
    service.main(from_damage.loop, expiry_loop)
