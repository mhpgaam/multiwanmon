"""The real backend: the monitor for link states, a network object for everything else."""

from . import prober


class LiveBackend:
    def __init__(self, store, network, monitor, outbox=None) -> None:
        self.store = store
        self.network = network
        self.monitor = monitor
        self.outbox = outbox

    def mail_pending(self):
        return self.outbox.pending() if self.outbox else (0, "")

    def status(self):
        return self.monitor.status()

    def test_wan(self, wan: dict, timings: dict):
        source = wan["source_ip"]
        if hasattr(self.network, "sync"):       # a WAN just added may not be applied yet
            self.network.sync(self.store.get())
        return prober.probe([source], timings["targets"], timings["ping_timeout"])[source]

    def interfaces(self):
        return self.network.interfaces()

    def apply_network(self, network: dict):
        return self.network.apply_network(network)

    def diagnose(self):
        network = self.store.get()["network"]
        return self.network.apply_network(network) if network else []

    def ip_in_use(self, ip: str) -> bool:
        return self.network.ip_in_use(ip)

    def host_timezone(self) -> str:
        return self.network.host_timezone()
