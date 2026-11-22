"""Behaviour of the services. The FR numbers refer to SRS.md."""
import itertools
import socket
import sqlite3
import threading
import time
import unittest
from unittest import mock

from world import CITY, KEY, Crash, World
from kerb import bank, gateway
from kerb.client import Client
from kerb.kit import events, rpc, token
from kerb.kit.web import Service
from kerb.services import accounts, damage, fleet, map as map_service, payments, pricing, trips


class Case(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.addCleanup(self.w.close)

    def refused(self, status, answer, text=""):
        self.assertEqual(answer[0], status, answer)
        self.assertIn(text, answer[1]["error"])

    def car_state(self, car):
        return fleet.db.one("SELECT state FROM car WHERE id=?", (car,))["state"]

    def trip(self, trip):
        return trips.load(trip)

    def whole(self):
        self.w.settle()
        self.assertEqual(self.w.broken(), [])


class Accounts(Case):
    GOOD = {"email": "a@example.org", "password": "long enough", "name": "Ana", "licence": "L1"}

    def test_registering(self):                                            # FR-01
        answer = self.w.ok("accounts", "POST", "/accounts", self.GOOD)
        self.assertFalse(answer["verified"])
        self.refused(409, self.w.ask("accounts", "POST", "/accounts", {**self.GOOD, "email": "A@example.org"}), "already")
        for bad in ({"password": "short"}, {"email": ""}, {"name": 5}, {"licence": "x" * 41}):
            self.assertEqual(self.w.ask("accounts", "POST", "/accounts", {**self.GOOD, "email": "b@x", **bad})[0], 400)

    def test_password_is_stored_only_as_a_salted_hash(self):               # FR-01
        for email in ("a@x", "b@x"):
            self.w.ok("accounts", "POST", "/accounts", {**self.GOOD, "email": email})
        rows = accounts.db.query("SELECT * FROM account")
        self.assertNotIn("long enough", str(rows))
        self.assertNotEqual(rows[0]["password"], rows[1]["password"])

    def test_signing_in(self):                                             # FR-02
        account = self.w.ok("accounts", "POST", "/accounts", self.GOOD)["account"]
        answer = self.w.ok("accounts", "POST", "/accounts/login", self.GOOD)
        self.assertEqual(token.verify(answer["token"])["sub"], account)
        wrong = self.w.ask("accounts", "POST", "/accounts/login", {**self.GOOD, "password": "not this one"})
        nobody = self.w.ask("accounts", "POST", "/accounts/login", {**self.GOOD, "email": "nobody@x"})
        self.assertEqual(wrong, nobody)
        self.refused(401, wrong)

    def test_tokens_cannot_be_forged_and_expire(self):                     # FR-02
        good = token.sign("a", "customer")
        body, mac = good.split(".")
        other = token.sign("a", "staff").split(".")[0]
        for bad in (other + "." + mac, body + "." + mac[:-4] + "AAAA", "", "x.y", "a.b.c", token.sign("a", "customer", hours=-1)):
            self.assertIsNone(token.verify(bad), bad)
        self.assertEqual(token.verify(good)["role"], "customer")

    def test_only_verified_licences_may_drive(self):                       # FR-03
        who, car = self.w.customer(verified=False), self.w.car()
        self.w.tariff()
        self.w.reserve(car, who)
        answer = self.w.begin(car, who)[1]
        self.assertEqual((answer["state"], answer["reason"]), ("CANCELLED", "the driving licence has not been verified yet"))
        self.w.staff("accounts", "POST", f"/accounts/{who}/verify")
        self.assertEqual(self.w.begin(car, who)[1]["state"], "ACTIVE")


class Map(Case):
    def near(self, **at):
        at = {**CITY, **at}
        map_service.pull()
        return [c["id"] for c in self.w.ok("map", "GET", f"/map?lat={at['lat']}&lon={at['lon']}")["cars"]]

    def test_nearest_cars_first_and_not_too_many(self):                    # FR-05
        far, close = self.w.car(lat=51.36), self.w.car(lat=51.341)
        self.w.car(lat=51.60)
        self.assertEqual(self.near(), [close, far])
        for _ in range(map_service.MAX_CARS):
            self.w.car()
        self.assertEqual(len(self.near()), map_service.MAX_CARS)

    def test_map_works_across_cells_and_negative_coordinates(self):        # FR-05
        car = self.w.car(lat=-0.001, lon=-0.001)
        self.assertEqual(self.near(lat=0.001, lon=0.001), [car])

    def test_bad_position_is_refused(self):                                # FR-05
        for query in ("", "?lat=x&lon=1", "?lat=1"):
            self.assertEqual(self.w.ask("map", "GET", "/map" + query)[0], 400)

    def test_empty_batteries_and_taken_cars_are_not_shown(self):           # FR-06
        self.w.tariff()
        low, ok, taken = self.w.car(charge=14), self.w.car(charge=15), self.w.car()
        self.w.reserve(taken, self.w.customer())
        self.assertEqual(self.near(), [ok])
        self.assertNotIn(low, self.near())

    def test_map_follows_a_moved_car(self):                                # FR-07
        self.w.tariff()
        who, car, trip = self.w.ride()
        self.assertEqual(self.near(), [])
        self.w.end(trip, who, lat=51.35, lon=12.40)
        self.assertEqual(self.near(), [car])
        row = map_service.model.cars[car]
        self.assertEqual((row["lat"], row["lon"]), (51.35, 12.40))
        self.assertEqual(sum(len(c) for c in map_service.model.cells.values()), 1)

    def test_map_keeps_its_last_state_while_fleet_is_down(self):           # FR-07
        car = self.w.car()
        self.assertEqual(self.near(), [car])
        self.w.down.add("fleet")
        with self.assertRaises(rpc.Unavailable):
            map_service.pull()
        self.assertEqual(len(self.w.ok("map", "GET", "/map?lat=51.34&lon=12.375")["cars"]), 1)

    def test_map_is_complete_again_after_a_restart(self):                  # FR-07
        cars = {self.w.car() for _ in range(5)}
        self.near()
        map_service.model = map_service.Model()
        self.assertEqual(set(self.near()), cars)


class Reservation(Case):
    def test_reserved_for_fifteen_minutes(self):                           # FR-08
        car, who = self.w.car(), self.w.customer()
        until = self.w.reserve(car, who)[1]["until"]
        self.assertAlmostEqual(until - time.time(), 900, delta=2)

    def test_unusable_cars_cannot_be_reserved(self):                       # FR-08
        self.refused(409, self.w.reserve(self.w.car(charge=14), self.w.customer()))
        self.refused(409, self.w.reserve(999, self.w.customer()))

    def test_thirty_people_want_one_car(self):                             # FR-09
        car, people = self.w.car(), [f"p{n}" for n in range(30)]
        results, gate = [], threading.Barrier(30)

        def person(who):
            gate.wait()
            results.append(self.w.reserve(car, who)[0])
        threads = [threading.Thread(target=person, args=(p,)) for p in people]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((results.count(200), results.count(409)), (1, 29))

    def test_one_reservation_per_person(self):                             # FR-10
        a, b, who = self.w.car(), self.w.car(), self.w.customer()
        self.w.reserve(a, who)
        self.refused(409, self.w.reserve(b, who), "one car")
        self.assertEqual(self.car_state(b), "AVAILABLE")

    def test_releasing(self):                                              # FR-11
        car, who, other = self.w.car(), self.w.customer(), self.w.customer()
        self.w.reserve(car, who)
        self.refused(409, self.w.ask("fleet", "POST", f"/cars/{car}/release", {}, customer=other))
        self.w.ok("fleet", "POST", f"/cars/{car}/release", {}, customer=who)
        self.assertEqual(self.w.reserve(car, other)[0], 200)

    def test_reservation_expires(self):                                    # FR-12
        car, who, other = self.w.car(), self.w.customer(), self.w.customer()
        self.w.reserve(car, who)
        with mock.patch.object(fleet.time, "time", return_value=time.time() + 901):
            self.assertEqual(self.w.reserve(car, other)[0], 200)

    def test_expired_reservation_cannot_start_a_trip(self):                # FR-12
        self.w.tariff()
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        with fleet.db.transaction() as con:
            con.execute("UPDATE car SET until=?", (time.time() - 1,))
        self.assertEqual(self.w.begin(car, who)[1]["state"], "CANCELLED")
        self.whole()

    def test_expired_reservations_reappear_on_the_map(self):               # FR-12
        car = self.w.car()
        self.w.reserve(car, self.w.customer())
        map_service.pull()
        self.assertEqual(map_service.model.cars, {})
        with fleet.db.transaction() as con:
            self.assertEqual(fleet.expire(con, time.time() + 901), 1)
        map_service.pull()
        self.assertIn(car, map_service.model.cars)


class Start(Case):
    def setUp(self):
        super().setUp()
        self.w.tariff()

    def test_normal_start(self):                                           # FR-13
        who, car, trip = self.w.ride()
        self.assertEqual(self.car_state(car), "IN_USE")
        self.assertEqual(payments.payment(trip)["hold"], 5000)
        self.assertEqual(bank.open_holds(), [trip])
        self.whole()

    def test_reasons_against_a_start(self):                                # FR-13
        cases = {"not reserved": (self.w.customer(), False), "declined": (self.w.customer("tok_declined"), True),
                 "no payment card": (self.w.customer(card=None), True), "licence": (self.w.customer(verified=False), True)}
        for text, (who, reserve) in cases.items():
            with self.subTest(text):
                car = self.w.car()
                if reserve:
                    self.w.reserve(car, who)
                answer = self.w.begin(car, who)[1]
                self.assertEqual(answer["state"], "CANCELLED")
                self.assertIn(text, answer["reason"])
        self.whole()

    def test_start_without_a_tariff_is_cancelled(self):                    # FR-13
        with pricing.db.transaction() as con:
            con.execute("DELETE FROM tariff")
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.assertEqual(self.w.begin(car, who)[1]["state"], "CANCELLED")
        self.whole()

    def test_car_of_somebody_else_cannot_be_taken(self):                   # FR-13
        car, a, b = self.w.car(), self.w.customer(), self.w.customer()
        self.w.reserve(car, a)
        self.assertEqual(self.w.begin(car, b)[1]["state"], "CANCELLED")
        self.assertEqual(self.w.begin(car, a)[1]["state"], "ACTIVE")
        self.whole()

    def test_car_that_does_not_answer_costs_nothing(self):                 # FR-14
        car, who = self.w.car(), self.w.customer()
        self.w.staff("fleet", "POST", f"/cars/{car}/offline", {"offline": 1})
        self.w.reserve(car, who)
        answer = self.w.begin(car, who)[1]
        self.assertEqual((answer["state"], answer["reason"]), ("CANCELLED", "the car does not answer"))
        self.assertEqual(bank.open_holds(), [])
        self.assertEqual(self.car_state(car), "RESERVED")
        self.whole()

    def test_delayed_hold_after_cancellation_is_refused(self):             # FR-14
        self.w.ok("payments", "POST", "/internal/payments/t1/release", {"customer": "c"}, caller="trips")
        with payments.db.transaction() as con:
            con.execute("INSERT INTO card VALUES('c','tok_ok')")
        self.refused(409, self.w.ask("payments", "POST", "/internal/payments/t1/hold", {"customer": "c", "amount": 1}, caller="trips"))
        self.assertEqual(bank.open_holds(), [])

    def test_cancellation_overtakes_a_hold_in_progress(self):              # FR-14
        with payments.db.transaction() as con:
            con.execute("INSERT INTO card VALUES('c','tok_ok')")
        real = bank.carry_out
        for first in (True, False):                                        # just before and just after the bank has acted
            trip = f"t{first}"

            def slow(key, *args):
                def release():
                    if key == f"{trip}:hold":
                        self.w.ok("payments", "POST", f"/internal/payments/{trip}/release", {"customer": "c"}, caller="trips")
                first and release()
                result = real(key, *args)
                first or release()
                return result
            with mock.patch.object(bank, "carry_out", slow):
                self.refused(409, self.w.ask("payments", "POST", f"/internal/payments/{trip}/hold", {"customer": "c", "amount": 1},
                                             caller="trips"))
            self.assertEqual(bank.open_holds(), [])

    def test_delayed_take_after_cancellation_is_refused(self):             # FR-14
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.w.ok("fleet", "POST", f"/internal/cars/{car}/untake", {"trip": "t1"}, caller="trips")
        self.refused(409, self.w.ask("fleet", "POST", f"/internal/cars/{car}/take", {"trip": "t1", "customer": who}, caller="trips"))
        self.assertEqual(self.car_state(car), "RESERVED")

    def test_double_tap_starts_one_trip(self):                             # FR-15
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        answers, gate = [], threading.Barrier(6)

        def tap():
            gate.wait()
            answers.append(self.w.begin(car, who))
        threads = [threading.Thread(target=tap) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual({a[0] for a in answers}, {200})
        self.assertEqual(len({a[1]["id"] for a in answers}), 1)
        self.whole()

    def test_second_trip_with_another_car_is_refused(self):                # FR-15
        who, _, _ = self.w.ride()
        other = self.w.car()
        self.w.reserve(other, who)
        self.refused(409, self.w.begin(other, who), "running trip")

    def test_start_that_takes_too_long_is_cancelled(self):                 # FR-16
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.w.down.add("payments")
        self.assertEqual(self.w.begin(car, who)[1]["state"], "STARTING")
        with mock.patch.object(trips.time, "time", return_value=time.time() + trips.START_LIMIT_S + 1):
            trips.recover_once(now=time.time() + 99)
        self.w.down.clear()
        self.w.settle()
        answer = self.w.ok("trips", "GET", "/trips", customer=who)["trips"][0]
        self.assertEqual((answer["state"], answer["reason"]), ("CANCELLED", "the start took too long"))
        self.assertEqual(self.w.broken(), [])

    def test_short_interruption_is_bridged(self):                          # FR-16
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.w.down.add("fleet")
        trip = self.w.begin(car, who)[1]
        self.assertEqual(trip["state"], "STARTING")
        self.w.down.clear()
        self.whole()
        self.assertEqual(self.trip(trip["id"])["state"], "ACTIVE")

    def test_recovery_leaves_a_fresh_request_alone(self):                  # FR-17
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.w.faults = {0: "crash before"}
        with self.assertRaises(Crash):
            self.w.begin(car, who)
        self.w.faults = {}
        self.assertEqual(trips.recover_once(), 0)
        self.assertEqual(trips.recover_once(now=time.time() + trips.GRACE_S + 1), 1)

    def test_two_workers_on_one_trip_do_not_contradict_each_other(self):   # FR-17
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        done = []

        def meanwhile(service, path):
            if path.endswith("/take") and not done:
                done.append(1)
                t = trips.db.one("SELECT id FROM trip")["id"]
                trips.become(t, "STARTING", "CANCELLING", reason="another worker gave up")
                trips.advance(t)
        self.w.before = meanwhile
        self.w.begin(car, who)
        self.whole()
        self.assertEqual(trips.db.one("SELECT state FROM trip")["state"], "CANCELLED")

    def test_unexpected_refusal_while_undoing_stays_visible(self):         # FR-31
        car, who = self.w.car(), self.w.customer("tok_declined")
        self.w.reserve(car, who)

        def refuse(service, path):
            if path.endswith("/untake"):
                raise rpc.Refused(409, "impossible")
        self.w.before = refuse
        self.assertEqual(self.w.begin(car, who)[1]["state"], "CANCELLING")
        waiting = self.w.staff("trips", "GET", "/unfinished-trips")["trips"]
        self.assertEqual([(t["state"], t["tries"]) for t in waiting], [("CANCELLING", 1)])
        self.whole()


class End(Case):
    def setUp(self):
        super().setUp()
        self.tariff = self.w.tariff()

    def drive(self, seconds, **kw):
        who, car, trip = self.w.ride(**kw)
        with trips.db.transaction() as con:
            con.execute("UPDATE trip SET started=started-? WHERE id=?", (seconds, trip))
        return who, car, trip

    def test_normal_end(self):                                             # FR-18
        who, car, trip = self.drive(61)
        self.assertEqual(self.w.end(trip, who)[1]["state"], "BILLING")
        self.assertEqual(self.car_state(car), "AVAILABLE")
        self.whole()
        t = self.trip(trip)
        self.assertEqual((t["state"], t["minutes"], t["price"]), ("COMPLETED", 2, 158))

    def test_trip_cannot_end_outside_the_area(self):                       # FR-18
        who, car, trip = self.w.ride()
        for where in ({"lat": 51.27}, {"lat": 51.41}, {"lon": 12.27}, {"lon": 12.49}):
            self.refused(422, self.w.end(trip, who, **where), "area")
        self.assertEqual((self.trip(trip)["state"], self.trip(trip)["ended"]), ("ACTIVE", None))
        self.assertEqual(self.car_state(car), "IN_USE")
        self.assertEqual(self.w.end(trip, who)[0], 200)
        self.whole()

    def test_only_the_driver_can_end_or_see_a_trip(self):                  # FR-18
        _, _, trip = self.w.ride()
        other = self.w.customer()
        self.refused(404, self.w.end(trip, other))
        self.refused(404, self.w.ask("trips", "GET", f"/trips/{trip}", customer=other))

    def test_cancelled_trip_cannot_be_ended(self):                         # FR-18
        who, car = self.w.customer("tok_declined"), self.w.car()
        self.w.reserve(car, who)
        trip = self.w.begin(car, who)[1]["id"]
        self.refused(409, self.w.end(trip, who))

    def test_ending_twice_changes_nothing(self):                           # FR-18
        who, _, trip = self.w.ride()
        self.w.end(trip, who)
        ended = self.trip(trip)["ended"]
        self.assertEqual(self.w.end(trip, who)[0], 200)
        self.assertEqual(self.trip(trip)["ended"], ended)
        self.whole()

    def test_ending_needs_only_fleet(self):                                # FR-19
        who, car, trip = self.w.ride()
        self.w.down = {"payments", "pricing", "accounts", "damage", "map"}
        self.assertEqual(self.w.end(trip, who)[1]["state"], "BILLING")
        self.assertEqual(self.car_state(car), "AVAILABLE")
        self.assertNotIn("payments", " ".join(self.w.calls[-1:]))
        self.w.down = set()
        self.whole()
        self.assertEqual(self.trip(trip)["state"], "COMPLETED")

    def test_time_stops_when_the_customer_ends_not_when_the_bill_is_made(self):   # FR-19
        who, _, trip = self.drive(30)
        self.w.down = {"pricing"}
        self.w.end(trip, who)
        self.w.down = set()
        with mock.patch.object(trips.time, "time", return_value=time.time() + 7200):
            self.w.settle()
        self.assertEqual(self.trip(trip)["minutes"], 1)

    def test_fleet_failure_while_ending_is_repeated(self):                 # FR-19
        who, car, trip = self.w.ride()
        self.w.down = {"fleet"}
        self.assertEqual(self.w.end(trip, who)[1]["state"], "LOCKING")
        self.w.down = set()
        self.whole()
        self.assertEqual(self.trip(trip)["state"], "COMPLETED")

    def test_tariff_of_the_start_counts(self):                             # FR-20
        who, _, trip = self.drive(61)
        self.w.tariff(unlock=9999, per_minute=9999, day_cap=10**6)
        self.w.end(trip, who)
        self.whole()
        self.assertEqual(self.trip(trip)["price"], 158)

    def test_charged_once_although_answers_get_lost(self):                 # FR-21
        who, _, trip = self.w.ride()
        self.w.end(trip, who)
        for _ in range(4):
            self.w.faults = {len(self.w.calls) + 1: "answer lost"}       # call 0 is the quote, call 1 the charge
            rpc.reset()
            trips.recover_once(now=time.time() + 3600)
        self.assertEqual(self.trip(trip)["state"], "BILLING")
        self.whole()
        self.assertEqual(len(bank.charges(trip)), 1)

    def test_crash_between_bank_and_own_records(self):                       # FR-21
        who, _, trip = self.w.ride()
        self.w.end(trip, who)
        with mock.patch.object(payments, "settle", side_effect=Crash):
            with self.assertRaises(Crash):
                trips.recover_once(now=time.time() + 3600)
        self.assertEqual(payments.payment(trip)["state"], "HELD")
        self.whole()
        self.assertEqual(len(bank.charges(trip)), 1)
        self.assertEqual(len(payments.db.query("SELECT * FROM event WHERE type='Captured'")), 1)

    def test_declined_charge_becomes_a_debt(self):                         # FR-22
        who, _, trip = self.w.ride(who=self.w.customer("tok_broke"))
        self.w.end(trip, who)
        self.whole()
        self.assertEqual(self.trip(trip)["state"], "UNPAID")
        self.assertEqual(self.w.ok("accounts", "GET", "/accounts/me", customer=who)["debts"], 1)
        self.assertEqual(bank.open_holds(), [])

    def test_debtor_may_not_start(self):                                   # FR-04
        who, car, trip = self.w.ride(who=self.w.customer("tok_broke"))
        self.w.end(trip, who)
        self.w.settle()
        self.w.reserve(car, who)
        answer = self.w.begin(car, who)[1]
        self.assertEqual((answer["state"], answer["reason"]), ("CANCELLED", "there is an unpaid trip"))
        self.whole()

    def test_paying_a_debt_opens_the_account(self):                        # FR-23
        who, car, trip = self.w.ride(who=self.w.customer("tok_broke"))
        self.w.end(trip, who)
        self.w.settle()
        self.assertEqual(self.w.ok("payments", "GET", "/debts", customer=who)["debts"], [{"trip": trip, "amount": 129}])
        self.refused(402, self.w.ask("payments", "POST", f"/debts/{trip}/pay", {}, customer=who))
        self.refused(404, self.w.ask("payments", "POST", f"/debts/{trip}/pay", {}, customer=self.w.customer()))
        self.w.ok("payments", "POST", "/cards", {"token": "tok_ok"}, customer=who)
        self.w.ok("payments", "POST", f"/debts/{trip}/pay", {}, customer=who)
        self.refused(404, self.w.ask("payments", "POST", f"/debts/{trip}/pay", {}, customer=who))
        self.w.settle()
        self.assertEqual(bank.charges(trip), [129])
        self.assertEqual(self.w.ok("accounts", "GET", "/accounts/me", customer=who)["debts"], 0)
        self.w.reserve(car, who)
        self.assertEqual(self.w.begin(car, who)[1]["state"], "ACTIVE")


class Saga(Case):
    """Every remote call of a whole trip, every kind of fault, one after the other."""
    KINDS = ("request lost", "answer lost", "late", "crash before", "crash after")

    def attempt(self, faults):
        w = self.w
        w.calls, w.faults = [], {}
        who, car = w.customer(), w.car()
        w.reserve(car, who)
        w.calls, w.faults = [], dict(faults)
        rpc.reset()
        try:
            trip = w.begin(car, who)[1]
            if trip.get("state") == "ACTIVE":
                w.end(trip["id"], who)
                rpc.reset()
                trips.recover_once(now=time.time() + 3600)
        except Crash:
            pass
        w.settle()
        return w.broken()

    def test_no_single_fault_leaves_anything_broken(self):                 # FR-17
        self.w.tariff()
        self.assertEqual(self.attempt({}), [])
        calls = [c.split("/")[-1] for c in self.w.calls]
        self.assertEqual(calls[:7], ["may-drive", "current", "hold", "take", "give-back", "quotes", "capture"])
        self.assertEqual(trips.db.one("SELECT state FROM trip")["state"], "COMPLETED")
        for number, kind in itertools.product(range(7), self.KINDS):
            with self.subTest(call=number, kind=kind):
                self.assertEqual(self.attempt({number: kind}), [])

    def test_lost_messages_do_not_cost_the_customer_the_trip(self):        # FR-16
        self.w.tariff()
        for number, kind in itertools.product(range(4), self.KINDS):
            with self.subTest(call=number, kind=kind):
                who, car = self.w.customer(), self.w.car()
                self.w.reserve(car, who)
                self.w.calls, self.w.faults = [], {number: kind}
                rpc.reset()
                try:
                    self.w.begin(car, who)
                except Crash:
                    pass
                self.whole()
                self.assertEqual(self.w.ok("trips", "GET", "/trips", customer=who)["trips"][0]["state"], "ACTIVE")

    def test_no_crash_at_a_write_leaves_anything_broken(self):             # FR-17
        self.w.tariff()
        for number, after in itertools.product(range(5), (False, True)):
            with self.subTest(write=number, after=after):
                count, real = itertools.count(), trips.become

                def dying(*args, **kw):
                    hit = next(count) == number
                    if hit and not after:
                        raise Crash
                    result = real(*args, **kw)
                    if hit:
                        raise Crash
                    return result
                with mock.patch.object(trips, "become", dying):
                    who, car = self.w.customer(), self.w.car()
                    self.w.reserve(car, who)
                    try:
                        trip = self.w.begin(car, who)[1]
                        self.w.end(trip["id"], who)
                        trips.recover_once(now=time.time() + 3600)
                    except Crash:
                        pass
                self.whole()


class Pricing(Case):
    T = {"unlock": 100, "per_minute": 29, "day_cap": 5900}

    def test_price(self):                                                  # FR-25
        for minutes, cents in ((1, 129), (10, 390), (203, 5987), (204, 6000), (1440, 6000), (1441, 6029), (2880, 11900)):
            self.assertEqual(pricing.price(self.T, minutes), cents, minutes)

    def test_started_minutes_count(self):                                  # FR-25
        self.assertEqual([pricing.started_minutes(s) for s in (0, 1, 60, 60.1, 3600)], [1, 1, 1, 2, 60])

    def test_tariffs_have_a_beginning(self):                               # FR-24
        old = self.w.tariff()
        self.w.staff("pricing", "POST", "/tariffs", {**self.T, "valid_from": time.time() + 3600})
        self.assertEqual(self.w.ok("pricing", "GET", "/tariffs/current")["id"], old)
        new = self.w.tariff()
        self.assertEqual(self.w.ok("pricing", "GET", "/tariffs/current")["id"], new)

    def test_amounts_are_whole_positive_cents(self):                       # FR-24
        for bad in (1.5, -1, "100", True, None):
            status, _ = self.w.ask("pricing", "POST", "/tariffs", {**self.T, "unlock": bad}, customer="s", role="staff")
            self.assertEqual(status, 400, bad)


class Damage(Case):
    def report(self, car, severity="serious"):
        return self.w.ok("damage", "POST", "/damage-reports", {"car": car, "severity": severity, "text": "x"}, customer="passer-by")["report"]

    def close_report(self, number):
        self.w.staff("damage", "POST", f"/damage-reports/{number}/close")

    def test_minor_damage_does_not_block(self):                            # FR-26
        car = self.w.car()
        self.report(car, "minor")
        self.w.settle()
        self.assertEqual(self.car_state(car), "AVAILABLE")
        self.assertEqual(len(self.w.staff("damage", "GET", "/damage-reports")["reports"]), 1)

    def test_serious_damage_blocks_also_a_reserved_car(self):              # FR-27
        car, who = self.w.car(), self.w.customer()
        self.w.reserve(car, who)
        self.report(car)
        self.w.settle()
        self.assertEqual(self.car_state(car), "BLOCKED")
        self.refused(409, self.w.reserve(car, self.w.customer()))
        self.assertEqual(self.w.reserve(self.w.car(), who)[0], 200)

    def test_running_trip_goes_on_and_the_car_is_blocked_afterwards(self):  # FR-27
        self.w.tariff()
        who, car, trip = self.w.ride()
        self.report(car)
        self.w.settle()
        self.assertEqual(self.car_state(car), "IN_USE")
        self.w.end(trip, who)
        self.assertEqual(self.car_state(car), "BLOCKED")
        self.whole()

    def test_cancelled_start_of_a_damaged_car_leaves_it_blocked(self):     # FR-27
        self.w.tariff()
        who, car, trip = self.w.ride()
        self.report(car)
        self.w.settle()
        self.w.ok("fleet", "POST", f"/internal/cars/{car}/untake", {"trip": trip}, caller="trips")
        self.assertEqual(self.car_state(car), "BLOCKED")

    def test_car_returns_when_all_serious_reports_are_closed(self):        # FR-28
        car = self.w.car()
        first, second = self.report(car), self.report(car)
        self.w.settle()
        self.close_report(first)
        self.w.settle()
        self.assertEqual(self.car_state(car), "BLOCKED")
        self.close_report(second)
        self.w.settle()
        self.assertEqual(self.car_state(car), "AVAILABLE")
        self.refused(409, self.w.ask("damage", "POST", f"/damage-reports/{first}/close", {}, customer="s", role="staff"))

    def test_last_driver_is_recorded(self):                                # FR-29
        self.w.tariff()
        car = self.w.car()
        for _ in range(2):
            who, _, trip = self.w.ride(car=car)
            self.w.end(trip, who)
            self.w.settle()
        self.report(car, "minor")
        self.assertEqual(damage.db.one("SELECT last_driver FROM report")["last_driver"], who)


class Operations(Case):
    def test_staff_manage_cars(self):                                      # FR-30
        car = self.w.car()
        self.w.staff("fleet", "POST", f"/cars/{car}/offline", {"offline": 1})
        row = self.w.staff("fleet", "GET", "/cars")["cars"][0]
        self.assertEqual((row["id"], row["state"], row["offline"]), (car, "AVAILABLE", 1))
        for bad in ({"charge": 101}, {"charge": 1.5}, {"lat": 91}, {"plate": ""}):
            body = {"plate": "X", "model": "m", "charge": 50, **CITY, **bad}
            self.assertEqual(self.w.ask("fleet", "POST", "/cars", body, customer="s", role="staff")[0], 400)

    def test_unfinished_trips_are_listed_with_the_reason(self):            # FR-31
        self.w.tariff()
        who, _, trip = self.w.ride()
        self.w.down = {"pricing"}
        self.w.end(trip, who)
        rpc.reset()
        trips.recover_once(now=time.time() + 3600)
        row, = self.w.staff("trips", "GET", "/unfinished-trips")["trips"]
        self.assertEqual((row["id"], row["state"], row["tries"]), (trip, "BILLING", 1))
        self.assertIn("pricing", row["reason"])

    def test_waiting_times_between_attempts_grow_and_have_a_limit(self):   # FR-31
        self.w.tariff()
        who, _, trip = self.w.ride()
        self.w.down = {"pricing"}
        self.w.end(trip, who)
        waits = []
        for _ in range(9):
            rpc.reset()
            trips.advance(trip)
            waits.append(round(self.trip(trip)["next"] - time.time(), 1))
        self.assertEqual(waits, [0.2, 0.5, 1.0, 2.0, 4.0, 8.0, 10.0, 10.0, 10.0])


class Events(Case):
    def test_event_and_change_belong_together(self):                       # FR-07
        car = self.w.car()
        with mock.patch.object(events, "publish", side_effect=sqlite3.OperationalError):
            self.assertEqual(self.w.reserve(car, "p")[0], 503)
        self.assertEqual(self.car_state(car), "AVAILABLE")

    def test_an_event_takes_effect_once(self):                             # FR-22
        with payments.db.transaction() as con:
            events.publish(con, "CaptureFailed", customer="c", trip="t", amount=1)
        with accounts.db.transaction() as con:
            con.execute("INSERT INTO account VALUES('c','e','s','p','n','l','customer',1,0)")
        stale = self.w.ok("payments", "GET", "/internal/events?after=0", caller="accounts")
        accounts.from_payments.pull()
        with mock.patch.object(rpc, "call", return_value=stale):
            accounts.from_payments.pull()
        self.assertEqual(accounts.db.one("SELECT debts FROM account")["debts"], 1)

    def test_effect_and_position_belong_together(self):                    # FR-22
        with payments.db.transaction() as con:
            events.publish(con, "CaptureFailed", customer="c", trip="t", amount=1)
        broken = events.Consumer("accounts", accounts.db, "payments", {"CaptureFailed": mock.Mock(side_effect=ValueError)})
        with self.assertRaises(ValueError):
            broken.pull()
        self.assertIsNone(accounts.db.one("SELECT * FROM position"))

    def test_long_feeds_are_read_in_parts(self):                           # FR-07
        with fleet.db.transaction() as con:
            for _ in range(events.BATCH + 7):
                events.publish(con, "Other")
        self.assertEqual([map_service.pull() for _ in range(3)], [events.BATCH, 7, 0])


class Calls(Case):
    def test_three_outcomes_of_a_call(self):                               # FR-17
        outcomes = {200: "answer", 409: rpc.Refused, 503: rpc.Unavailable, 500: rpc.Unavailable}
        for status, expected in outcomes.items():
            rpc.reset()
            with mock.patch.object(rpc, "transport", return_value=(status, {"error": "x"})):
                if expected == "answer":
                    self.assertEqual(rpc.call("a", "b", "GET", "/"), {"error": "x"})
                else:
                    with self.assertRaises(expected):
                        rpc.call("a", "b", "GET", "/")
        with mock.patch.object(rpc, "transport", side_effect=TimeoutError), self.assertRaises(rpc.Unavailable):
            rpc.call("a", "b", "GET", "/")

    def test_breaker_opens_and_closes_again(self):                         # FR-35
        transport = mock.Mock(side_effect=TimeoutError)
        with mock.patch.object(rpc, "transport", transport):
            for _ in range(6):
                with self.assertRaises(rpc.Unavailable):
                    rpc.call("a", "b", "GET", "/")
            self.assertEqual(transport.call_count, rpc.FAILURES_TO_OPEN)
            with mock.patch.object(rpc.time, "monotonic", return_value=time.monotonic() + rpc.OPEN_S + 1):
                transport.side_effect, transport.return_value = None, (200, {})
                rpc.call("a", "b", "GET", "/")
            self.assertEqual(rpc._breakers["b"].failures, 0)

    def test_refusals_do_not_open_the_breaker(self):                       # FR-35
        with mock.patch.object(rpc, "transport", return_value=(409, {})):
            for _ in range(5):
                with self.assertRaises(rpc.Refused):
                    rpc.call("a", "b", "GET", "/")

    def test_next_instance_is_asked_if_one_does_not_run(self):             # FR-35
        server = Service("x").serve(0)
        try:
            with mock.patch.object(rpc, "ports", return_value=[1, server.server_address[1]]):
                for _ in range(4):
                    self.assertEqual(rpc.http_transport("x", "GET", "/health", None, {}, 5)[0], 200)
        finally:
            server.shutdown()
            server.server_close()


class Access(Case):
    INTERNAL = (("accounts", "GET", "/internal/accounts/x/may-drive"), ("fleet", "POST", "/internal/cars/1/take"),
                ("payments", "POST", "/internal/payments/t/capture"), ("pricing", "POST", "/internal/quotes"),
                ("fleet", "GET", "/internal/events"))
    STAFF = (("fleet", "POST", "/cars"), ("fleet", "GET", "/cars"), ("pricing", "POST", "/tariffs"),
             ("accounts", "POST", "/accounts/x/verify"), ("damage", "GET", "/damage-reports"),
             ("damage", "POST", "/damage-reports/1/close"), ("trips", "GET", "/unfinished-trips"),
             ("fleet", "POST", "/cars/1/offline"))
    CUSTOMER = (("trips", "POST", "/trips"), ("trips", "GET", "/trips"), ("fleet", "POST", "/cars/1/reserve"),
                ("payments", "POST", "/cards"), ("payments", "GET", "/debts"), ("damage", "POST", "/damage-reports"),
                ("accounts", "GET", "/accounts/me"))

    def test_nothing_works_without_the_key_of_the_gateway(self):           # FR-32
        for service, method, path in self.INTERNAL + self.STAFF + self.CUSTOMER:
            with self.subTest(path):
                self.refused(403, self.w.ask(service, method, path, customer="c", role="staff", key="wrong", caller="x"))

    def test_customers_cannot_use_internal_addresses(self):                # FR-32
        for service, method, path in self.INTERNAL:
            self.refused(403, self.w.ask(service, method, path, customer="c", role="staff"))

    def test_roles(self):                                                  # FR-33
        for service, method, path in self.STAFF:
            self.refused(403, self.w.ask(service, method, path, customer="c", role="customer"))
        for service, method, path in self.CUSTOMER:
            self.refused(401, self.w.ask(service, method, path))

    def test_rate_limit_refuses_and_recovers(self):                        # FR-34
        limit = gateway.RateLimit(per_minute=3)
        self.assertEqual([limit.allow("a", 0.0) for _ in range(4)], [True, True, True, False])
        self.assertTrue(limit.allow("a", 21.0))


class Gateway(Case):
    def setUp(self):
        super().setUp()
        self.seen = []
        patcher = mock.patch.object(rpc, "http_transport", self.record)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = gateway.make_server(0, gateway.RateLimit(5))
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.error = None

    def record(self, service, method, path, body, headers, timeout, repeatable):
        self.seen.append((service, headers, repeatable))
        if self.error:
            raise self.error
        return 200, {}

    def test_identity_comes_only_from_a_valid_token(self):                 # FR-32
        Client(self.port, token.sign("c1", "customer")).ok("GET", "/trips")
        Client(self.port, "forged.token").ok("GET", "/trips")
        self.assertEqual([h.get("X-Customer") for _, h, _ in self.seen], ["c1", None])
        self.assertTrue(all(h["X-Key"] == KEY and "X-Caller" not in h for _, h, _ in self.seen))

    def test_internal_addresses_do_not_exist_outside(self):                # FR-32
        for path in ("/internal/events", "/internal/cars/1/take", "/health", "/unknown"):
            self.assertEqual(Client(self.port).call("GET", path)[0], 404)
        self.assertEqual(self.seen, [])

    def test_every_route_leads_to_a_service(self):                         # FR-32
        for first, service in gateway.ROUTES.items():
            Client(self.port, token.sign("c", "customer")).ok("GET", f"/{first}")
            self.assertEqual(self.seen[-1][0], service)

    def test_strangers_are_limited_and_customers_are_not(self):            # FR-34
        known = Client(self.port, token.sign("c", "customer"))
        self.assertEqual({known.call("GET", "/trips")[0] for _ in range(8)}, {200})
        self.assertEqual([Client(self.port).call("GET", "/map")[0] for _ in range(7)], [200] * 5 + [429] * 2)

    def test_missing_service_gives_a_clear_message(self):                  # FR-35
        self.error = ConnectionRefusedError()
        self.refused(503, Client(self.port).call("GET", "/map"), "not available")

    def test_writes_are_never_sent_twice(self):                            # FR-36
        c = Client(self.port, token.sign("c", "customer"))
        c.ok("GET", "/trips")
        c.ok("POST", "/trips", {})
        self.assertEqual([r for _, _, r in self.seen], [True, False])


class Repetition(Case):
    """Connections are kept, and they can die at any moment."""

    def setUp(self):
        super().setUp()
        self.count = []
        self.server = None
        self.restart()
        self.port = self.server.server_address[1]
        patcher = mock.patch.object(rpc, "ports", side_effect=lambda _: [self.server.server_address[1]])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.stop)

    def restart(self):
        service = Service("x")
        service.route("GET", "/n", "public")(lambda req: self.count.append(1) or {})
        service.route("POST", "/n", "public")(lambda req: self.count.append(1) or {})
        self.server = service.serve(0)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def send(self, method):
        return rpc.http_transport("x", method, "/n", {}, {}, 5, method == "GET")[0]

    def test_dead_connection_is_noticed_before_sending(self):              # FR-36
        self.send("POST")
        con = rpc._idle[self.port][0]
        con.sock.close()
        con.sock, other = socket.socketpair()
        other.close()                                                     # the other side has gone away
        with mock.patch.object(con, "request", side_effect=AssertionError("sent into a dead connection")):
            self.assertEqual(self.send("POST"), 200)
        self.assertEqual(len(self.count), 2)

    def test_connection_that_dies_while_in_use_is_repeated_only_for_reading(self):   # FR-36
        self.send("GET")
        with mock.patch.object(rpc._idle[self.port][0], "request", side_effect=ConnectionResetError):
            self.assertEqual(self.send("GET"), 200)
        with mock.patch.object(rpc._idle[self.port][0], "request", side_effect=ConnectionResetError):
            with self.assertRaises(ConnectionResetError):
                self.send("POST")
        self.assertEqual(len(self.count), 2)


if __name__ == "__main__":
    unittest.main()
