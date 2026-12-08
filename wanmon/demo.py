"""Simulated backend for UI development (--demo). Never used in production."""

import os
import zoneinfo
import threading
from datetime import datetime, timedelta

from .backend import DOWN, SUSPECT, UP, WanStatus

INTERFACES = [
    {"name": "eth0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
     "address": "192.168.1.10", "wifi": False},
    {"name": "wlan0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
     "address": "192.168.1.11", "wifi": True},
    {"name": "br0", "subnet": "192.168.50.0/24", "gateway": "192.168.50.1",
     "address": "192.168.50.10", "wifi": False},
]

# scenario -> {position of the WAN: (state, seconds in that state when the scenario was selected)}
SCENARIOS = {
    "all_up": {},
    "suspect": {1: (SUSPECT, 20)},
    "down": {0: (DOWN, 2065)},
    "power_cut": {0: (DOWN, 780), 2: (DOWN, 776)},
    "mixed": {0: (DOWN, 2065), 2: (SUSPECT, 20)},
    "all_down": {n: (DOWN, 95 - n) for n in range(64)},
    "many": {3: (DOWN, 2065), 8: (SUSPECT, 20), 16: (DOWN, 410)},
}

# Seconds each link had been up when the scenario was selected, by position.
UP_FOR = (266_700, 1_911_840, 52_260)

# The "many" scenario ignores the configured WANs, to show how the page scales.
MANY_WANS = [{"label": "WAN %d" % n, "source_ip": "192.168.1.%d" % (200 + n)} for n in range(1, 21)]

SAMPLE = {
    "network": {"parent": "eth0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
                "address": "192.168.1.10"},
    "wans": [
        {"label": "Fiber", "source_ip": "192.168.1.201"},
        {"label": "Cable", "source_ip": "192.168.1.202"},
        {"label": "LTE", "source_ip": "192.168.1.203"},
    ],
    "email": {"smtp_host": "smtp.example.com", "smtp_port": 587, "security": "starttls",
              "username": "alerts@example.com", "password": "", "from": "",
              "to": ["admin@example.com"], "subject_prefix": "[WAN]", "language": "en"},
}


class DemoBackend:
    def __init__(self, store) -> None:
        self.store = store
        self._lock = threading.Lock()
        self.set_scenario("all_up")

    def set_scenario(self, name: str) -> None:
        if name not in SCENARIOS:
            raise KeyError(name)
        with self._lock:
            self.scenario = name
            self._selected_at = datetime.now().astimezone()

    def status(self) -> list[WanStatus]:
        config = self.store.get()
        timings = config["timings"]
        now = datetime.now().astimezone()
        with self._lock:
            scenario = self.scenario
            selected_at = self._selected_at
        wans = MANY_WANS if scenario == "many" else config["wans"]
        overrides = SCENARIOS[scenario]
        result = []
        for index, wan in enumerate(wans):
            up_for = UP_FOR[index] if index < len(UP_FOR) else 40_000 + 91_000 * index
            state, age = overrides.get(index, (UP, up_for))
            since = selected_at - timedelta(seconds=age)
            elapsed = (now - since).total_seconds()
            # A suspect link that keeps failing is declared down, as the real monitor will do.
            if state == SUSPECT and elapsed >= timings["down_after"]:
                state = DOWN
            period = timings["retry_interval"] if state == SUSPECT else timings["interval"]
            last_check = now - timedelta(seconds=elapsed % period)
            result.append(WanStatus(wan["label"], wan["source_ip"], state, since, last_check))
        return result

    def interfaces(self) -> list[dict]:
        return [dict(interface) for interface in INTERFACES]

    def apply_network(self, network: dict) -> list[tuple[str, bool]]:
        checks = [("docker_socket", True), ("net_admin", True)]
        if network["parent"] == "wlan0":
            return checks + [("wired", False)]
        return checks + [("wired", True), ("gateway", network["parent"] != "br0")]

    def host_timezone(self) -> str:
        """The time zone of the machine the demo runs on."""
        try:
            name = os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
            zoneinfo.ZoneInfo(name)
            return name
        except (IndexError, KeyError, ValueError, OSError):
            return "UTC"

    def diagnose(self) -> list[tuple[str, bool]]:
        network = self.store.get()["network"]
        return self.apply_network(network) if network else []

    def ip_in_use(self, ip: str) -> bool:
        return ip.endswith(".13")

    def test_wan(self, wan: dict, timings: dict) -> list[tuple[str, bool]]:
        answered = not wan["source_ip"].endswith(".66")
        return [(target, answered) for target in timings["targets"]]
