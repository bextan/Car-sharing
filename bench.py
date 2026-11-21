"""Seven experiments on the strengths and limits of the architecture. Writes bench.json.

    python bench.py          all of them, about 8 minutes
    python bench.py e4       only one
"""
import http.client
import itertools
import json
import os
import platform
import random
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tests"))
from world import CITY, SERVICES, Crash, World                                        # noqa: E402
from kerb import bank                                                                 # noqa: E402
from kerb.client import Client, customer, staff, wait_for                             # noqa: E402
from kerb.kit import db as kit_db, rpc, token                                         # noqa: E402
from kerb.kit.web import PUBLIC                                              # noqa: E402
from kerb.launcher import GATEWAY, PORTS, System                                      # noqa: E402
from kerb.services import accounts, fleet, payments, pricing, trips                   # noqa: E402

os.environ["KERB_SYNC"] = "FULL"
random.seed(11)
KINDS = ("request lost", "answer lost", "late", "crash before", "crash after")
HERE = "?lat=51.34&lon=12.375"


def ms(values, share=0.5) -> float:
    return round(sorted(values)[min(len(values) - 1, int(len(values) * share))] * 1e3, 1)


def drop(folder: Path) -> None:
    kit_db.close_pools()
    rpc.reset()
    shutil.rmtree(folder, ignore_errors=True)


class Kept(Client):
    """A client that keeps its connection, as an app does."""
    con = None

    def call(self, method, path, body=None):
        self.con = self.con or http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            self.con.request(method, path, json.dumps(body) if body is not None else None,
                             {"Content-Type": "application/json", "Authorization": f"Bearer {self.bearer}"})
            answer = self.con.getresponse()
            return answer.status, json.loads(answer.read())
        except (OSError, http.client.HTTPException):
            self.con.close()
            self.con = None
            raise


class Running:
    """The whole system as nine processes, with a tariff."""

    def __enter__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="kerb-bench-"))
        self.system = System(self.folder).start_all()
        self.staff = staff(GATEWAY)
        self.staff.ok("POST", "/tariffs", {"unlock": 100, "per_minute": 29, "day_cap": 5900})
        return self

    def __exit__(self, *_):
        self.system.stop()
        drop(self.folder)
        time.sleep(1)

    def car(self) -> int:
        return self.staff.ok("POST", "/cars", {"plate": uuid.uuid4().hex[:12], "model": "Mini", "charge": 80, **CITY})["car"]

    def people(self, n: int) -> list[Client]:
        """Customers without the slow password hash of a registration."""
        ids = [uuid.uuid4().hex for _ in range(n)]
        with accounts.db.transaction() as con:
            con.executemany("INSERT INTO account VALUES(?,?,'','',?,'L','customer',1,0)", [(i, i, i) for i in ids])
        with payments.db.transaction() as con:
            con.executemany("INSERT INTO card VALUES(?,'tok_ok')", [(i,) for i in ids])
        return [Kept(GATEWAY, token.sign(i, "customer")) for i in ids]

    def ride(self, who: Client, car: int | None = None) -> str:
        car = car or self.car()
        who.ok("POST", f"/cars/{car}/reserve", {})
        return who.ok("POST", "/trips", {"car": car})["id"]


# -- E1 ------------------------------------------------------------------------------
class Weak(World):
    """The same system with one part of the safety mechanism taken away."""
    weakness = ""

    def handle(self, service, method, path, body, headers):
        last = path.split("/")[-1]
        if self.weakness == "steps not repeatable" and last in ("hold", "capture"):
            with payments.db.transaction() as con:
                trip = path.split("/")[-2]
                if last == "hold":
                    con.execute("DELETE FROM payment WHERE trip=? AND state='HELD'", (trip,))
                else:
                    con.execute("UPDATE payment SET state='HELD' WHERE trip=? AND state='CAPTURED'", (trip,))
        answer = super().handle(service, method, path, body, headers)
        if self.weakness == "no cancellation marks" and last == "untake":
            with fleet.db.transaction() as con:
                con.execute("DELETE FROM use WHERE state='CANCELLED'")
        if self.weakness == "no cancellation marks" and last == "release":
            with payments.db.transaction() as con:
                con.execute("DELETE FROM payment WHERE state='RELEASED'")
        return answer


