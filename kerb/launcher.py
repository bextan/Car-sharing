"""Starts every service as its own process, as in a real installation."""
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"accounts": [8101], "fleet": [8102], "pricing": [8103], "payments": [8104], "trips": [8105], "damage": [8106],
         "map": [8107, 8108]}
GATEWAY = 8080


def prepare(data: Path, ports: dict | None = None) -> None:
    data.mkdir(parents=True, exist_ok=True)
    os.environ["KERB_DATA"] = str(data)
    os.environ["KERB_PORTS"] = json.dumps(ports or PORTS)
    os.environ.setdefault("KERB_KEY", secrets.token_hex(16))       # shared by gateway and services
    os.environ.setdefault("KERB_SECRET", secrets.token_hex(32))    # signs identity tokens


class System:
    def __init__(self, data: Path, ports: dict | None = None):
        self.ports = ports or PORTS
        prepare(data, self.ports)
        self.processes: dict[str, subprocess.Popen] = {}

    def spawn(self, name: str, module: str, port: int) -> None:
        process = subprocess.Popen([sys.executable, "-m", f"kerb.{module}", str(port)], cwd=ROOT, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, text=True)
        if not process.stdout.readline():
            raise RuntimeError(f"{name} did not start, is its port in use?")
        self.processes[name] = process

    def start(self, service: str) -> None:
        for n, port in enumerate(self.ports[service], 1):
            self.spawn(f"{service}-{n}", f"services.{service}", port)

    def start_all(self) -> "System":
        for service in self.ports:
            self.start(service)
        self.spawn("gateway", "gateway", GATEWAY)
        return self

    def kill(self, name: str) -> None:
        process = self.processes.pop(name)
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()

    def kill_service(self, service: str) -> None:
        for name in [n for n in self.processes if n.rsplit("-", 1)[0] == service]:
            self.kill(name)

    def stop(self) -> None:
        for name in list(self.processes):
            self.kill(name)
