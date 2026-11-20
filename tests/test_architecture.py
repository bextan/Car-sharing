"""Fitness functions: the decisions in ADR.md and the form of the documents, checked automatically."""
import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "kerb"
SERVICES = {p.stem: p for p in (CODE / "services").glob("*.py") if p.stem != "__init__"}
PYTHON = [*CODE.rglob("*.py")]
# who may ask whom for an answer, and who may read whose events
CALLS = {"trips": {"accounts", "pricing", "payments", "fleet"}}
READS = {"accounts": {"payments"}, "fleet": {"damage"}, "damage": {"trips"}, "map": {"fleet"}}
def prose(document: str):
    """Numbered lines without code, because addresses such as /accounts/me are not sentences."""
    source = re.sub(r"<(code|pre|style|script)\b.*?</\1>|```.*?```|`[^`\n]*`",
                    lambda m: "\n" * m.group().count("\n"), text(ROOT / document), flags=re.S)
    return enumerate(source.splitlines(), 1)


DOCUMENTS = ["SRS.md", "ADR.md", "README.md", "docs/report.html", "docs/slides.html"]


def text(path: Path) -> str:
    return path.read_text("utf-8")


def imports(path: Path) -> set[str]:
    package = path.relative_to(ROOT).with_suffix("").parts[:-1]
    found = set()
    for node in ast.walk(ast.parse(text(path))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(package[:len(package) - node.level + 1]) if node.level else ""
            module = ".".join(x for x in (base, node.module) if x)
            found |= {module} if not node.level else {f"{module}.{a.name}" for a in node.names}
    return found


class Structure(unittest.TestCase):
    def test_f01_services_share_the_kit_and_nothing_else(self):            # ADR-01, ADR-02
        for name, path in SERVICES.items():
            own = {i for i in imports(path) if i.startswith("kerb")}
            allowed = {i for i in own if i.startswith("kerb.kit.")} | ({"kerb.bank"} if name == "payments" else set())
            self.assertEqual(own, allowed, name)

    def test_f02_number_and_size_of_services(self):                        # ADR-01, ADR-02
        self.assertEqual(set(SERVICES), {"accounts", "fleet", "pricing", "payments", "trips", "damage", "map"})
        for name, path in SERVICES.items():
            self.assertLess(len(text(path).splitlines()), 250, name)

    def test_f03_every_service_uses_only_its_own_tables(self):             # ADR-03
        statement = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN) ([a-z_]+)\b")
        for name, path in SERVICES.items():
            source = text(path)
            own = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", source)) | {"event", "position"}
            self.assertLessEqual(set(statement.findall(source)), own, name)
            self.assertIn(re.findall(r"Database\(\"(\w+)\"", source), ([name], [] if name == "map" else [name]))
            self.assertNotIn("ATTACH", source)

    def test_f04_calls_and_events_follow_the_plan(self):                   # ADR-04, ADR-07
        for name, path in SERVICES.items():
            source = text(path)
            asks = set(re.findall(r"(?<!def )\bask\(\"(\w+)\"", source))
            reads = set(re.findall(r"Consumer\(\"\w+\", db, \"(\w+)\"", source))
            reads |= set(re.findall(r"rpc\.call\(\"\w+\", \"(\w+)\", \"GET\", f?\"/internal/events", source))
            self.assertEqual(asks, CALLS.get(name, set()), name)
            self.assertEqual(reads, READS.get(name, set()), name)
            self.assertNotRegex(source, r"http\.client|urllib|socket", name)

    def test_f05_no_service_waits_for_one_that_waits_for_it(self):         # ADR-04
        for name, targets in CALLS.items():
            for target in targets:
                self.assertFalse(CALLS.get(target), f"{name} -> {target} -> ...")

    def test_f06_trip_state_changes_in_one_place(self):                    # ADR-05
        self.assertEqual(text(SERVICES["trips"]).count("UPDATE trip SET {"), 1)
        self.assertNotRegex(text(SERVICES["trips"]), r"UPDATE trip SET state")

    def test_f07_only_the_end_of_a_trip_waits_and_only_for_fleet(self):    # ADR-06
        tree = {f.name: ast.unparse(f) for f in ast.parse(text(SERVICES["trips"])).body if isinstance(f, ast.FunctionDef)}
        self.assertEqual(re.findall(r"ask\('(\w+)'", tree["lock"]), ["fleet"])
        self.assertIn("until='BILLING'", tree["end"])

    def test_f08_map_has_no_database(self):                                # ADR-08
        self.assertNotRegex(text(SERVICES["map"]), r"kit\.db|sqlite|open\(")

    def test_f09_internal_addresses_cannot_be_reached_from_outside(self):  # ADR-09
        from kerb import gateway
        self.assertNotIn("internal", gateway.ROUTES)
        self.assertEqual(set(gateway.ROUTES.values()), set(SERVICES))
        self.assertNotIn("X-Caller", text(CODE / "gateway.py"))

    def test_f10_gateway_contains_no_business_rule(self):                  # ADR-09
        self.assertEqual({i for i in imports(CODE / "gateway.py") if i.startswith("kerb")}, {"kerb.kit.rpc", "kerb.kit.token"})

    def test_f11_every_call_has_a_time_limit(self):                        # ADR-10
        for path in PYTHON:
            for call in re.findall(r"HTTPConnection\(([^\n]*)\)", text(path)):
                self.assertIn("timeout=", call, path.name)

    def test_f12_cards_exist_only_in_payments(self):                       # ADR-11
        for name, path in SERVICES.items():
            if name != "payments":
                self.assertNotRegex(text(path), r"tok_|card_of|\bbank\b", name)
        columns = re.search(r"card\((.*?)\);", text(SERVICES["payments"])).group(1)
        self.assertEqual(re.findall(r"(\w+) TEXT", columns), ["customer", "token"])

    def test_f13_kit_contains_no_business_words(self):                     # ADR-12
        for path in (CODE / "kit").glob("*.py"):
            self.assertNotRegex(text(path).lower(), r"\b(car|trip|tariff|price|payment|fleet|damage)s?\b", path.name)

    def test_f14_standard_library_only(self):                              # ADR-12
        for path in PYTHON:
            names = {i.split(".")[0] for i in imports(path)} - {"kerb"}
            self.assertLessEqual(names, set(sys.stdlib_module_names), path.name)


