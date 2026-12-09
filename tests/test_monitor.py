import copy
import email
import socketserver
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import test_ui
from multiwanmon import live, mailer, monitor, net, store
from multiwanmon.backend import DEFAULT_TIMINGS, DOWN, SUSPECT, UP

START = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
FIBER, CABLE = "192.168.1.201", "192.168.1.202"


class FakeStore:
    def __init__(self, **timings):
        self.config = store.default_config()
        self.config["timings"] = {**DEFAULT_TIMINGS, **timings}
        self.config["wans"] = [{"label": "Fiber", "source_ip": FIBER},
                               {"label": "Cable", "source_ip": CABLE}]

    def get(self):
        return copy.deepcopy(self.config)


class MonitorCase(unittest.TestCase):
    """Drives the monitor with a fake clock and a fake prober."""

    def start(self, **timings):
        self.store = FakeStore(**timings)
        self.clock = 0.0
        self.dead = set()               # source addresses that get no answer
        self.probed = []                # (time, sources) of every probe round
        self.events = []
        self.monitor = self.new_monitor()

    def new_monitor(self, state_file=None):
        return monitor.Monitor(
            self.store, self.probe, on_event=lambda event, status: self.events.append(event),
            monotonic=lambda: self.clock, now=lambda: START + timedelta(seconds=self.clock),
            state_file=state_file)

    def probe(self, sources, targets, timeout):
        self.probed.append((self.clock, list(sources)))
        return {source: [(target, source not in self.dead) for target in targets]
                for source in sources}

    def run_until(self, end):
        """Advance the fake clock to `end`, sleeping exactly as long as the monitor asks."""
        while True:
            wait = self.monitor.tick()
            if self.clock + wait > end:
                self.clock = end
                return
            self.clock += max(wait, 0.001)

    def state(self, index=0):
        return self.monitor.status()[index].state

    def rounds_of(self, source):
        return [round(when) for when, sources in self.probed if source in sources]


