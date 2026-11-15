"""Damage: reports about cars, and who drove last."""
from ..kit import events
from ..kit.db import Database
from ..kit.web import CUSTOMER, STAFF, Problem, Service

db = Database("damage", """
CREATE TABLE IF NOT EXISTS report(
  id INTEGER PRIMARY KEY AUTOINCREMENT, car INTEGER NOT NULL, customer TEXT NOT NULL, severity TEXT NOT NULL,
  text TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'OPEN', last_driver TEXT);
CREATE TABLE IF NOT EXISTS ride(trip TEXT PRIMARY KEY, car INTEGER NOT NULL, customer TEXT NOT NULL, running INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ride_car ON ride(car);
""", events.OUTBOX, events.INBOX)
service = Service("damage")
events.offer_feed(service, db)


@service.route("POST", "/damage-reports", CUSTOMER)
def report(req):
    """Anybody may report, also somebody who only walks past. Serious damage blocks the car."""
    car, severity = req.number("car", 1, 2**31, whole=True), req.choice("severity", ("minor", "serious"))
    with db.transaction() as con:
        last = con.execute("SELECT customer FROM ride WHERE car=? ORDER BY rowid DESC LIMIT 1", (car,)).fetchone()
        number = con.execute("INSERT INTO report(car, customer, severity, text, last_driver) VALUES(?,?,?,?,?)",
                             (car, req.customer, severity, req.text("text"), last["customer"] if last else None)).lastrowid
        if severity == "serious":
            events.publish(con, "SeriousDamage", car=car, report=number)
    return {"report": number}


@service.route("GET", "/damage-reports", STAFF)
def list_reports(req):
    return {"reports": db.query("SELECT * FROM report WHERE state='OPEN' ORDER BY id LIMIT 100")}


@service.route("POST", "/damage-reports/<report>/close", STAFF)
def close(req):
    number = int(req.params["report"])
    with db.transaction() as con:
        row = con.execute("SELECT * FROM report WHERE id=? AND state='OPEN'", (number,)).fetchone()
        if row is None:
            raise Problem(409, "there is no such open report")
        con.execute("UPDATE report SET state='CLOSED' WHERE id=?", (number,))
        if row["severity"] == "serious":
            events.publish(con, "DamageRepaired", car=row["car"], report=number)
    return {"report": number, "state": "CLOSED"}


def remember(con, event) -> None:
    con.execute("INSERT OR IGNORE INTO ride VALUES(?,?,?,1)", (event["trip"], event["car"], event["customer"]))


def finish(con, event) -> None:
    con.execute("UPDATE ride SET running=0 WHERE trip=?", (event["trip"],))


from_trips = events.Consumer("damage", db, "trips", {"TripStarted": remember, "TripEnded": finish})

if __name__ == "__main__":
    service.main(from_trips.loop)