def stuck_money(trip: str) -> int:
    """Holds minus what has ended them; more than one hold can only exist if steps are not repeatable."""
    rows = bank.db.query("SELECT kind, count(*) n FROM entry WHERE trip=? AND approved=1 GROUP BY kind", (trip,))
    counted = {r["kind"]: r["n"] for r in rows}
    return counted.get("hold", 0) - counted.get("void", 0) - counted.get("charge", 0)


def e1_faults() -> dict:
    """Every remote call of a trip, every kind of fault, alone and in pairs, continued at once or much too late."""
    single = [((n, k),) for n, k in itertools.product(range(7), KINDS)]
    pairs = [((a, x), (b, y)) for (a, b) in itertools.combinations(range(9), 2) for x, y in itertools.product(KINDS, KINDS)]
    out = {}
    for weakness in ("", "no cancellation marks", "steps not repeatable", "state not stored"):
        out[weakness or "complete"] = {"single": try_all(weakness, single), "pairs": try_all(weakness, pairs)}
        print(weakness, out[weakness or "complete"], flush=True)
    return out


def try_all(weakness: str, scenarios) -> dict:
    os.environ["KERB_SYNC"] = "OFF"
    w = Weak()
    w.weakness = weakness
    w.tariff()
    bad, kinds = 0, {}
    real = bank.carry_out
    unique = (lambda key, *a: real(key if key.endswith("void") else key + uuid.uuid4().hex, *a)) \
        if weakness == "steps not repeatable" else real
    try:
        with mock.patch.object(bank, "carry_out", unique):
            for faults, slow in itertools.product(scenarios, (False, True)):
                found = attempt(w, faults, slow)
                bad += bool(found)
                for problem in found:
                    kinds[problem] = kinds.get(problem, 0) + 1
    finally:
        w.close()
        os.environ["KERB_SYNC"] = "FULL"
    return {"scenarios": 2 * len(scenarios), "inconsistent": bad, "problems": kinds}


def recover(w) -> int:
    """The recovery loop. An orchestrator without stored state has forgotten the trips of a crashed process."""
    if w.weakness == "state not stored" and any("crash" in w.faults.get(n, "") for n in range(len(w.calls))):
        w.forgotten |= {t["id"] for t in trips.db.query("SELECT id FROM trip")}
    rows = [t for t in trips.db.query("SELECT id FROM trip WHERE state IN ('STARTING','CANCELLING','LOCKING','BILLING')")
            if t["id"] not in w.forgotten]
    for t in rows:
        trips.advance(t["id"])
    return len(rows)


def attempt(w: World, faults, slow: bool) -> list[str]:
    for table, database in (("trip", trips.db), ("car", fleet.db), ("use", fleet.db), ("payment", payments.db), ("entry", bank.db)):
        with database.transaction() as con:
            con.execute(f"DELETE FROM {table}")
    who, w.late, w.forgotten = uuid.uuid4().hex, [], set()
    with accounts.db.transaction() as con:
        con.execute("INSERT INTO account VALUES(?,?,'','',?,'L','customer',1,0)", (who, who, who))
    with payments.db.transaction() as con:
        con.execute("INSERT INTO card VALUES(?,'tok_ok')", (who,))
    car = w.car()
    w.reserve(car, who)
    w.calls, w.faults = [], dict(faults)
    rpc.reset()
    t = None
    for _ in range(3):                                  # the customer presses the buttons, also after a restart
        try:
            t = w.begin(car, who)[1]
            if t.get("state") == "ACTIVE":
                w.end(t["id"], who)
        except Crash:
            t = trips.db.one("SELECT * FROM trip")
        if slow:                                        # too much time passes before anybody continues
            with trips.db.transaction() as con:
                con.execute("UPDATE trip SET created=created-60")
        rpc.reset()
        try:
            recover(w)
        except Crash:
            pass
        t = trips.db.one("SELECT * FROM trip")
        if t is None or t["state"] != "ACTIVE" or t["id"] in w.forgotten:
            break
    with mock.patch.object(trips, "recover_once", lambda now=None: recover(w)):
        w.settle()
    found = {p.split(" instead")[0] if "instead" in p else p for p in w.broken()}
    if w.forgotten:                                     # its record is gone as well; only the effects elsewhere count
        found = {p for p in found if "stuck" not in p}
    for t in trips.db.query("SELECT * FROM trip"):
        if t["state"] != "ACTIVE" and stuck_money(t["id"]) > 0:
            found.add("money stays blocked without a running trip")
        if len(bank.charges(t["id"])) > 1:
            found.add("charged more than once")
    return sorted({"charged more than once" if p.startswith("completed trip was charged [") and "," in p else p for p in found})


