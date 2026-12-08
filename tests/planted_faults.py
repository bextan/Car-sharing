"""Testing the tests: plants faults, one at a time, in a copy of the project.

    python tests/planted_faults.py      about 5 minutes
"""
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S, K = "kerb/services/", "kerb/kit/"
FLEET, TRIPS, PAY, ACC, DAM, MAP, PRICE = (f"{S}{n}.py" for n in ("fleet", "trips", "payments", "accounts", "damage", "map", "pricing"))
FAULTS = [
    # the saga
    ("cancellation forgets the car", TRIPS, """    ask("fleet", "POST", f"/internal/cars/{t['car']}/untake", {"trip": t["id"]})\n""", ""),
    ("cancellation forgets the money", TRIPS, """    ask("payments", "POST", f"/internal/payments/{t['id']}/release", {"customer": t["customer"]})\n""", ""),
    ("state change is unconditional", TRIPS, "WHERE id=? AND state=?\"\n", "WHERE id=? AND ?<>''\"\n"),
    ("unknown outcome undoes nothing but ends", TRIPS, "    except Unavailable:\n        if time.time()", "    except Unavailable:\n        become(t[\"id\"], \"STARTING\", \"CANCELLED\")\n        if time.time()"),
    ("start has no time limit", TRIPS, "if time.time() - t[\"created\"] > START_LIMIT_S:", "if False:"),
    ("recovery ignores starts", TRIPS, "WORKING = (\"STARTING\", ", "WORKING = ("),
    ("recovery ignores cancellations", TRIPS, "\"CANCELLING\", \"LOCKING\", \"BILLING\")\nservice", "\"LOCKING\", \"BILLING\")\nservice"),
    ("recovery ignores bills", TRIPS, "\"LOCKING\", \"BILLING\")\nservice", "\"LOCKING\")\nservice"),
    ("recovery disturbs fresh requests", TRIPS, "(trip, req.customer, car, now, now + GRACE_S))", "(trip, req.customer, car, now, now))"),
    ("permission not checked", TRIPS, """        ask("accounts", "GET", f"/internal/accounts/{t['customer']}/may-drive")\n""", ""),
    ("no hold", TRIPS, """        ask("payments", "POST", f"/internal/payments/{t['id']}/hold", {"customer": t["customer"], "amount": HOLD_CENTS})\n""", ""),
    ("new tariff for running trips", TRIPS, "{\"tariff\": t[\"tariff\"], \"seconds\"", "{\"tariff\": ask(\"pricing\", \"GET\", \"/internal/tariffs/current\")[\"id\"], \"seconds\""),
    ("time runs until the bill", TRIPS, "t[\"ended\"] - t[\"started\"]", "time.time() - t[\"started\"]"),
    ("customer waits for the bill", TRIPS, "advance(t[\"id\"], until=\"BILLING\")", "advance(t[\"id\"])"),
    ("refused end keeps its time", TRIPS, "\"LOCKING\", \"ACTIVE\", ended=None,", "\"LOCKING\", \"ACTIVE\","),
    ("two running trips", TRIPS, "CREATE UNIQUE INDEX IF NOT EXISTS one_trip", "CREATE INDEX IF NOT EXISTS one_trip"),
    ("double tap is an error", TRIPS, "if running and running[\"car\"] == car:", "if False:"),
    ("another car returns the old trip", TRIPS, "if running and running[\"car\"] == car:", "if running:"),
    ("foreign trips visible", TRIPS, "if t is None or t[\"customer\"] != req.customer:", "if t is None:"),
    ("waiting times do not grow", TRIPS, "0.25 * 2 ** t[\"tries\"]", "0.25"),
    ("waiting times have no limit", TRIPS, "min(MAX_BACKOFF_S, 0.25 * 2 ** t[\"tries\"])", "0.25 * 2 ** t[\"tries\"]"),
    ("refused compensation is lost", TRIPS, "        except (Unavailable, Refused) as exc:", "        except Unavailable as exc:"),
    ("declined charge counts as paid", TRIPS, "become(t[\"id\"], \"BILLING\", \"UNPAID\", \"TripUnpaid\", reason=str(exc), **quote)", "become(t[\"id\"], \"BILLING\", \"COMPLETED\", \"TripPaid\", **quote)"),
    ("no event for the start", TRIPS, "\"STARTING\", \"ACTIVE\", \"TripStarted\",", "\"STARTING\", \"ACTIVE\", None,"),
    # Fleet
    ("car can be reserved twice", FLEET, "WHERE id=? AND state='AVAILABLE' AND blocks=0 \"", "WHERE id=? AND blocks=0 \""),
    ("several reservations per person", FLEET, "CREATE UNIQUE INDEX IF NOT EXISTS one_reservation", "CREATE INDEX IF NOT EXISTS one_reservation"),
    ("empty battery can be reserved", FLEET, "\"AND charge>=?\"", "\"AND charge>=?-100\""),
    ("foreign reservation can be released", FLEET, "state='RESERVED' AND customer=?\",\n", "state='RESERVED' AND ?<>''\",\n"),
    ("reservations never end", FLEET, "            expire(con, now)\n", ""),
    ("ended reservation starts a trip", FLEET, "\"AND until>=?\"", "\"AND until>=?-1e9\""),
    ("car of somebody else can be taken", FLEET, "WHERE id=? AND state='RESERVED' AND customer=? \"\n                                    \"AND until", "WHERE id=? AND state='RESERVED' AND ?<>'' \"\n                                    \"AND until"),
    ("take is not repeatable", FLEET, "        if not use:\n            if con", "        if True:\n            if con"),
    ("no mark when untaking", FLEET, "        con.execute(\"INSERT INTO use VALUES(?,?,'CANCELLED') ON CONFLICT(trip) DO UPDATE SET state='CANCELLED'\", (trip, car))\n", "        con.execute(\"DELETE FROM use WHERE trip=?\", (trip,))\n"),
    ("late take accepted", FLEET, "        if use and use[\"state\"] != \"TAKEN\":", "        if False:"),
    ("no area", FLEET, "if not (ZONE[0] <= lat <= ZONE[1] and ZONE[2] <= lon <= ZONE[3]):", "if False:"),
    ("area without east border", FLEET, " and ZONE[2] <= lon <= ZONE[3])", " and ZONE[2] <= lon)"),
    ("offline car opens", FLEET, "if con.execute(\"SELECT offline FROM car WHERE id=?\", (car,)).fetchone()[\"offline\"]:", "if False:"),
    ("damaged car is free after the trip", FLEET, "state=CASE WHEN blocks>0 THEN 'BLOCKED' ELSE 'AVAILABLE' END", "state='AVAILABLE'"),
    ("damage ends a running trip", FLEET, "state IN ('AVAILABLE','RESERVED')\",", "state IN ('AVAILABLE','RESERVED','IN_USE')\","),
    ("damage spares reserved cars", FLEET, "state IN ('AVAILABLE','RESERVED')\",", "state IN ('AVAILABLE')\","),
    ("first closed report frees the car", FLEET, "state='BLOCKED' AND blocks=0\"", "state='BLOCKED'\""),
    ("end position not stored", FLEET, "            con.execute(\"UPDATE car SET lat=?, lon=? WHERE id=? AND trip=?\", (lat, lon, car, trip))\n", ""),
    # Payments
    ("charge with a new key each time", PAY, "bank.carry_out(f\"{trip}:charge\"", "bank.carry_out(f\"{trip}:charge{__import__('os').urandom(4)}\""),
    ("no mark when releasing", PAY, "VALUES(?,?,'RELEASED',0)\",\n                    (trip, req.text(\"customer\", 40)))", "SELECT ?,?,'RELEASED',0 WHERE 0\",\n                    (trip, req.text(\"customer\", 40)))\n        if con.execute(\"SELECT 1 FROM payment WHERE trip=?\", (trip,)).fetchone() is None:\n            return {}"),
    ("late hold keeps the money", PAY, "        bank.carry_out(f\"{trip}:void\", trip, \"void\", \"\", 0)\n        raise Problem(409, \"this trip has already been cancelled\")", "        raise Problem(409, \"this trip has already been cancelled\")"),
    ("release only in own records", PAY, "    bank.carry_out(f\"{trip}:void\", trip, \"void\", \"\", 0)\n    return", "    return"),
    ("declined charge keeps the hold", PAY, "        bank.carry_out(f\"{trip}:void\", trip, \"void\", \"\", 0)      #", "        #"),
    ("repetition publishes again", PAY, "    with db.transaction() as con:\n        if con.execute(\"UPDATE payment SET state=?, amount=? WHERE trip=? AND state=?\", (new, amount, trip, old)).rowcount:", "    with db.transaction() as con:\n        con.execute(\"UPDATE payment SET state=?, amount=? WHERE trip=? AND state=?\", (new, amount, trip, old))\n        events.publish(con, event, trip=trip, customer=customer, amount=amount)\n        if True:"),
    ("foreign debts can be paid", PAY, " or row[\"customer\"] != req.customer", ""),
    ("another card is refused", PAY, ":debt:{card}", ":debt"),
    # the others
    ("unverified customers drive", ACC, "if row is None or not row[\"verified\"]:", "if row is None:"),
    ("debtors drive", ACC, "    if row[\"debts\"]:", "    if False:"),
    ("debts never end", ACC, "\"DebtPaid\": add_debt(-1)", "\"DebtPaid\": add_debt(0)"),
    ("password in clear", ACC, "(account, email, salt, digest(password, salt), name", "(account, email, salt, password, name"),
    ("same salt for everybody", ACC, "secrets.token_hex(8), secrets.token_hex(8)", "secrets.token_hex(8), 'salt'"),
    ("cap ignored", PRICE, "min(rest * tariff[\"per_minute\"], tariff[\"day_cap\"])", "rest * tariff[\"per_minute\"]"),
    ("full minutes instead of started ones", PRICE, "math.ceil(seconds / 60)", "int(seconds / 60)"),
    ("tariff valid too early", PRICE, "WHERE valid_from<=? ORDER", "WHERE valid_from<=?+1e9 ORDER"),
    ("minor damage blocks", DAM, "        if severity == \"serious\":\n", "        if True:\n"),
    ("first driver instead of last", DAM, "ORDER BY rowid DESC", "ORDER BY rowid"),
    ("report closed twice", DAM, "WHERE id=? AND state='OPEN'\"", "WHERE id=?\""),
    ("map keeps old places", MAP, "        self.remove(car[\"id\"])\n", ""),
    ("map only own cell", MAP, "reach = round(RADIUS_DEG / GRID)", "reach = 0"),
    ("map cells mirrored at zero", MAP, "math.floor(lat / GRID), math.floor(lon / GRID)", "int(lat / GRID) * 7, math.floor(lon / GRID)"),
    ("map shows taken cars", MAP, "car[\"state\"] == \"AVAILABLE\" and ", ""),
    # kit and gateway
    ("effect without position", K + "events.py", "if event[\"seq\"] > done and event[\"type\"]", "if event[\"type\"]"),
    ("feed skips the rest", K + "events.py", "WHERE seq>? ORDER BY seq LIMIT ?", "WHERE seq>? ORDER BY seq DESC LIMIT ?"),
    ("no rollback", K + "db.py", "con.execute(\"ROLLBACK\")", "con.execute(\"COMMIT\")"),
    ("unknown outcome counts as refusal", K + "rpc.py", "    if status >= 500:\n        breaker.failure()\n        raise Unavailable(", "    if status >= 500:\n        breaker.failure()\n        raise Refused(500, "),
    ("breaker never opens", K + "rpc.py", "if self.failures >= FAILURES_TO_OPEN:", "if False:"),
    ("breaker counts refusals", K + "rpc.py", "    breaker.success()\n    if status >= 400:\n", "    if status < 400:\n        breaker.success()\n    else:\n        breaker.failure()\n"),
    ("writes are repeated", K + "rpc.py", "if reused and repeatable:", "if reused:"),
    ("dead connections are used", K + "rpc.py", "if reused and select.select([con.sock], [], [], 0)[0]:", "if False:"),
    ("key not checked", K + "web.py", "if not hmac.compare_digest(self.headers.get(\"X-Key\") or \"\", os.environ[\"KERB_KEY\"]):", "if False:"),
    ("internal without caller", K + "web.py", "if who == INTERNAL and not caller:", "if False:"),
    ("staff role not checked", K + "web.py", "if who == STAFF and self.headers.get(\"X-Role\") != STAFF:", "if False:"),
    ("half cents", K + "web.py", "isinstance(value, int if whole else (int, float))", "isinstance(value, (int, float))"),
    ("expired tokens accepted", K + "token.py", "time.time()", "0"),
    ("gateway accepts forged identity", "kerb/gateway.py", "    if claims is None:\n        return {}\n", "    if claims is None:\n        claims = {\"sub\": \"x\", \"role\": \"staff\"}\n"),
    ("gateway offers internal addresses", "kerb/gateway.py", "ROUTES = {\"accounts\"", "ROUTES = {\"internal\": \"fleet\", \"accounts\""),
    ("gateway repeats everything", "kerb/gateway.py", "self.command == \"GET\")\n", "True)\n"),
    ("no rate limit", "kerb/gateway.py", "return tokens >= 1", "return True"),
    ("limit also for customers", "kerb/gateway.py", "if limit and not who and", "if limit and"),
    # structure
    ("service imports a service", FLEET, "from ..kit import events\n", "from ..kit import events\nfrom . import pricing\n"),
    ("service reads a foreign table", DAM, "def remember(con, event) -> None:\n", "def remember(con, event) -> None:\n    con.execute(\"SELECT 1 FROM account\")\n"),
    ("a chain of waiting calls", PRICE, "def current() -> dict:\n", "def ask(*_):\n    pass\n\n\ndef current() -> dict:\n    ask(\"trips\", \"GET\", \"/x\")\n"),
    ("card token in another service", TRIPS, "    trip = uuid.uuid4().hex\n", "    trip, card = uuid.uuid4().hex, \"tok_ok\"\n"),
    ("call without time limit", K + "rpc.py", "http.client.HTTPConnection(\"127.0.0.1\", port, timeout=timeout)", "http.client.HTTPConnection(\"127.0.0.1\", port)"),
    ("business word in the kit", K + "events.py", "BATCH = 500", "BATCH = 500   # enough for one trip"),
    # documents
    ("requirement without test", "docs/SRS.md", "| **FR-37** | *(planned)* ", "| **FR-37** | "),
    ("reference to a missing requirement", "docs/ADR.md", "QR-03: the failure", "QR-99: the failure"),
    ("first person in a document", "docs/ADR.md", "Three rules apply", "We apply three rules, they apply"),
    ("decision without rationale", "docs/ADR.md", "**Rationale.**", "Rationale."),
]


def detected(fault) -> bool:
    name, rel, old, new = fault
    work = Path(tempfile.mkdtemp(prefix="fault-")) / "m"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("__pycache__", "*.pdf", "img"))
    file = work / rel
    source = file.read_text("utf-8")
    assert old in source, f"cannot plant: {name}"
    file.write_text(source.replace(old, new, 1), "utf-8", newline="\n")
    run = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-f"], cwd=work,
                         capture_output=True, text=True, timeout=300)
    first = next((l for l in run.stderr.splitlines() if l.startswith(("FAIL:", "ERROR:"))), "")
    shutil.rmtree(work.parent, ignore_errors=True)
    print("detected" if run.returncode else "MISSED  ", name, "|", first.split("(")[0], flush=True)
    return run.returncode != 0


if __name__ == "__main__":
    for title, rel, old, _ in FAULTS:
        assert old in (ROOT / rel).read_text("utf-8"), f"cannot plant: {title}"
    chosen = [f for f in FAULTS if not sys.argv[1:] or f[0] in sys.argv[1:]]
    with ThreadPoolExecutor(3) as pool:
        found = sum(pool.map(detected, chosen))
    print(f"{found} of {len(chosen)} planted faults detected")
    sys.exit(found != len(chosen))
