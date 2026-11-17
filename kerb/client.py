"""A customer or a member of staff, seen from outside. For the demo, the tests and the measurements."""
import http.client
import json
import time

from .kit import token


class Client:
    def __init__(self, port: int, bearer: str = ""):
        self.port, self.bearer = port, bearer

    def call(self, method: str, path: str, body=None) -> tuple[int, dict]:
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            headers = {"Content-Type": "application/json"}
            if self.bearer:
                headers["Authorization"] = f"Bearer {self.bearer}"
            con.request(method, path, json.dumps(body) if body is not None else None, headers)
            answer = con.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            con.close()

    def ok(self, method: str, path: str, body=None) -> dict:
        status, answer = self.call(method, path, body)
        if status != 200:
            raise RuntimeError(f"{status} {answer.get('error')}")
        return answer


def staff(port: int) -> Client:
    return Client(port, token.sign("staff-1", "staff"))


def customer(port: int, name: str, card: str = "tok_ok", verified: bool = True) -> Client:
    """Register, sign in, verify the licence and store a card."""
    c, email = Client(port), f"{name}-{time.time_ns()}@example.org"
    account = c.ok("POST", "/accounts", {"email": email, "password": "long enough", "name": name, "licence": "L-1"})["account"]
    c.bearer = c.ok("POST", "/accounts/login", {"email": email, "password": "long enough"})["token"]
    c.account = account
    if verified:
        staff(port).ok("POST", f"/accounts/{account}/verify", {})
    c.ok("POST", "/cards", {"token": card})
    return c


def wait_for(check, seconds: float = 10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.005)
    raise TimeoutError("this did not happen in time")
