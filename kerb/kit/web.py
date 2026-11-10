"""HTTP service template. Every microservice is built on it; it contains no business logic."""
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PUBLIC, CUSTOMER, STAFF, INTERNAL = "public", "customer", "staff", "internal"


class Problem(Exception):
    """A definite refusal that the caller should see, with its HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Service:
    def __init__(self, name: str):
        self.name = name
        self._routes = []
        self.route("GET", "/health", PUBLIC)(lambda req: {"service": name, "status": "up"})

    def route(self, method: str, pattern: str, who: str):
        """`who` may call it. Internal routes start with /internal and are unknown to the gateway."""
        assert (who == INTERNAL) == pattern.startswith("/internal"), pattern
        regex = re.compile("^" + re.sub(r"<(\w+)>", r"(?P<\1>[\\w-]+)", pattern) + "$")

        def register(fn):
            self._routes.append((method, regex, who, fn))
            return fn
        return register

    def handle(self, method: str, address: str, body: dict, headers) -> dict:
        url = urlsplit(address)
        for wanted, regex, who, fn in self._routes:
            match = regex.match(url.path)
            if match and wanted == method:
                request = Request(match.groupdict(), {k: v[0] for k, v in parse_qs(url.query).items()}, body, headers)
                request.authorise(who)
                return fn(request)
        raise Problem(404, "no such address")

    def answer(self, method: str, address: str, body: dict, headers) -> tuple[int, dict]:
        try:
            return 200, self.handle(method, address, body, headers)
        except Problem as exc:
            return exc.status, {"error": str(exc)}
        except sqlite3.OperationalError as exc:              # locked or unreachable database: try again later
            return 503, {"error": str(exc)}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return 400, {"error": f"invalid request: {exc}"}
        except Exception as exc:
            return 500, {"error": type(exc).__name__}

    def serve(self, port: int) -> ThreadingHTTPServer:
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def _run(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(size) or b"{}")
                    status, answer = service.answer(self.command, self.path, body, self.headers)
                except ValueError:
                    status, answer = 400, {"error": "the body is not JSON"}
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _run

            def log_message(self, *_):
                """Personal data does not belong in an access log."""

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        server.daemon_threads = True
        server.handle_error = lambda *_: None      # a caller that disappears is no incident
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def main(self, *loops) -> None:
        """Entry point of a service process: serve, run the background loops, end with the parent."""
        self.serve(int(sys.argv[1]))
        for loop in loops:
            threading.Thread(target=loop, daemon=True).start()
        print(f"{self.name} up", flush=True)
        sys.stdin.read()


class Request:
    def __init__(self, params: dict, query: dict, body: dict, headers):
        self.params, self.query, self.body, self.headers = params, query, body, headers

    def authorise(self, who: str) -> None:
        """Identity headers count only together with the key that the gateway and the services share."""
        if who == PUBLIC:
            return
        if not hmac.compare_digest(self.headers.get("X-Key") or "", os.environ["KERB_KEY"]):
            raise Problem(403, "requests come through the gateway")
        caller = self.headers.get("X-Caller")
        if who == INTERNAL and not caller:
            raise Problem(403, "for services only")
        if who == STAFF and self.headers.get("X-Role") != STAFF:
            raise Problem(403, "for staff only")
        if who == CUSTOMER and not self.headers.get("X-Customer"):
            raise Problem(401, "please sign in")

    @property
    def customer(self) -> str:
        return self.headers["X-Customer"]

    def text(self, field: str, limit: int = 300) -> str:
        value = self.body.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise Problem(400, f"{field} must be a text of 1 to {limit} characters")
        return value.strip()

    def number(self, field: str, low: float, high: float, whole: bool = False):
        value = self.body.get(field)
        if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not low <= value <= high:
            raise Problem(400, f"{field} must be a number from {low} to {high}")
        return value

    def choice(self, field: str, options) -> str:
        value = self.text(field, 60)
        if value not in options:
            raise Problem(400, f"{field} must be one of {', '.join(options)}")
        return value
