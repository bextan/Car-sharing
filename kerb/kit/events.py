"""Asynchronous communication: every service publishes a feed, interested services pull from it.

Publishing: an event is written in the same transaction as the change it reports (outbox).
Consuming:  the effect and the position reached are written in one transaction, so every
            event takes effect exactly once, although it may be fetched several times.
"""
import json
import sys
import time

from . import rpc
from .db import Database
from .web import INTERNAL, Service

OUTBOX = """
CREATE TABLE IF NOT EXISTS event(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, data TEXT NOT NULL, at REAL NOT NULL);
"""
INBOX = "CREATE TABLE IF NOT EXISTS position(source TEXT PRIMARY KEY, seq INTEGER NOT NULL);"
BATCH = 500


def publish(con, kind: str, **data) -> None:
    con.execute("INSERT INTO event(type, data, at) VALUES(?,?,?)", (kind, json.dumps(data), time.time()))


def offer_feed(service: Service, db: Database) -> None:
    @service.route("GET", "/internal/events", INTERNAL)
    def feed(req):
        rows = db.query("SELECT seq, type, data, at FROM event WHERE seq>? ORDER BY seq LIMIT ?",
                        (int(req.query.get("after", 0)), BATCH))
        return {"events": [{**r, "data": json.loads(r["data"])} for r in rows]}


class Consumer:
    """Reads the feed of `source` and calls handlers[type](con, data) for the types it knows."""

    def __init__(self, name: str, db: Database, source: str, handlers: dict):
        self.name, self.db, self.source, self.handlers = name, db, source, handlers

    def pull(self) -> int:
        row = self.db.one("SELECT seq FROM position WHERE source=?", (self.source,))
        after = row["seq"] if row else 0
        events = rpc.call(self.name, self.source, "GET", f"/internal/events?after={after}")["events"]
        if events:
            with self.db.transaction() as con:
                row = con.execute("SELECT seq FROM position WHERE source=?", (self.source,)).fetchone()
                done = row["seq"] if row else 0
                for event in events:
                    if event["seq"] > done and event["type"] in self.handlers:
                        self.handlers[event["type"]](con, event["data"])
                con.execute("INSERT INTO position VALUES(?,?) ON CONFLICT(source) DO UPDATE SET seq=max(seq, excluded.seq)",
                            (self.source, events[-1]["seq"]))
        return len(events)

    def loop(self, pause: float = 0.2) -> None:
        while True:
            try:
                if self.pull() == BATCH:
                    continue
            except rpc.Unavailable:
                pass                       # the source is down; its events are not lost, they wait there
            except Exception as exc:
                print(f"{self.name} <- {self.source}: {exc!r}", file=sys.stderr, flush=True)
            time.sleep(pause)
