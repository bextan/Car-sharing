"""API gateway: the only door from outside.

It verifies the identity token itself, without asking Accounts, and passes the identity on in
headers. Internal routes are not in its table and therefore do not exist from outside.

    python -m kerb.gateway 8080
"""
import hmac
import http.client
import itertools
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .kit import rpc, token

PAGES = Path(__file__).parent / "pages"
ROUTES = {"accounts": "accounts", "cars": "fleet", "trips": "trips", "unfinished-trips": "trips", "tariffs": "pricing",
          "cards": "payments", "debts": "payments", "damage-reports": "damage", "map": "map"}
SLOW_ROUTES = {"trips": 12.0}


class RateLimit:
    """Token bucket per address, for requests without a valid identity."""

    def __init__(self, per_minute: int = 120):
        self.capacity, self.rate = per_minute, per_minute / 60
        self.state: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, who: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self.lock:
            tokens, last = self.state.get(who, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            self.state[who] = (tokens - 1 if tokens >= 1 else tokens, now)
            return tokens >= 1


def identity(authorization: str | None) -> dict:
    claims = token.verify((authorization or "").removeprefix("Bearer "))
    if claims is None:
        return {}
    return {"X-Customer": claims["sub"], "X-Role": claims["role"]}


def make_server(port: int, limit: RateLimit | None) -> ThreadingHTTPServer:
    pages = {f"/{n}": (PAGES / f"{n or 'app'}.html").read_bytes() for n in ("", "staff")}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def _answer(self, status: int, data: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _error(self, status: int, message: str) -> None:
            self._answer(status, json.dumps({"error": message}).encode())

        def _run(self) -> None:
            raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20_000))
            if self.command == "GET" and self.path in pages:
                return self._answer(200, pages[self.path], "text/html; charset=utf-8")
            name = self.path.split("?")[0].strip("/").split("/")[0]
            if name not in ROUTES:
                return self._error(404, "no such address")
            # Only JSON: a foreign web page cannot send this type without being asked.
            if self.command == "POST" and self.headers.get("Content-Type") != "application/json":
                return self._error(415, "JSON expected")
            who = identity(self.headers.get("Authorization"))
            if limit and not who and not limit.allow(self.client_address[0]):
                return self._error(429, "too many requests, please wait a moment")
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                return self._error(400, "the body is not JSON")
            headers = {"X-Key": os.environ["KERB_KEY"], **who}
            try:
                status, answer = rpc.http_transport(ROUTES[name], self.command, self.path, body, headers,
                                                    SLOW_ROUTES.get(name, 3.0), self.command == "GET")
            except (OSError, http.client.HTTPException, ValueError):
                return self._error(503, "this part of the service is not available, please try again later")
            self._answer(status, json.dumps(answer).encode())

        do_GET = do_POST = _run

        def log_message(self, *_):
            """Personal data does not belong in an access log."""

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.handle_error = lambda *_: None          # a caller that disappears is no incident
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    make_server(int(sys.argv[1]), RateLimit())
    print("gateway up", flush=True)
    sys.stdin.read()