class StateMachineTest(MonitorCase):
    def test_up_links_are_tested_at_the_normal_interval(self):
        self.start()
        self.run_until(185)
        self.assertEqual(self.rounds_of(FIBER), [0, 60, 120, 180])
        self.assertEqual(self.probed[0][1], [FIBER, CABLE])     # both in the same round
        self.assertEqual(self.events, [])
        self.assertEqual(self.state(), UP)

    def test_outage_and_recovery(self):
        self.start()
        self.run_until(65)
        self.dead.add(FIBER)
        self.run_until(125)             # fails at 120: suspect, fast tests begin
        self.assertEqual(self.state(), SUSPECT)
        self.assertEqual(self.monitor.status()[0].since, START + timedelta(seconds=120))
        self.run_until(175)
        self.assertEqual(self.state(), SUSPECT)
        self.assertEqual(self.events, [])
        self.run_until(185)             # 60 s of failure: down, back to the normal interval
        self.assertEqual(self.state(), DOWN)
        self.assertEqual(self.state(1), UP)
        self.assertEqual([event.kind for event in self.events], ["down"])
        self.assertEqual(self.events[0].started, START + timedelta(seconds=120))
        self.run_until(400)
        self.assertEqual(self.rounds_of(FIBER),
                         [0, 60, 120, 130, 140, 150, 160, 170, 180, 240, 300, 360])
        self.dead.clear()
        self.run_until(425)             # answers at 420: not up yet, fast tests begin
        self.assertEqual(self.state(), DOWN)
        self.run_until(475)
        self.assertEqual(self.state(), DOWN)
        self.assertEqual(len(self.events), 1)
        self.run_until(485)             # 60 s of answers: up, counted from the first one
        self.assertEqual(self.state(), UP)
        up = self.events[1]
        self.assertEqual((up.kind, up.label), ("up", "Fiber"))
        self.assertEqual(up.ended - up.started, timedelta(seconds=300))
        self.assertEqual(self.monitor.status()[0].since, up.ended)
        self.run_until(545)
        self.assertEqual(self.rounds_of(FIBER)[-8:], [420, 430, 440, 450, 460, 470, 480, 540])

    def test_one_stray_answer_does_not_end_an_outage(self):
        self.start()
        self.dead.add(FIBER)
        self.run_until(65)
        self.assertEqual(self.state(), DOWN)
        self.dead.clear()               # the router lets one test through another link
        self.run_until(125)
        self.dead.add(FIBER)
        self.run_until(400)
        self.assertEqual(self.state(), DOWN)
        self.assertEqual([event.kind for event in self.events], ["down"])

    def test_up_at_the_first_answer_when_asked(self):
        self.start(up_after=0)
        self.dead.add(FIBER)
        self.run_until(65)
        self.dead.clear()
        self.run_until(125)
        self.assertEqual(self.state(), UP)

    def test_a_short_failure_sends_nothing(self):
        self.start()
        self.dead.add(FIBER)
        self.run_until(35)
        self.assertEqual(self.state(), SUSPECT)
        self.dead.clear()
        self.run_until(45)
        self.assertEqual(self.state(), UP)
        self.assertEqual(self.events, [])
        self.assertEqual(self.monitor.status()[0].since, START)     # still up since the start
        self.run_until(101)
        self.assertEqual(self.rounds_of(FIBER), [0, 10, 20, 30, 40, 100])

    def test_recovery_must_last_up_after(self):
        self.start(up_after=30)
        self.dead.add(FIBER)
        self.run_until(65)
        self.assertEqual(self.state(), DOWN)
        self.dead.clear()
        self.run_until(125)             # answers at 120, confirming with fast tests
        self.assertEqual(self.state(), DOWN)
        self.dead.add(FIBER)
        self.run_until(135)             # fails again at 130: recovery cancelled
        self.dead.clear()
        self.run_until(195)             # answers at 190
        self.run_until(215)
        self.assertEqual(self.state(), DOWN)
        self.run_until(225)             # 30 s of answers at 220
        self.assertEqual(self.state(), UP)
        up = self.events[-1]
        self.assertEqual(up.ended, START + timedelta(seconds=190))
        self.assertEqual(up.started, START)
        self.assertEqual(self.rounds_of(FIBER)[-6:], [120, 130, 190, 200, 210, 220])

    def test_down_after_zero_declares_at_the_first_failure(self):
        self.start(down_after=0)
        self.dead.add(CABLE)
        self.run_until(1)
        self.assertEqual(self.state(1), DOWN)
        self.assertEqual(self.events[0].label, "Cable")

    def test_configuration_changes_apply_without_restart(self):
        self.start()
        self.dead.add(FIBER)
        self.run_until(65)
        self.assertEqual(self.state(), DOWN)
        wans = self.store.config["wans"]
        wans[0]["label"] = "Fibre"                              # renamed: keeps its state
        wans[1] = {"label": "LTE", "source_ip": "192.168.1.203"}    # replaced: starts fresh
        self.run_until(70)
        status = self.monitor.status()
        self.assertEqual([(wan.label, wan.state) for wan in status],
                         [("Fibre", DOWN), ("LTE", UP)])
        self.assertIn("192.168.1.203", self.probed[-1][1])
        self.store.config["wans"] = []                          # nothing left to test
        count = len(self.probed)
        self.run_until(400)
        self.assertEqual(len(self.probed), count)


class RestartTest(MonitorCase):
    def test_a_confirmed_outage_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            self.start()
            self.monitor = self.new_monitor(path)
            self.dead.add(FIBER)
            self.run_until(100)
            self.assertEqual([event.kind for event in self.events], ["down"])
            started = self.events[0].started
            self.monitor = self.new_monitor(path)       # the container was re-created
            self.run_until(300)
            self.assertEqual(self.state(), DOWN)
            self.assertEqual(len(self.events), 1)       # not announced a second time
            self.dead.clear()
            self.run_until(400)
            self.assertEqual([event.kind for event in self.events], ["down", "up"])
            self.assertEqual(self.events[1].started, started)   # the real start of the outage
            self.monitor = self.new_monitor(path)
            self.run_until(500)
            self.assertEqual(self.state(), UP)
            self.assertEqual(len(self.events), 2)

    def test_an_unreadable_state_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text("not json")
            self.start()
            self.monitor = self.new_monitor(path)
            self.run_until(10)
            self.assertEqual(self.state(), UP)


