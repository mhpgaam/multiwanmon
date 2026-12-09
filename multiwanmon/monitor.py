"""The monitor: one small state machine per WAN and the loop that schedules the tests."""

import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .backend import DOWN, SUSPECT, UP, WanStatus

IDLE = 2.0      # longest sleep, in seconds, so that configuration changes are picked up


@dataclass
class Event:
    kind: str                   # "down" or "up"
    label: str
    source_ip: str
    started: datetime           # the first failed test
    ended: datetime | None      # the first good test of the recovery; None for "down"


class Link:
    """The state of one WAN. Decisions use a monotonic clock; wall time is only reported."""

    def __init__(self, wan: dict, mono: float, wall: datetime) -> None:
        self.label = wan["label"]
        self.source_ip = wan["source_ip"]
        self.state = UP
        self.up_since = wall
        self.last_check = None
        self.due = mono         # test as soon as possible
        self.t0 = None          # (monotonic, wall) of the first failed test
        self.t1 = None          # (monotonic, wall) of the first good test while DOWN

    @property
    def since(self) -> datetime:
        return self.up_since if self.state == UP else self.t0[1]

    def record(self, ok: bool, mono: float, wall: datetime, timings: dict) -> Event | None:
        """Apply one test result taken at the given time; returns the event it caused, if any."""
        event = None
        self.last_check = wall
        if self.state == UP and not ok:
            self.state = SUSPECT
            self.t0 = (mono, wall)
        if self.state == SUSPECT:
            if ok:
                self.state = UP
                self.t0 = None
            elif mono - self.t0[0] >= timings["down_after"]:
                self.state = DOWN
                self.t1 = None
                event = Event("down", self.label, self.source_ip, self.t0[1], None)
        elif self.state == DOWN:
            if not ok:
                self.t1 = None
            else:
                if self.t1 is None:
                    self.t1 = (mono, wall)
                if mono - self.t1[0] >= timings["up_after"]:
                    event = Event("up", self.label, self.source_ip, self.t0[1], self.t1[1])
                    self.state = UP
                    self.up_since = self.t1[1]
                    self.t0 = self.t1 = None
        # Fast tests only while a change is being confirmed.
        confirming = self.state == SUSPECT or (self.state == DOWN and self.t1 is not None)
        self.due = mono + timings["retry_interval" if confirming else "interval"]
        return event


class Monitor:
    """probe(sources, targets, timeout) -> {source: [(target, answered), ...]}"""

    def __init__(self, store, probe, on_event=None, monotonic=time.monotonic, now=None,
                 prepare=None, state_file=None) -> None:
        self.store = store
        self.probe = probe
        self.prepare = prepare or (lambda config: None)     # makes the network match the config
        self.on_event = on_event or (lambda event, status: None)
        self.monotonic = monotonic
        self.now = now or (lambda: datetime.now().astimezone())
        self._links = {}        # by source IP, in configuration order
        self._lock = threading.Lock()
        # Confirmed outages survive a restart (an update of the container), so that a link
        # that was DOWN is not announced again and its UP message is not lost.
        self._state_file = Path(state_file) if state_file else None
        self._saved = self._load_outages()

    def _load_outages(self) -> dict:
        """{source IP: ISO time of the first failed test} for the links that were DOWN."""
        try:
            return dict(json.loads(self._state_file.read_text(encoding="utf-8")))
        except (AttributeError, OSError, ValueError, TypeError):
            return {}

    def _save_outages(self) -> None:
        outages = {link.source_ip: link.t0[1].isoformat()
                   for link in self._links.values() if link.state == DOWN}
        if outages == self._saved or self._state_file is None:
            return
        try:
            self._state_file.write_text(json.dumps(outages), encoding="utf-8")
            self._saved = outages
        except OSError as error:
            print("multiwanmon: could not save the link states: %s" % error, flush=True)

    def _new_link(self, wan: dict, mono: float, wall: datetime) -> Link:
        link = Link(wan, mono, wall)
        try:
            started = datetime.fromisoformat(self._saved[wan["source_ip"]])
        except (KeyError, ValueError, TypeError):
            return link
        link.state = DOWN
        link.t0 = (mono, started)
        return link

    def status(self) -> list[WanStatus]:
        with self._lock:
            return [WanStatus(link.label, link.source_ip, link.state, link.since,
                              link.last_check) for link in self._links.values()]

    def tick(self) -> float:
        """Run every test that is due; returns the seconds to sleep before the next call."""
        config = self.store.get()
        timings = config["timings"]
        self.prepare(config)
        mono, wall = self.monotonic(), self.now()
        with self._lock:
            links = {}
            for wan in config["wans"]:      # a WAN keeps its state while its address is kept
                link = self._links.get(wan["source_ip"]) or self._new_link(wan, mono, wall)
                link.label = wan["label"]
                links[wan["source_ip"]] = link
            self._links = links
            due = [link for link in links.values() if link.due <= mono]
            self._save_outages()
        if not links:
            return IDLE
        if due:
            results = self.probe([link.source_ip for link in due], timings["targets"],
                                 timings["ping_timeout"])
            with self._lock:
                events = [link.record(any(ok for _, ok in results[link.source_ip]),
                                      mono, wall, timings) for link in due]
                self._save_outages()
            for event in events:
                if event:
                    self.on_event(event, self.status())
        with self._lock:
            wait = min(link.due for link in links.values()) - self.monotonic()
        return max(0.0, min(wait, IDLE))

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                wait = self.tick()
            except Exception as error:      # the monitor must survive anything; try again
                print("multiwanmon: monitor error: %r" % error, flush=True)
                wait = IDLE
            stop.wait(wait)