# -- E2 ------------------------------------------------------------------------------
def e2_kills() -> dict:
    """Real processes are killed at random moments while customers start and end trips."""
    out = {"kills": 0, "by_service": {}}
    with Running() as r:
        cars, people, stop = [r.car() for _ in range(12)], r.people(12), threading.Event()
        done = [0] * 12

        def life(n):
            rng = random.Random(n)
            while not stop.is_set():
                try:
                    people[n].call("POST", f"/cars/{cars[n]}/reserve", {})
                    trip = people[n].call("POST", "/trips", {"car": cars[n]})[1]
                    if trip.get("state") == "ACTIVE":
                        people[n].call("POST", f"/trips/{trip['id']}/end", CITY)
                        done[n] += 1
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(rng.uniform(0, 0.02))
        threads = [threading.Thread(target=life, args=(n,)) for n in range(12)]
        [t.start() for t in threads]
        for n in range(45):
            victim = ("trips", "payments", "fleet")[n % 3]
            time.sleep(random.uniform(0.4, 1.2))
            r.system.kill_service(victim)
            time.sleep(random.uniform(0, 0.3))
            r.system.start(victim)
            out["kills"] += 1
            out["by_service"][victim] = out["by_service"].get(victim, 0) + 1
        stop.set()
        [t.join() for t in threads]
        began = time.perf_counter()
        marks = "('STARTING','CANCELLING','LOCKING','BILLING')"
        wait_for(lambda: not trips.db.one(f"SELECT 1 FROM trip WHERE state IN {marks}"), 120)
        out["seconds_until_rest"] = round(time.perf_counter() - began, 1)
        rows = trips.db.query("SELECT state, count(*) n FROM trip GROUP BY state")
        out["trips"] = {row["state"]: row["n"] for row in rows}
        out["interrupted"] = len(payments.db.query("SELECT 1 FROM payment WHERE state='RELEASED'"))
        out["violations"] = len(World.broken(None))
    return out


# -- E3 ------------------------------------------------------------------------------
def e3_isolation() -> dict:
    """Each service is stopped in turn. What can people still do?"""
    out = {}
    with Running() as r:
        victims = ["accounts", "pricing", "payments", "trips", "fleet", "damage", "map", "one of two maps"]
        for victim in [*victims, "nothing"]:
            a, b = r.people(2)
            running, free, third = r.ride(a), r.car(), r.car()
            b.ok("POST", f"/cars/{free}/reserve", {})
            email = {"email": f"{victim}@example.org", "password": "long enough", "name": "n", "licence": "L"}
            r.staff.ok("POST", "/damage-reports", {"car": third, "severity": "minor", "text": "x"})
            if victim == "one of two maps":
                r.system.kill("map-1")
            elif victim != "nothing":
                r.system.kill_service(victim)
            checks = {
                "sign in": lambda: Client(GATEWAY).call("POST", "/accounts", email)[0] == 200,
                "see map": lambda: all(Client(GATEWAY).call("GET", "/map" + HERE)[0] == 200 for _ in range(4)),
                "reserve": lambda: r.people(1)[0].call("POST", f"/cars/{third}/reserve", {})[0] == 200,
                "end": lambda: a.call("POST", f"/trips/{running}/end", CITY)[1].get("state") in ("BILLING", "COMPLETED"),
                "start": lambda: b.call("POST", "/trips", {"car": free})[1].get("state") == "ACTIVE",
                "report": lambda: b.call("POST", "/damage-reports", {"car": third, "severity": "minor", "text": "x"})[0] == 200,
            }
            out[victim] = {name: check() for name, check in checks.items()}
            if victim == "one of two maps":
                r.system.kill("map-2")
                r.system.start("map")
            elif victim != "nothing":
                r.system.start(victim)
            time.sleep(2.5)                             # breakers close again
            print(victim, out[victim], flush=True)
    return out