class MailTest(unittest.TestCase):
    STATUS = [monitor.WanStatus("Fiber", FIBER, DOWN, START, START),
              monitor.WanStatus("Cable", CABLE, UP, START, START)]

    def test_down_and_up_messages(self):
        t0 = START + timedelta(minutes=12, seconds=40)
        t1 = t0 + timedelta(minutes=34, seconds=25)
        down = monitor.Event("down", "Fiber", FIBER, t0, None)
        up = monitor.Event("up", "Fiber", FIBER, t0, t1)
        self.assertEqual(mailer.alert(down, self.STATUS, "en", timezone.utc), (
            "Fiber went down at 03:12",
            "Fiber has not answered since 03:12:40.\nNow: Fiber DOWN \u00b7 Cable UP\n"))
        self.assertEqual(mailer.alert(up, self.STATUS, "pt-BR", timezone.utc), (
            "Fiber voltou às 03:47 (fora por 34 min 25 s)",
            "Fiber voltou às 03:47:05, após 34 min 25 s fora (03:12:40 \u2192 03:47:05).\n"
            "Agora: Fiber DOWN \u00b7 Cable UP\n"))
        zone = timezone(timedelta(hours=-3))            # times follow the configured zone
        self.assertEqual(mailer.alert(down, self.STATUS, "pt-BR", zone)[0],
                         "Fiber caiu às 00:12")
        long = monitor.Event("up", "Fiber", FIBER, t0, t0 + timedelta(days=1))
        self.assertIn("(2026-01-01 03:12:40 \u2192 2026-01-02 03:12:40)",
                      mailer.alert(long, self.STATUS, "en", timezone.utc)[1])

    def test_outbox_retries_in_order_and_drops_when_switched_off(self):
        config = FakeStore()
        config.config["email"]["enabled"] = True
        sent, broken = [], [True]

        def send(email, subject, body):
            if broken[0]:
                raise OSError("network is unreachable")
            sent.append(subject)
        outbox = mailer.Outbox(config, send)
        outbox.add("first", "body")
        outbox.add("second", "body")
        outbox.flush()
        self.assertEqual(outbox.pending(), (2, "network is unreachable"))
        broken[0] = False
        outbox.flush()
        self.assertEqual((sent, outbox.pending()), (["first", "second"], (0, "")))
        outbox.add("third", "body")
        config.config["email"]["enabled"] = False
        outbox.flush()
        self.assertEqual((sent, outbox.pending()), (["first", "second"], (0, "")))


class FakeSmtp(socketserver.StreamRequestHandler):
    """Just enough SMTP to receive one message from smtplib."""

    def handle(self):
        say = lambda text: self.wfile.write(text.encode() + b"\r\n")
        say("220 test")
        while True:
            line = self.rfile.readline().decode().strip()
            command = line[:4].upper()
            if command == "DATA":
                say("354 go on")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += self.rfile.readline()
                self.server.messages.append(data[:-5])
                say("250 ok")
            elif command == "QUIT" or not line:
                say("221 bye")
                return
            elif command == "EHLO":
                say("250-test")
                say("250 8BITMIME")
            else:
                say("250 ok")


