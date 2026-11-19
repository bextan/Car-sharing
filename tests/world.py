"""All services in one process, connected without a network, with faults on demand.

A remote call is a plain function call here, so a test can decide at every single call
whether the request is lost, arrives much too late, the answer is lost, or the calling process dies.
"""
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

os.environ["KERB_SYNC"] = "OFF"                      # tests do not survive power cuts and need not

from kerb import bank                                                                              # noqa: E402
from kerb.kit import db as kit_db, rpc                                                             # noqa: E402
from kerb.launcher import prepare                                                                  # noqa: E402
from kerb.services import accounts, damage, fleet, map as map_service, payments, pricing, trips    # noqa: E402

SERVICES = {"accounts": accounts, "fleet": fleet, "pricing": pricing, "payments": payments, "trips": trips,
            "damage": damage, "map": map_service}
CONSUMERS = [accounts.from_payments, fleet.from_damage, damage.from_trips]
CITY = {"lat": 51.34, "lon": 12.375}
KEY = "test-key"


class Crash(BaseException):
    """The process that makes the call dies. Nothing after this point is executed."""


class World:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kerb-test-"))
        os.environ["KERB_KEY"], os.environ["KERB_SECRET"] = KEY, "test-secret"
        prepare(self.dir)
        rpc.reset()
        map_service.model = map_service.Model()
        self.calls: list[str] = []
        self.faults: dict[int, str] = {}
        self.down: set[str] = set()
        self.before = None
        self.late: list[tuple] = []
        rpc.transport = self.transport

    def close(self):
        kit_db.close_pools()
        rpc.transport = rpc.http_transport
        shutil.rmtree(self.dir, ignore_errors=True)

    # -- network ----------------------------------------------------------------------
    def transport(self, service, method, path, body, headers, timeout, repeatable=True):
        number = len(self.calls)
        self.calls.append(f"{service} {path}")
        fault = self.faults.get(number)
        if self.before:
            self.before(service, path)
        if service in self.down or fault == "request lost":
            raise TimeoutError
        if fault == "late":                              # it lies in some queue and arrives when nobody expects it
            self.late.append((service, method, path, body, headers))
            raise TimeoutError
        if fault == "crash before":
            raise Crash
        answer = self.handle(service, method, path, body, headers)
        if fault == "answer lost":
            raise TimeoutError
        if fault == "crash after":
            raise Crash
        return answer

    def handle(self, service, method, path, body, headers):
        status, answer = SERVICES[service].service.answer(method, path, json.loads(json.dumps(body or {})), headers)
        return status, json.loads(json.dumps(answer))

    # -- people -----------------------------------------------------------------------
    def ask(self, service, method, path, body=None, customer=None, role="customer", key=KEY, caller=None):
        headers = {"X-Key": key, "X-Caller": caller}
        if customer:
            headers.update({"X-Customer": customer, "X-Role": role})
        return self.handle(service, method, path, body, headers)

    def ok(self, *args, **kw):
        status, answer = self.ask(*args, **kw)
        assert status == 200, (status, answer)
        return answer

    def staff(self, service, method, path, body=None):
        return self.ok(service, method, path, body, customer="staff-1", role="staff")

    def tariff(self, unlock=100, per_minute=29, day_cap=5900):
        return self.staff("pricing", "POST", "/tariffs", {"unlock": unlock, "per_minute": per_minute, "day_cap": day_cap})["tariff"]

    def car(self, charge=80, **where):
        plate = f"L-{time.time_ns() % 10**9}"
        return self.staff("fleet", "POST", "/cars", {"plate": plate, "model": "Mini", "charge": charge, **CITY, **where})["car"]

    def customer(self, card="tok_ok", verified=True):
        email = f"{time.time_ns()}@example.org"
        account = self.ok("accounts", "POST", "/accounts", {"email": email, "password": "long enough", "name": "X",
                                                            "licence": "L"})["account"]
        if verified:
            self.staff("accounts", "POST", f"/accounts/{account}/verify")
        if card:
            self.ok("payments", "POST", "/cards", {"token": card}, customer=account)
        return account

    def reserve(self, car, who):
        return self.ask("fleet", "POST", f"/cars/{car}/reserve", {}, customer=who)

    def begin(self, car, who):
        return self.ask("trips", "POST", "/trips", {"car": car}, customer=who)

    def end(self, trip, who, **where):
        return self.ask("trips", "POST", f"/trips/{trip}/end", {**CITY, **where}, customer=who)

    def ride(self, who=None, car=None):
        """A running trip: (customer, car, trip id)."""
        who, car = who or self.customer(), car or self.car()
        assert self.reserve(car, who)[0] == 200
        trip = self.ok("trips", "POST", "/trips", {"car": car}, customer=who)
        assert trip["state"] == "ACTIVE", trip
        return who, car, trip["id"]

    # -- time and background work ---------------------------------------------------------
    def settle(self, rounds=30):
        """What the background loops do until nothing is left, with the waiting times skipped."""
        self.faults, self.before = {}, None
        self.rest(rounds)
        while self.late:
            self.handle(*self.late.pop())
            self.rest(rounds)

    def rest(self, rounds):
        rpc.reset()
        for _ in range(rounds):
            work = trips.recover_once(now=time.time() + 3600)
            for consumer in CONSUMERS:
                work += consumer.pull()
            work += map_service.pull()
            if not work:
                return
            rpc.reset()
        raise AssertionError("the system does not come to rest")

    # -- what must always be true once the system is at rest -------------------------------
    def broken(self) -> list[str]:
        problems = []
        rows = trips.db.query("SELECT * FROM trip")
        active = {t["id"]: t for t in rows if t["state"] == "ACTIVE"}
        for t in rows:
            charges = bank.charges(t["id"])
            if t["state"] not in ("ACTIVE", "COMPLETED", "UNPAID", "CANCELLED"):
                problems.append(f"trip is stuck in {t['state']}")
            if t["state"] == "COMPLETED" and charges != [t["price"]]:
                problems.append(f"completed trip was charged {charges} instead of {t['price']}")
            if t["state"] in ("CANCELLED", "ACTIVE") and charges:
                problems.append(f"{t['state']} trip was charged {charges}")
        for trip in bank.open_holds():
            if trip not in active:
                problems.append("money stays blocked without a running trip")
        for car in fleet.db.query("SELECT * FROM car"):
            if car["state"] == "IN_USE" and car["trip"] not in active:
                problems.append("a car is unlocked without a running trip")
            if car["state"] != "IN_USE" and car["trip"]:
                problems.append("a car remembers a trip that does not have it")
        used = {c["trip"] for c in fleet.db.query("SELECT trip FROM car WHERE state='IN_USE'")}
        if set(active) - used:
            problems.append("a running trip has no car")
        people = [t["customer"] for t in active.values()]
        if len(people) != len(set(people)):
            problems.append("somebody has two running trips")
        return problems