# -- E4 ------------------------------------------------------------------------------
def e4_distance() -> dict:
    """The same trip, with more and more distance between the parts: what does distribution cost?"""
    out = {}
    runs = {"one database": one_database, "one process": one_process,
            "nine processes": lambda: nine_processes("1"), "nine processes, new connections": lambda: nine_processes("0")}
    for name, run in runs.items():
        start, end = run()
        out[name] = {"start_ms": ms(start), "start_p95_ms": ms(start, 0.95), "end_ms": ms(end), "end_p95_ms": ms(end, 0.95)}
        print(name, out[name], flush=True)
    return out


def timed(fn):
    began = time.perf_counter()
    result = fn()
    return time.perf_counter() - began, result


def one_database(n: int = 200):
    """What a single application would do: the same checks and writes in one transaction."""
    w, start, end = World(), [], []
    w.tariff()
    con = sqlite3.connect(w.dir / "all.db", isolation_level=None)
    con.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;" + "".join(
        "".join(d.schemas) for d in (accounts.db, pricing.db, payments.db, fleet.db, trips.db, bank.db)))
    con.execute("INSERT INTO account VALUES('c','c','','','c','L','customer',1,0)")
    con.execute("INSERT INTO card VALUES('c','tok_ok')")
    for i in range(n):
        con.execute("INSERT INTO car(id,plate,model,lat,lon,charge,state,customer,until) VALUES(?,?,'m',51.34,12.37,80,'RESERVED',"
                    "'c'||?,9e9)", (i + 1, str(i), i))
    for i in range(n):
        trip = f"t{i}"

        def begin():
            con.execute("BEGIN IMMEDIATE")
            con.execute("SELECT verified, debts FROM account WHERE id='c'").fetchone()
            con.execute("SELECT token FROM card WHERE customer='c'").fetchone()
            con.execute("INSERT INTO entry VALUES(?,?,'hold',5000,1)", (trip + "h", trip))
            con.execute("INSERT INTO payment(trip,customer,state,hold) VALUES(?,'c','HELD',5000)", (trip,))
            con.execute("UPDATE car SET state='IN_USE', trip=? WHERE id=? AND state='RESERVED'", (trip, i + 1))
            con.execute("INSERT INTO trip(id,customer,car,state,created,started,next) VALUES(?,?,?,'ACTIVE',0,0,0)", (trip, f"c{i}", i + 1))
            con.execute("COMMIT")

        def finish():
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE car SET state='AVAILABLE', trip=NULL WHERE id=?", (i + 1,))
            con.execute("UPDATE trip SET state='BILLING' WHERE id=?", (trip,))
            con.execute("COMMIT")
        start.append(timed(begin)[0])
        end.append(timed(finish)[0])
    con.close()
    w.close()
    return start, end


def one_process(n: int = 200):
    w, start, end = World(), [], []
    w.tariff()
    who, car = w.customer(), w.car()
    for _ in range(n):
        w.reserve(car, who)
        took, answer = timed(lambda: w.begin(car, who))
        start.append(took)
        trip = answer[1]["id"]
        end.append(timed(lambda: w.end(trip, who))[0])
        trips.recover_once(now=time.time() + 60)
    w.close()
    return start, end


