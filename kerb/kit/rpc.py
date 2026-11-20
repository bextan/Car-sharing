"""Synchronous calls between services: addresses, time limit, kept connections, circuit breaker.

A call ends in one of three ways, and the difference is the basis of every saga:

    an answer     the other service has done it
    Refused       the other service has definitely not done it, and says why
    Unavailable   unknown: it may have happened or not, so the caller repeats it later
"""
import http.client
import itertools
import json
import os
import select
import time

TIMEOUT_S = 2.0
FAILURES_TO_OPEN, OPEN_S = 3, 2.0


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Unavailable(Exception):
    pass


class Breaker:
    """After repeated failures, calls fail at once for a while instead of waiting for the time limit."""

    def __init__(self):
        self.failures, self.open_until = 0, 0.0

    def check(self, service: str) -> None:
        if time.monotonic() < self.open_until:
            raise Unavailable(f"{service} is not answering")

    def success(self) -> None:
        self.failures = 0

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= FAILURES_TO_OPEN:
            self.open_until = time.monotonic() + OPEN_S


_breakers: dict[str, Breaker] = {}
_idle: dict[int, list] = {}
_turn = itertools.count()


def reset() -> None:
    _breakers.clear()
    while _idle:
        for con in _idle.popitem()[1]:
            con.close()


def ports(service: str) -> list[int]:
    """Service discovery by a static table that the launcher provides."""
    return json.loads(os.environ["KERB_PORTS"])[service]


def http_transport(service: str, method: str, path: str, body, headers: dict, timeout: float,
                   repeatable: bool = True) -> tuple[int, dict]:
    """`repeatable` requests may be sent again if a kept connection breaks while in use. Internal calls always
    are. Requests from outside are only if they read: a form sent twice would be two forms."""
    candidates, start = ports(service), next(_turn)
    error: Exception = OSError("no instance")
    for n in range(len(candidates)):
        port = candidates[(start + n) % len(candidates)]
        try:
            return _exchange(port, method, path, body, headers, timeout, repeatable)
        except ConnectionRefusedError as exc:   # nothing was sent, the next instance may be tried
            error = exc
    raise error


def _exchange(port: int, method: str, path: str, body, headers: dict, timeout: float, repeatable: bool) -> tuple[int, dict]:
    idle = _idle.setdefault(port, [])
    data = json.dumps(body) if body is not None else None
    while True:
        try:
            con, reused = idle.pop(), True
        except IndexError:
            con, reused = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout), False
        if reused and select.select([con.sock], [], [], 0)[0]:
            con.close()               # nothing was asked, so this can only be the end of the connection
            continue
        try:
            if con.sock:
                con.sock.settimeout(timeout)
            con.request(method, path, data, {"Content-Type": "application/json", **headers})
            answer = con.getresponse()
            result = answer.status, json.loads(answer.read() or b"{}")
        except (ConnectionError, http.client.HTTPException):
            con.close()
            if reused and repeatable:
                continue
            raise
        except BaseException:
            con.close()
            raise
        if os.environ.get("KERB_KEEP") == "0":
            con.close()
        else:
            idle.append(con)
        return result


transport = http_transport        # tests replace it


def call(caller: str, service: str, method: str, path: str, body=None, timeout: float = TIMEOUT_S) -> dict:
    breaker = _breakers.setdefault(service, Breaker())
    breakers_on = os.environ.get("KERB_BREAKER") != "0"
    if breakers_on:
        breaker.check(service)
    headers = {"X-Key": os.environ["KERB_KEY"], "X-Caller": caller}
    try:
        status, answer = transport(service, method, path, body, headers, timeout)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        breaker.failure()
        raise Unavailable(f"{service}: {type(exc).__name__}") from exc
    if status >= 500:
        breaker.failure()
        raise Unavailable(f"{service}: {answer.get('error')}")
    breaker.success()
    if status >= 400:
        raise Refused(status, answer.get("error", ""))
    return answer