class Documents(unittest.TestCase):
    def test_f15_every_adr_is_complete(self):
        parts = ("Status", "Date", "Decision drivers", "Context", "Options considered", "Decision", "Rationale",
                 "Consequences", "Verification", "Related")
        records = re.split(r"^## ADR-", text(ROOT / "ADR.md"), flags=re.M)[1:]
        self.assertEqual([r[:2] for r in records], [f"{n:02}" for n in range(1, len(records) + 1)])
        for record in records:
            for part in parts:
                self.assertIn(f"**{part}", record, record[:40])
            self.assertGreaterEqual(len(re.findall(r"^\| [A-D]\b", record, re.M)), 2, record[:40])

    def test_f16_verification_names_existing_checks(self):
        tests = text(Path(__file__)) + text(ROOT / "tests" / "test_services.py")
        for document in ("ADR.md", "SRS.md"):
            for name in re.findall(r"\bF(\d\d)\b", text(ROOT / document)):
                self.assertIn(f"test_f{name}_", tests, document)
            for name in re.findall(r"`(test_\w+)`", text(ROOT / document)):
                self.assertTrue(f"def {name}(" in tests or (ROOT / "tests" / f"{name}.py").exists(), name)

    def test_f17_every_built_requirement_has_a_test(self):
        srs = text(ROOT / "SRS.md")
        declared = re.findall(r"^\| \*\*(FR-\d+)\*\* \|", srs, re.M)
        planned = set(re.findall(r"^\| \*\*(FR-\d+)\*\* \| \*\(planned\)\*", srs, re.M))
        tested = set(re.findall(r"# (FR-\d+)", text(ROOT / "tests" / "test_services.py")))
        self.assertEqual(len(declared), len(set(declared)))
        self.assertEqual(set(declared) - planned, tested)
        matrix = srs.split("## 12.")[1]
        for number in declared:
            self.assertIn(number, matrix)

    def test_f18_references_between_documents_exist(self):
        srs, adr = text(ROOT / "SRS.md"), text(ROOT / "ADR.md")
        requirements = set(re.findall(r"\*\*((?:FR|QR|BR|UC|CON|ASM|RSK)-\d+)\*\*", srs))
        records = set(re.findall(r"^## (ADR-\d\d)", adr, re.M))
        for document in (srs, adr):
            self.assertLessEqual(set(re.findall(r"\b(?:FR|QR|BR|UC|CON|ASM|RSK)-\d\d\b", document)), requirements)
            self.assertLessEqual(set(re.findall(r"\bADR-\d\d\b", document)), records)

    def test_f19_third_person_only(self):
        for document in DOCUMENTS:
            for number, line in prose(document):
                self.assertNotRegex(line, r"(?i)\b(we|our|ours|my|mine|you|your|yours|let's|ourselves)\b", f"{document}:{number}")
                self.assertNotRegex(line, r"\b(us|Us|I|me|I'm|I've)\b", f"{document}:{number}")

    def test_f20_documents_stand_on_their_own(self):
        for document in DOCUMENTS:
            for number, line in prose(document):
                self.assertNotRegex(line, r"(?i)richards|\bford\b|textbook|\bbooks?\b|o'reilly|\bchapter", f"{document}:{number}")


if __name__ == "__main__":
    unittest.main()