def nine_processes(keep: str, n: int = 200):
    os.environ["KERB_KEEP"] = keep
    start, end = [], []
    try:
        with Running() as r:
            car, port = r.car(), PORTS["trips"][0]
            who = r.people(1)[0]
            for _ in range(n):
                who.ok("POST", f"/cars/{car}/reserve", {})
                took, trip = timed(lambda: who.ok("POST", "/trips", {"car": car}))
                assert trip["state"] == "ACTIVE", (port, trip)
                start.append(took)
                time.sleep(0.02)
                end.append(timed(lambda: who.ok("POST", f"/trips/{trip['id']}/end", CITY))[0])
                time.sleep(0.02)
    finally:
        os.environ.pop("KERB_KEEP")
    return start, end


# -- E5 ------------------------------------------------------------------------------
def e5_map() -> dict:
    """Many people look at the map. Read model in memory, 1 to 4 instances, against a query in the database of Fleet."""
    out = {}
    with Running() as r:
        with fleet.db.transaction() as con:
            for n in range(4000):
                car = con.execute("INSERT INTO car(plate,model,lat,lon,charge) VALUES(?,'Mini',?,?,80)",
                                  (f"M-{n}", random.uniform(*fleet.ZONE[:2]), random.uniform(*fleet.ZONE[2:]))).lastrowid
                fleet.changed(con, car)
        time.sleep(4)
        ports = [PORTS["map"][0], PORTS["map"][1], 8117, 8118]
        for n, port in enumerate(ports[2:]):
            r.system.spawn(f"extra-{n}", "services.map", port)
        time.sleep(4)
        for n in (1, 2, 4):
            out[f"map {n}"] = round(statistics.median(hammer(ports[:n]) for _ in range(3)))
        out["reserve_ms_quiet"], out["reserve_p95_ms_quiet"] = reservations(r)
        with busy(ports[:2]):
            out["reserve_ms_map_busy"], out["reserve_p95_ms_map_busy"] = reservations(r)
        r.system.kill_service("fleet")
        direct = subprocess.Popen([sys.executable, __file__, "--direct"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        direct.stdout.readline()
        out["inside fleet"] = round(statistics.median(hammer(PORTS["fleet"]) for _ in range(3)))
        with busy(PORTS["fleet"]):
            out["reserve_ms_inside_fleet"], out["reserve_p95_ms_inside_fleet"] = reservations(r)
        direct.kill()
        direct.wait()
        r.system.start("fleet")
        time.sleep(3)
        car, seen = r.car(), []
        spot = {"lat": 51.2, "lon": 12.2}              # a remote place, where this car is alone
        with fleet.db.transaction() as con:
            con.execute("UPDATE car SET lat=51.2, lon=12.2 WHERE id=?", (car,))
            fleet.changed(con, car)
        page = Client(PORTS["map"][0])
        shown = lambda: bool(page.ok("GET", f"/map?lat={spot['lat']}&lon={spot['lon']}")["cars"])   # noqa: E731
        wait_for(shown)
        for who in r.people(60):
            who.ok("POST", f"/cars/{car}/reserve", {})
            began = time.perf_counter()
            wait_for(lambda: not shown())
            seen.append(time.perf_counter() - began)
            who.ok("POST", f"/cars/{car}/release", {})
            wait_for(shown)
        out["staleness_ms"], out["staleness_p95_ms"] = ms(seen), ms(seen, 0.95)
        with fleet.db.transaction() as con:
            for n in range(96_000):
                fleet.changed(con, n % 4000 + 1)
        events = fleet.db.one("SELECT count(*) n FROM event")["n"]
        r.system.kill("map-1")
        began = time.perf_counter()
        r.system.spawn("map-1", "services.map", PORTS["map"][0])
        wait_for(lambda: len(page.ok("GET", "/map" + HERE)["cars"]) == 30, 60)
        out["first_answer_s"] = round(time.perf_counter() - began, 1)
        log = fleet.db.one("SELECT max(seq) n FROM event")["n"]
        with fleet.db.transaction() as con:
            con.execute("UPDATE car SET lat=51.2, lon=12.2, state='AVAILABLE' WHERE id=1")
            con.execute("UPDATE car SET state='BLOCKED' WHERE id=?", (car,))
            fleet.changed(con, car)
            fleet.changed(con, 1)
        wait_for(lambda: [c["id"] for c in page.ok("GET", "/map?lat=51.2&lon=12.2")["cars"]] == [1], 120)
        out["replay_events"], out["replay_s"] = events, round(time.perf_counter() - began, 1)
        assert log >= 100_000
    return out


@contextmanager
def busy(ports):
    """People keep looking at the map while something else is measured."""
    procs = [subprocess.Popen([sys.executable, __file__, "--load", json.dumps(ports), "8"], stdout=subprocess.PIPE) for _ in range(3)]
    time.sleep(1)
    try:
        yield
    finally:
        for p in procs:
            p.kill()
            p.communicate()


def reservations(r: Running) -> tuple[float, float]:
    took, car, who = [], r.car(), r.people(1)[0]
    who.ok("GET", "/trips")                            # the connection exists
    for _ in range(200):
        took.append(timed(lambda: who.ok("POST", f"/cars/{car}/reserve", {}))[0])
        who.ok("POST", f"/cars/{car}/release", {})
    return ms(took), ms(took, 0.95)


def hammer(ports) -> float:
    """Load generators as separate processes, otherwise the generator is the bottleneck."""
    procs = [subprocess.Popen([sys.executable, __file__, "--load", json.dumps(ports)], stdout=subprocess.PIPE, text=True)
             for _ in range(3)]
    return sum(float(p.communicate()[0]) for p in procs)


def load(ports, seconds=3.0, clients=8) -> float:
    done, stop = [0] * clients, time.perf_counter() + seconds
    rng = random.Random(os.getpid())

    def client(i):
        con = http.client.HTTPConnection("127.0.0.1", ports[i % len(ports)], timeout=30)
        while time.perf_counter() < stop:
            con.request("GET", f"/map?lat={rng.uniform(*fleet.ZONE[:2])}&lon={rng.uniform(*fleet.ZONE[2:])}")
            answer = con.getresponse()
            answer.read()
            assert answer.status == 200
            done[i] += 1
        con.close()
    threads = [threading.Thread(target=client, args=(i,)) for i in range(clients)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return sum(done) / seconds


def direct_server() -> None:
    """The alternative without a Map service: Fleet itself answers, from its database."""
    @fleet.service.route("GET", "/map", PUBLIC)
    def show(req):
        lat, lon = float(req.query["lat"]), float(req.query["lon"])
        return {"cars": fleet.db.query(
            "SELECT id, model, lat, lon, charge, state FROM car WHERE state='AVAILABLE' AND charge>=15 AND lat BETWEEN ? AND ? "
            "AND lon BETWEEN ? AND ? ORDER BY (lat-?)*(lat-?)+(lon-?)*(lon-?) LIMIT 30",
            (lat - .03, lat + .03, lon - .03, lon + .03, lat, lat, lon, lon))}
    with fleet.db.transaction() as con:
        con.execute("CREATE INDEX IF NOT EXISTS place ON car(lat)")       # a fair comparison has an index
    fleet.service.serve(PORTS["fleet"][0])
    print("up", flush=True)
    sys.stdin.read()


# -- E6 ------------------------------------------------------------------------------
def e6_hanging() -> dict:
    """Payments accepts connections and never answers. Who suffers, with and without the circuit breaker?"""
    out = {}
    for name, on in (("without breaker", "0"), ("with breaker", "1")):
        os.environ["KERB_BREAKER"] = on
        try:
            with Running() as r:
                people = r.people(26)
                running = [r.ride(p) for p in people[:12]]
                free = [r.car() for _ in people[12:]]
                for p, car in zip(people[12:], free):
                    p.ok("POST", f"/cars/{car}/reserve", {})
                r.system.kill_service("payments")
                black_hole = socket.socket()
                black_hole.bind(("127.0.0.1", PORTS["payments"][0]))
                black_hole.listen(200)
                ends = []
                for p, trip in zip(people, running):
                    took, answer = timed(lambda: p.ok("POST", f"/trips/{trip}/end", CITY))
                    assert answer["state"] == "BILLING", answer
                    ends.append(took)
                time.sleep(3)                           # the recovery loop is now busy with twelve bills
                fails = []
                for p, car in zip(people[12:], free):
                    fails.append(timed(lambda: p.call("POST", "/trips", {"car": car}))[0])
                with trips.db.transaction() as con:     # a trip whose lock was interrupted waits for the same loop
                    con.execute("UPDATE trip SET state='LOCKING', tries=0, next=0 WHERE id=?", (running[0],))
                began = time.perf_counter()
                wait_for(lambda: trips.load(running[0])["state"] != "LOCKING", 120)
                waited = time.perf_counter() - began
                black_hole.close()
                out[name] = {"end_ms": ms(ends), "failed_start_ms": ms(fails), "failed_start_p95_ms": ms(fails, 0.95),
                             "other_trip_waited_s": round(waited, 1)}
                print(name, out[name], flush=True)
        finally:
            os.environ.pop("KERB_BREAKER")
    return out


# -- E7 ------------------------------------------------------------------------------
def e7_capacity() -> dict:
    """Complete trips per second. Writers of one database either queue in order or sleep and try again (SQLite)."""
    out = {}
    for name, queue in (("queue", "1"), ("sleep", "0")):
        os.environ["KERB_QUEUE"] = queue
        out[name] = capacity()
    os.environ.pop("KERB_QUEUE")
    return out


def capacity() -> dict:
    out = {}
    with Running() as r:
        for clients in (1, 4, 16, 48):
            people, cars = r.people(clients), [r.car() for _ in range(clients)]
            stop, count, starts = time.perf_counter() + 8, [0] * clients, []

            def life(n):
                con = http.client.HTTPConnection("127.0.0.1", GATEWAY, timeout=30)
                head = {"Authorization": f"Bearer {people[n].bearer}", "Content-Type": "application/json"}

                def post(path, body):
                    con.request("POST", path, json.dumps(body), head)
                    answer = con.getresponse()
                    return json.loads(answer.read())
                while time.perf_counter() < stop:
                    post(f"/cars/{cars[n]}/reserve", {})
                    took, trip = timed(lambda: post("/trips", {"car": cars[n]}))
                    if trip.get("state") == "ACTIVE":
                        starts.append(took)
                        post(f"/trips/{trip['id']}/end", CITY)
                        count[n] += 1
                con.close()
            threads = [threading.Thread(target=life, args=(n,)) for n in range(clients)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            waiting = trips.db.one("SELECT count(*) n FROM trip WHERE state='BILLING'")["n"]
            began = time.perf_counter()
            wait_for(lambda: not trips.db.one("SELECT 1 FROM trip WHERE state='BILLING'"), 300)
            out[f"{clients} customers"] = {"trips_per_s": round(sum(count) / 8, 1), "start_ms": ms(starts), "start_p95_ms": ms(starts, .95),
                                           "unbilled_at_end": waiting, "billed_after_s": round(time.perf_counter() - began, 1)}
            print(clients, out[f"{clients} customers"], flush=True)
    return out


def main() -> None:
    path = ROOT / "bench.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    results["machine"] = {"os": platform.platform(), "python": platform.python_version(), "threads": os.cpu_count()}
    experiments = {"e1": e1_faults, "e2": e2_kills, "e3": e3_isolation, "e4": e4_distance, "e5": e5_map, "e6": e6_hanging,
                   "e7": e7_capacity}
    for name in sys.argv[1:] or experiments:
        results[name] = experiments[name]()
        print(name, json.dumps(results[name], indent=1), flush=True)
        path.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--load"]:
        print(load(json.loads(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 3.0))
    elif sys.argv[1:2] == ["--direct"]:
        direct_server()
    else:
        main()
