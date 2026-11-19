"""Starts the whole system and plays one story.

    python demo.py            play the story, then keep running (app and operations page on port 8080)
    python demo.py --once     play the story and stop
"""
import random
import sys
import tempfile
import threading
from pathlib import Path

from kerb import bank
from kerb.client import customer, staff, wait_for
from kerb.launcher import GATEWAY, System
from kerb.services import trips

CITY = {"lat": 51.34, "lon": 12.375}


def fill(boss, cars: int = 24) -> None:
    random.seed(4)
    boss.ok("POST", "/tariffs", {"unlock": 100, "per_minute": 29, "day_cap": 5900})
    for n in range(cars):
        boss.ok("POST", "/cars", {"plate": f"L-KB {100 + n}", "model": random.choice(["Mini", "Zoe", "ID.3"]),
                                  "lat": CITY["lat"] + random.uniform(-.02, .02), "lon": CITY["lon"] + random.uniform(-.028, .028),
                                  "charge": random.randrange(20, 100)})


def show(t: dict) -> str:
    price = "" if t["price"] is None else f", {t['price'] / 100:.2f} EUR for {t['minutes']} min"
    return f"{t['state']}{price}" + (f" ({t['reason']})" if t["reason"] else "")


def story(system: System) -> None:
    boss = staff(GATEWAY)
    fill(boss)
    ana = customer(GATEWAY, "Ana")

    print("\n1. A normal trip: reserve, start, end.")
    wait_for(lambda: len(ana.ok("GET", "/map?lat=51.34&lon=12.375")["cars"]) == 24)
    ana.ok("POST", "/cars/1/reserve", {})
    trip = ana.ok("POST", "/trips", {"car": 1})
    print("   start:", show(trip))
    print("   end outside the area:", ana.call("POST", f"/trips/{trip['id']}/end", {"lat": 52.5, "lon": 13.4})[1]["error"])
    ana.ok("POST", f"/trips/{trip['id']}/end", CITY)
    print("   end:  ", show(wait_for(lambda: (t := ana.ok("GET", f"/trips/{trip['id']}"))["price"] and t)))

    print("2. The car does not answer after the money was already blocked. The saga undoes it.")
    boss.ok("POST", "/cars/2/offline", {"offline": 1})
    ana.ok("POST", "/cars/2/reserve", {})
    print("   start:", show(ana.ok("POST", "/trips", {"car": 2})), "| money still blocked:", len(bank.open_holds()))
    ana.ok("POST", "/cars/2/release", {})

    print("3. Payments fails during a trip. Ending it works anyway, the bill follows.")
    ana.ok("POST", "/cars/3/reserve", {})
    trip = ana.ok("POST", "/trips", {"car": 3})
    system.kill_service("payments")
    print("   end:  ", show(ana.ok("POST", f"/trips/{trip['id']}/end", CITY)))
    system.start("payments")
    done = wait_for(lambda: (t := ana.ok("GET", f"/trips/{trip['id']}"))["state"] == "COMPLETED" and t)
    print("   later:", show(done), "| charged", len(bank.charges(trip["id"])), "time")

    print("4. The service that conducts the trips is killed in the middle of a start.")
    ana.ok("POST", "/cars/4/reserve", {})
    system.kill_service("fleet")                       # the last step cannot be reached, so the start hangs half-way
    threading.Thread(target=lambda: ana.call("POST", "/trips", {"car": 4}), daemon=True).start()
    wait_for(lambda: trips.db.one("SELECT 1 FROM trip WHERE car=4"))
    wait_for(lambda: bank.open_holds())                # the money is blocked, the car is not yet unlocked
    system.kill_service("trips")
    system.start("fleet")
    print("   killed in state", trips.db.one("SELECT state FROM trip WHERE car=4")["state"])
    system.start("trips")
    t = wait_for(lambda: (t := ana.ok("GET", "/trips")["trips"][0])["state"] in ("ACTIVE", "CANCELLED") and t)
    print("   after the restart:", show(t))
    if t["state"] == "ACTIVE":
        ana.ok("POST", f"/trips/{t['id']}/end", CITY)

    print("5. Somebody whose card is empty drives. The ride cannot be undone, so the account is blocked.")
    bo = customer(GATEWAY, "Bo", card="tok_broke")
    bo.ok("POST", "/cars/5/reserve", {})
    trip = bo.ok("POST", "/trips", {"car": 5})
    bo.ok("POST", f"/trips/{trip['id']}/end", CITY)
    print("   end:  ", show(wait_for(lambda: (t := bo.ok("GET", f"/trips/{trip['id']}"))["price"] and t)))
    wait_for(lambda: bo.ok("GET", "/accounts/me")["debts"] == 1)
    bo.ok("POST", "/cars/5/reserve", {})
    print("   next: ", show(bo.ok("POST", "/trips", {"car": 5})))
    bo.ok("POST", "/cards", {"token": "tok_ok"})
    bo.ok("POST", f"/debts/{trip['id']}/pay", {})
    wait_for(lambda: bo.ok("GET", "/accounts/me")["debts"] == 0)
    print("   debt paid, the account is open again")

    print("6. Serious damage is reported. Fleet and Map react without being called.")
    ana.ok("POST", "/damage-reports", {"car": 6, "severity": "serious", "text": "the window is broken"})
    wait_for(lambda: 6 not in [c["id"] for c in ana.ok("GET", "/map?lat=51.34&lon=12.375")["cars"]])
    print("   car 6 has disappeared from the map")
    wait_for(lambda: not boss.ok("GET", "/unfinished-trips")["trips"])
    print("   open sagas:", 0, "| money still blocked:", len(bank.open_holds()))


def main() -> None:
    print("starting 7 services (Map twice) and the gateway ...")
    system = System(Path(tempfile.mkdtemp(prefix="kerb-"))).start_all()
    try:
        story(system)
        if "--once" not in sys.argv:
            demo = customer(GATEWAY, "Demo")
            print(f"\nApp: http://127.0.0.1:{GATEWAY}/   sign in with {demo.ok('GET', '/accounts/me')['email']} / long enough")
            input(f"Operations: http://127.0.0.1:{GATEWAY}/staff#t={staff(GATEWAY).bearer}\nEnter stops.")
    finally:
        system.stop()


if __name__ == "__main__":
    main()
