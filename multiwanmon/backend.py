"""The boundary between the web UI and everything that touches the network.

The UI only ever talks to a Backend. During UI development the only
implementation is demo.DemoBackend; the real monitor and network code
replace it later without the pages changing.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

UP = "up"
SUSPECT = "suspect"
DOWN = "down"

DEFAULT_TIMINGS = {
    "interval": 60,
    "retry_interval": 10,
    "down_after": 60,
    "up_after": 60,     # a single answer is not enough: routers leak for a moment when links change
    "ping_timeout": 2,
    "targets": ["1.1.1.1", "8.8.8.8"],
}


@dataclass
class WanStatus:
    label: str
    source_ip: str
    state: str            # UP, SUSPECT or DOWN
    since: datetime       # start of the current state; for SUSPECT and DOWN, the first failed test
    last_check: datetime | None    # None until the first test


class Backend(Protocol):
    def status(self) -> list[WanStatus]:
        """Current state of every configured WAN."""

    def interfaces(self) -> list[dict]:
        """Host interfaces: name, subnet, gateway, address (the host's own), wifi."""

    def apply_network(self, network: dict) -> list[tuple[str, bool]]:
        """Create and attach the LAN interface; returns (check name, passed) pairs."""

    def host_timezone(self) -> str:
        """IANA name of the host's time zone, offered as the default; "UTC" if unknown."""

    def diagnose(self) -> list[tuple[str, bool]]:
        """The same checks for the network already configured, without changing anything."""

    def ip_in_use(self, ip: str) -> bool:
        """True if another device on the LAN already answers at this address."""

    def test_wan(self, wan: dict, timings: dict) -> list[tuple[str, bool]]:
        """One test of a WAN right now; returns (target, answered) pairs."""

    def mail_pending(self) -> tuple[int, str]:
        """Alert emails that could not be sent yet, and why the last attempt failed."""