class SmtpTest(unittest.TestCase):
    def test_an_alert_reaches_the_server(self):
        server = socketserver.TCPServer(("127.0.0.1", 0), FakeSmtp)
        server.messages = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        settings = {"smtp_host": "127.0.0.1", "smtp_port": server.server_address[1],
                    "security": "none", "username": "", "password": "",
                    "from": "alerts@example.com", "to": ["a@example.com", "b@example.com"],
                    "subject_prefix": "[WAN]"}
        event = monitor.Event("down", "Fiber", FIBER, START, None)
        mailer.send(settings, *mailer.alert(event, MailTest.STATUS, "pt-BR", timezone.utc))
        message = email.message_from_bytes(server.messages[0], policy=email.policy.default)
        self.assertEqual(message["Subject"], "[WAN] Fiber caiu às 03:00")
        self.assertEqual(message["From"], "alerts@example.com")
        self.assertEqual(message["To"], "a@example.com, b@example.com")
        self.assertIn("Fiber sem resposta desde 03:00:00.", message.get_content())


class LivePagesTest(test_ui.ServerCase):
    """The pages served from the real backend, with a fake prober underneath."""

    def test_status_shows_what_the_monitor_knows(self):
        dead = set()
        clock = [0.0]
        watcher = monitor.Monitor(self.store, lambda sources, targets, timeout: {
            source: [(target, source not in dead) for target in targets] for source in sources},
            monotonic=lambda: clock[0])
        app = self.server.RequestHandlerClass.app
        app.backend = live.LiveBackend(self.store, self.backend, watcher)
        self.finish_setup()
        b = self.browser
        watcher.tick()
        b.get("/")
        self.assertEqual(b.body.count("badge-up"), 2)
        dead.add("192.168.1.202")
        self.store.update(lambda config: config["timings"].__setitem__("down_after", 0))
        clock[0] += 61                                      # the next normal test is due
        watcher.tick()
        b.get("/")
        self.assertIn("Down: Cable", b.body)
        self.assertEqual(b.body.count("badge-down"), 1)
        self.assertNotIn("Emails waiting", b.body)
        app.backend.outbox = mailer.Outbox(self.store, lambda *args: 1 / 0)
        app.backend.outbox._queue.append(("subject", "body"))
        app.backend.outbox._error = "network is unreachable"
        b.get("/")
        self.assertIn("Emails waiting to be sent: 1.", b.body)
        self.assertIn("network is unreachable", b.body)


class NetTest(unittest.TestCase):
    def test_interfaces_from_ip_output(self):
        addresses = [
            {"ifname": "lo", "addr_info": [{"family": "inet", "local": "127.0.0.1",
                                            "prefixlen": 8, "scope": "host"}]},
            {"ifname": "eth0", "addr_info": [
                {"family": "inet", "local": "192.168.1.10", "prefixlen": 24, "scope": "global"},
                {"family": "inet", "local": "192.168.1.201", "prefixlen": 24, "scope": "global",
                 "secondary": True}]},
            {"ifname": "wlan0", "addr_info": [{"family": "inet", "local": "192.168.1.11",
                                               "prefixlen": 24, "scope": "global"}]},
            {"ifname": "docker0", "addr_info": [{"family": "inet", "local": "172.17.0.1",
                                                 "prefixlen": 16, "scope": "global"}]},
        ]
        routes = [{"dst": "default", "gateway": "192.168.1.1", "dev": "eth0"},
                  {"dst": "default", "gateway": "192.168.1.1", "dev": "wlan0"}]
        found = net.parse_interfaces(addresses, routes, lambda name: name == "wlan0")
        self.assertEqual(found, [
            {"name": "eth0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
             "address": "192.168.1.10", "wifi": False},
            {"name": "wlan0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
             "address": "192.168.1.11", "wifi": True}])


if __name__ == "__main__":
    unittest.main()


class HostTimezoneTest(unittest.TestCase):
    def test_localtime_link_wins_over_a_stale_timezone_file(self):
        import os
        import tempfile
        from multiwanmon import hostinfo
        with tempfile.TemporaryDirectory() as etc:
            with open(os.path.join(etc, "timezone"), "w", encoding="utf-8") as file:
                file.write("Etc/UTC\n")
            self.assertEqual(hostinfo.host_timezone(etc), "Etc/UTC")
            os.symlink("/usr/share/zoneinfo/Europe/London", os.path.join(etc, "localtime"))
            self.assertEqual(hostinfo.host_timezone(etc), "Europe/London")
