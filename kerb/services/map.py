"""Map: which cars are free nearby. A read model in memory, built from the events of Fleet.

It has no database. After a start it reads the whole feed and is then up to date. Several
instances do not know each other, which is why more of them simply mean more capacity.
"""
import math
import sys
import time

from ..kit import rpc
from ..kit.web import PUBLIC, Problem, Service

service = Service("map")
MIN_CHARGE, MAX_CARS, RADIUS_DEG = 15, 30, 0.03
GRID = 0.01                                          # cells of about one kilometre


class Model:
    def __init__(self):
        self.position, self.cars, self.cells = 0, {}, {}

    def apply(self, event: dict) -> None:
        self.position = event["seq"]
        if event["type"] != "CarChanged":
            return
        car = event["data"]
        self.remove(car["id"])
        if car["state"] == "AVAILABLE" and car["charge"] >= MIN_CHARGE:
            self.cars[car["id"]] = car
            self.cells.setdefault(self.cell(car["lat"], car["lon"]), {})[car["id"]] = car

    def remove(self, car_id: int) -> None:
        old = self.cars.pop(car_id, None)
        if old:
            self.cells[self.cell(old["lat"], old["lon"])].pop(car_id, None)

    @staticmethod
    def cell(lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat / GRID), math.floor(lon / GRID)

    def near(self, lat: float, lon: float) -> list[dict]:
        row, col = self.cell(lat, lon)
        reach = round(RADIUS_DEG / GRID)
        found = [car for r in range(row - reach, row + reach + 1) for c in range(col - reach, col + reach + 1)
                 for car in list(self.cells.get((r, c), {}).values())]
        return sorted(found, key=lambda car: (car["lat"] - lat) ** 2 + (car["lon"] - lon) ** 2)[:MAX_CARS]


model = Model()


def pull() -> int:
    events = rpc.call("map", "fleet", "GET", f"/internal/events?after={model.position}")["events"]
    for event in events:
        model.apply(event)
    return len(events)


def loop() -> None:
    while True:
        try:
            if pull() >= 500:
                continue
        except rpc.Unavailable:
            pass                                     # the last known map is better than none
        except Exception as exc:
            print("map:", repr(exc), file=sys.stderr, flush=True)
        time.sleep(0.2)


@service.route("GET", "/map", PUBLIC)
def show(req):
    try:
        lat, lon = float(req.query["lat"]), float(req.query["lon"])
    except (KeyError, ValueError):
        raise Problem(400, "lat and lon are required") from None
    return {"cars": model.near(lat, lon)}


if __name__ == "__main__":
    service.main(loop)
