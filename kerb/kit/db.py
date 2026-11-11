"""One private database per service, with pooled connections."""
import os
import sqlite3
import threading
from contextlib import contextmanager, nullcontext

MAX_IDLE = 16
_writing: dict[str, threading.Lock] = {}          # SQLite lets waiting writers sleep and starve, a lock lets them queue
_opening = threading.Lock()                       # switching a new file to WAL does not wait for others, so one at a time
_pool: dict[str, list[sqlite3.Connection]] = {}   # list.append and list.pop are atomic


class Database:
    def __init__(self, name: str, *schemas: str):
        self.name, self.schemas = name, schemas

    @property
    def path(self) -> str:
        return os.path.join(os.environ["KERB_DATA"], f"{self.name}.db")

    def _open(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=" + os.environ.get("KERB_SYNC", "FULL"))
        for schema in self.schemas:
            con.executescript(schema)
        return con

    @contextmanager
    def connection(self):
        idle = _pool.setdefault(self.path, [])
        try:
            con = idle.pop()
        except IndexError:
            with _opening:
                con = self._open()
        try:
            yield con
        finally:
            if con.in_transaction or len(idle) >= MAX_IDLE:
                con.close()
            else:
                idle.append(con)

    @contextmanager
    def transaction(self):
        """All or nothing. IMMEDIATE takes the write lock first, so reads inside stay true."""
        queue = nullcontext() if os.environ.get("KERB_QUEUE") == "0" else _writing.setdefault(self.path, threading.Lock())
        with self.connection() as con, queue:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    def query(self, sql: str, args=()) -> list[dict]:
        with self.connection() as con:
            return [dict(row) for row in con.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.query(sql, args)
        return rows[0] if rows else None


def close_pools() -> None:
    while _pool:
        for con in _pool.popitem()[1]:
            con.close()
