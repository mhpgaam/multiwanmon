"""What the program learns from, and does to, the network of the machine it runs on."""

import ipaddress
import json
import os
import subprocess
import threading
import time
import zoneinfo

from . import prober
from .dockerapi import GW_PRIORITY, DockerError


def local_timezone() -> str:
    """IANA name of this machine's time zone, or "UTC" if it cannot be told."""
    try:
        name = os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
        zoneinfo.ZoneInfo(name)
        return name
    except (IndexError, KeyError, ValueError, OSError):
        return "UTC"


def _ip_json(*args: str) -> list:
    try:
        done = subprocess.run(("ip", "-j", "-4") + args, capture_output=True, text=True,
                              timeout=10, check=True)
        return json.loads(done.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def parse_interfaces(addresses: list, routes: list, is_wifi=lambda name: False) -> list[dict]:
    """Interfaces that have an IPv4 address and a default gateway, from `ip -j` output."""
    gateways = {}
    for route in routes:
        if "gateway" in route and "dev" in route:
            gateways.setdefault(route["dev"], route["gateway"])
    found = []
    for link in addresses:
        name = link.get("ifname")
        info = next((a for a in link.get("addr_info", [])
                     if a.get("family") == "inet" and a.get("scope") == "global"
                     and not a.get("secondary")), None)
        if name not in gateways or info is None:
            continue
        subnet = ipaddress.IPv4Interface("{}/{}".format(info["local"], info["prefixlen"])).network
        found.append({"name": name, "subnet": str(subnet), "gateway": gateways[name],
                      "address": info["local"], "wifi": is_wifi(name)})
    return found


class HostNetwork:
    """Development mode without Docker (--no-docker): uses the host's interfaces as they are.

    Nothing is created or changed, so every interface IP typed in the UI must already be an
    address of this machine.
    """

    def interfaces(self) -> list[dict]:
        return parse_interfaces(
            _ip_json("addr", "show"), _ip_json("route", "show", "default"),
            lambda name: os.path.isdir("/sys/class/net/%s/wireless" % name))

    def apply_network(self, network: dict) -> list[tuple[str, bool]]:
        iface = next((i for i in self.interfaces() if i["name"] == network["parent"]), None)
        answered = prober.probe([network["parent"]], [network["gateway"]], 2)
        return [("gateway", answered[network["parent"]][0][1])]

    def ip_in_use(self, ip: str) -> bool:
        return False

    def host_timezone(self) -> str:
        return local_timezone()


# --- inside the Docker container ----------------------------------------------------

NETWORK = "multiwanmon-lan"      # the ipvlan network multiwanmon creates and attaches itself to
TABLE = "100"               # routing table used only by the tests


def _ip(*args: str) -> bool:
    try:
        return subprocess.run(("ip",) + args, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def has_net_admin() -> bool:
    try:
        with open("/proc/self/status", encoding="ascii") as file:
            effective = next(line for line in file if line.startswith("CapEff:"))
        return bool(int(effective.split()[1], 16) & (1 << 12))
    except (OSError, StopIteration, ValueError):
        return False


class DockerNetwork:
    """The real thing: an ipvlan (L2) network created through the Docker API, one address
    per WAN. ipvlan shares the host interface's MAC address, so it works on cable and on Wi-Fi.

    The first WAN's address attaches the container to the network (Docker needs one); the
    others are added to the same interface. The LAN's route lives only in the tests' table, so
    nothing else ever leaves with a WAN's address.
    """

    def __init__(self, docker, store, hostname: str | None = None) -> None:
        self.docker = docker
        self.store = store
        self.hostname = hostname or os.uname().nodename     # the container's own short id
        self._lock = threading.RLock()
        self._applied = None
        self._info = (0.0, None)
        self.error = ""             # why the last sync failed, for the log

    def _fail(self, error: Exception) -> None:
        if str(error) != self.error:        # log each distinct problem once
            print("multiwanmon: network: %s" % error, flush=True)
        self.error = str(error)

    # host facts, through the helper container

    def _helper(self, *args: str):
        try:
            image = self.docker.container(self.hostname)["Image"]
            output = self.docker.run(image, ["python3", "-m", "multiwanmon.hostinfo", *args],
                                     binds=["/etc:/host/etc:ro"])
            return json.loads(output.strip().splitlines()[-1])
        except (DockerError, ValueError, IndexError, KeyError):
            return None

    def _hostinfo(self) -> dict:
        with self._lock:
            when, info = self._info
            if info is None or time.monotonic() - when > 30:
                info = self._helper("info")
                self._info = (time.monotonic(), info)
            return info or {"interfaces": [], "timezone": "UTC"}

    def interfaces(self) -> list[dict]:
        return self._hostinfo()["interfaces"]

    def host_timezone(self) -> str:
        return self._hostinfo()["timezone"]

    def ip_in_use(self, ip: str) -> bool:
        network = self.store.get()["network"]
        answer = self._helper("arping", network["parent"], ip) if network else None
        return bool(answer and answer["in_use"])

    # checks shown on the Network page

    def apply_network(self, network: dict) -> list[tuple[str, bool]]:
        checks = [("docker_socket", self.docker.available()), ("net_admin", has_net_admin())]
        if not all(passed for _, passed in checks):
            return checks
        try:
            with self._lock:
                self._applied = None        # whatever happens, the next sync must look again
                self._ensure_network(network)
            checks.append(("lan", True))
        except DockerError as error:
            self._fail(error)
            return checks + [("lan", False)]
        config = self.store.get()
        sources = [wan["source_ip"] for wan in config["wans"]]
        if sources and config["network"] == network and self.sync(config):
            answered = prober.probe(sources[:1], [network["gateway"]], 2)[sources[0]][0][1]
        else:       # no address of our own yet: ask from the host's interface
            answer = self._helper("ping", network["parent"], network["gateway"])
            answered = bool(answer and answer["answered"])
        return checks + [("gateway", answered)]

    # making the container's network match the configuration

    def _ensure_network(self, network: dict) -> None:
        current = self.docker.network(NETWORK)
        if current is not None:
            ipam = (current.get("IPAM", {}).get("Config") or [{}])[0]
            same = (current.get("Driver") == "ipvlan"
                    and current.get("Options", {}).get("parent") == network["parent"]
                    and ipam.get("Subnet") == network["subnet"]
                    and ipam.get("Gateway") == network["gateway"])
            if same:
                return
            self.docker.disconnect(NETWORK, self.hostname)
            self.docker.remove_network(NETWORK)
        self.docker.create_ipvlan(NETWORK, network["parent"], network["subnet"],
                                   network["gateway"])

    def sync(self, config: dict) -> bool:
        """Idempotent. Returns True when the container's network matches the configuration."""
        network = config["network"]
        sources = [wan["source_ip"] for wan in config["wans"]]
        wanted = (json.dumps(network, sort_keys=True), tuple(sources))
        with self._lock:
            if wanted == self._applied:
                return True
            try:
                self._sync(network, sources)
            except DockerError as error:
                self._fail(error)
                self._applied = None
                return False
            self.error = ""
            self._applied = wanted
            return True

    def _sync(self, network: dict | None, sources: list[str]) -> None:
        if network is None or not sources:
            self.docker.disconnect(NETWORK, self.hostname)
            return
        self._ensure_network(network)
        me = self.docker.container(self.hostname)
        attached = me["NetworkSettings"]["Networks"]
        current = attached.get(NETWORK)
        if (current is None or current.get("IPAddress") != sources[0]
                or current.get("GwPriority", GW_PRIORITY) != GW_PRIORITY):
            if current is not None:
                self.docker.disconnect(NETWORK, self.hostname)
            self.docker.connect(NETWORK, self.hostname, sources[0])

        iface, others = None, []
        for link in _ip_json("addr", "show"):
            locals_ = [a["local"] for a in link.get("addr_info", [])]
            if sources[0] in locals_:
                iface, others = link["ifname"], [a for a in locals_ if a != sources[0]]
        if iface is None:
            raise DockerError("the LAN interface did not appear in the container")
        prefix = network["subnet"].split("/")[1]

        # Everything that is not a test leaves through the bridge.
        bridge = next((n.get("Gateway") for name, n in attached.items()
                       if name != NETWORK and n.get("Gateway")), None)
        if bridge:
            _ip("route", "replace", "default", "via", bridge)
        for address in others:
            if address not in sources:
                _ip("addr", "del", "{}/{}".format(address, prefix), "dev", iface)
        for address in sources[1:]:
            _ip("addr", "replace", "{}/{}".format(address, prefix), "dev", iface)
        _ip("route", "del", network["subnet"], "dev", iface)
        ok = (_ip("route", "replace", network["subnet"], "dev", iface, "table", TABLE)
              and _ip("route", "replace", "default", "via", network["gateway"], "dev", iface,
                      "table", TABLE))
        for _ in range(64):
            if not _ip("rule", "del", "table", TABLE):
                break
        for address in sources:
            ok = _ip("rule", "add", "from", address, "table", TABLE) and ok
        if not ok:
            raise DockerError("could not set the routes (is NET_ADMIN missing?)")
        # Tell the LAN who owns the extra addresses now. A re-created container has a new MAC
        # address, and the router would keep answering to the old one until its cache expired.
        announcements = []
        for address in sources[1:]:
            try:
                announcements.append(subprocess.Popen(
                    ["arping", "-U", "-q", "-c", "2", "-I", iface, address],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            except OSError:
                break
        for process in announcements:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
