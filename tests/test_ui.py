import http.cookiejar
import json
import re
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from wanmon import auth, demo, i18n, store, web

PASSWORD = "correct horse battery"


class Browser:
    """A tiny client that keeps cookies and remembers the CSRF token of the last page."""

    def __init__(self, base, lang="en"):
        self.base = base
        self.lang = lang
        self.body = ""
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _open(self, request):
        request.add_header("Accept-Language", self.lang)
        try:
            with self.opener.open(request) as response:
                self.body = response.read().decode()
                self.url = response.url
                return response.status
        except urllib.error.HTTPError as error:
            with error:
                self.body = error.read().decode()
                self.url = error.url
                return error.code

    def get(self, path):
        return self._open(urllib.request.Request(self.base + path))

    def post(self, path, csrf=None, **fields):
        if csrf is None:
            csrf = re.search(r'name="csrf" value="([^"]+)"', self.body).group(1)
        data = urllib.parse.urlencode({"csrf": csrf, **fields}).encode()
        return self._open(urllib.request.Request(self.base + path, data=data))

    def path(self):
        return self.url[len(self.base):]


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = store.Store(self.tmp.name)
        self.backend = demo.DemoBackend(self.store)
        app = web.App(self.store, self.backend, auth.Sessions(), demo=True)
        self.server = web.make_server("127.0.0.1", 0, app)
        self.server.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.browser = Browser(self.base)

    def set_password(self, browser=None):
        browser = browser or self.browser
        browser.get("/setup")
        browser.post("/setup", step="password", password=PASSWORD, password2=PASSWORD)

    def finish_setup(self):
        b = self.browser
        self.set_password()
        b.post("/setup", step="network", parent="eth0")
        for label, ip in (("Fiber", "192.168.1.201"), ("Cable", "192.168.1.202")):
            b.post("/setup", step="wans", action="add", label=label, source_ip=ip)
        b.post("/setup", step="wans", action="next")
        b.post("/setup", step="email", action="next", smtp_host="smtp.example.com",
               smtp_port="587", security="starttls", username="alerts@example.com",
               smtp_password="app-password", to="admin@example.com",
               subject_prefix="[WAN]", language="en", **{"from": ""})
        b.post("/setup", step="timings", interval="60", retry_interval="10", down_after="60",
               up_after="0", ping_timeout="2", targets="1.1.1.1, 8.8.8.8", timezone="UTC")
        b.post("/setup", step="enable")


class I18nTest(unittest.TestCase):
    def test_both_languages_have_the_same_keys(self):
        self.assertEqual(set(i18n._TEXTS["en"]), set(i18n._TEXTS["pt-BR"]))

    def test_pick(self):
        self.assertEqual(i18n.pick("pt-BR", "en-US"), "pt-BR")
        self.assertEqual(i18n.pick(None, "pt-BR,pt;q=0.9,en;q=0.8"), "pt-BR")
        self.assertEqual(i18n.pick("xx", "de-DE"), "en")
        self.assertEqual(i18n.pick(None, None), "en")

    def test_duration(self):
        self.assertEqual(i18n.duration(25), "25 s")
        self.assertEqual(i18n.duration(2065), "34 min 25 s")
        self.assertEqual(i18n.duration(7500), "2 h 05 min")
        self.assertEqual(i18n.duration(266700), "3 d 2 h")
        self.assertEqual(i18n.duration(-3), "0 s")


class AuthTest(unittest.TestCase):
    def test_password_round_trip(self):
        record = auth.hash_password(PASSWORD)
        self.assertNotIn(PASSWORD, json.dumps(record))
        self.assertTrue(auth.verify_password(PASSWORD, record))
        self.assertFalse(auth.verify_password(PASSWORD + "x", record))

    def test_sessions(self):
        sessions = auth.Sessions()
        session = sessions.create()
        self.assertIs(sessions.get(session.token), session)
        self.assertIsNone(sessions.get("nope"))
        session.expires = 0
        self.assertIsNone(sessions.get(session.token))


class ValidationTest(unittest.TestCase):
    CONFIG = {
        "network": {"parent": "eth0", "subnet": "192.168.1.0/24", "gateway": "192.168.1.1",
                    "address": "192.168.1.10"},
        "wans": [{"label": "Fiber", "source_ip": "192.168.1.201"}],
    }

    def wan_error(self, label, ip):
        return store.check_wan(label, ip, self.CONFIG)[1]

    def test_wan(self):
        self.assertEqual(store.check_wan(" Cable ", "192.168.1.202", self.CONFIG),
                         ({"label": "Cable", "source_ip": "192.168.1.202"}, {}))
        self.assertEqual(self.wan_error("", "192.168.1.202"), {"label": "err.label.empty"})
        self.assertEqual(self.wan_error("x" * 33, "192.168.1.202"), {"label": "err.label.long"})
        self.assertEqual(self.wan_error("FIBER", "192.168.1.202"),
                         {"label": "err.label.duplicate"})
        self.assertEqual(self.wan_error("Cable", "nope"), {"source_ip": "err.ip.invalid"})
        self.assertEqual(self.wan_error("Cable", "10.0.0.5"), {"source_ip": "err.ip.outside"})
        self.assertEqual(self.wan_error("Cable", "192.168.1.255"),
                         {"source_ip": "err.ip.outside"})
        self.assertEqual(self.wan_error("Cable", "192.168.1.1"), {"source_ip": "err.ip.gateway"})
        self.assertEqual(self.wan_error("Cable", "192.168.1.10"), {"source_ip": "err.ip.host"})
        self.assertEqual(self.wan_error("Cable", "192.168.1.201"),
                         {"source_ip": "err.ip.duplicate"})

    def test_network(self):
        interfaces = demo.INTERFACES
        network, errors = store.check_network("eth0", interfaces, [])
        self.assertEqual(errors, {})
        self.assertEqual(network["subnet"], "192.168.1.0/24")
        self.assertNotIn("ip", network)
        check = lambda parent, wans=(): store.check_network(parent, interfaces, wans)[1]
        self.assertEqual(check("nope"), {"parent": "err.network.parent"})
        self.assertEqual(check("br0", self.CONFIG["wans"]),
                         {"parent": "err.network.wans_outside"})

    def test_timings(self):
        good = {"interval": "60", "retry_interval": "10", "down_after": "60", "up_after": "0",
                "ping_timeout": "2", "targets": "1.1.1.1 8.8.8.8"}
        timings, errors = store.check_timings(good)
        self.assertEqual(errors, {})
        self.assertEqual(timings["targets"], ["1.1.1.1", "8.8.8.8"])
        check = lambda **change: store.check_timings({**good, **change})[1]
        self.assertEqual(check(interval="x"), {"interval": "err.number"})
        self.assertEqual(check(interval="0"), {"interval": "err.positive"})
        self.assertEqual(check(down_after="-1"), {"down_after": "err.not_negative"})
        self.assertEqual(check(retry_interval="61"), {"retry_interval": "err.timings.retry"})
        self.assertEqual(check(ping_timeout="10"), {"ping_timeout": "err.timings.timeout"})
        self.assertEqual(check(targets=""), {"targets": "err.targets.empty"})
        self.assertEqual(check(targets="example.com"), {"targets": "err.targets.invalid"})

    def test_email(self):
        good = {"smtp_host": "smtp.example.com", "smtp_port": "587", "security": "starttls",
                "username": "alerts@example.com", "smtp_password": "", "from": "",
                "to": "a@example.com\nb@example.com", "subject_prefix": "[WAN]", "language": "en"}
        email, errors = store.check_email(good, {"password": "kept"})
        self.assertEqual(errors, {})
        self.assertEqual(email["password"], "kept")
        self.assertEqual(email["to"], ["a@example.com", "b@example.com"])
        check = lambda **change: store.check_email({**good, **change}, {})[1]
        self.assertEqual(check(smtp_host=""), {"smtp_host": "err.required"})
        self.assertEqual(check(smtp_port="70000"), {"smtp_port": "err.port"})
        self.assertEqual(check(security="tls"), {"security": "err.choice"})
        self.assertEqual(check(username="relay"), {"from": "err.from.missing"})
        self.assertEqual(check(to=""), {"to": "err.to.empty"})
        self.assertEqual(check(to="nobody"), {"to": "err.address"})


class SetupTest(ServerCase):
    def test_everything_redirects_to_setup_at_first(self):
        b = self.browser
        for path in ("/", "/wans", "/login"):
            self.assertEqual(b.get(path), 200)
            self.assertEqual(b.path(), "/setup", path)
        self.assertNotIn("<nav", b.body)
        self.assertNotIn("<script", b.body)

    def test_password_rules(self):
        b = self.browser
        b.get("/setup")
        b.post("/setup", step="password", password="short", password2="short")
        self.assertIn("Use at least 8 characters.", b.body)
        b.post("/setup", step="password", password=PASSWORD, password2=PASSWORD + "x")
        self.assertIn("The two passwords are different.", b.body)
        self.assertIsNone(self.store.get()["auth"])

    def test_post_without_valid_csrf_is_refused(self):
        b = self.browser
        b.get("/setup")
        status = b.post("/setup", csrf="forged", step="password",
                        password=PASSWORD, password2=PASSWORD)
        self.assertEqual(status, 403)
        self.assertIsNone(self.store.get()["auth"])

    def test_steps_cannot_be_skipped(self):
        b = self.browser
        self.set_password()
        b.post("/setup", step="enable")
        self.assertFalse(self.store.get()["enabled"])
        b.get("/setup?step=timings")
        self.assertIn("2. Network", b.body)

    def test_network_checks(self):
        b = self.browser
        self.set_password()
        b.post("/setup", step="network", parent="wlan0")
        self.assertIn("This interface is Wi-Fi", b.body)
        self.assertIsNone(self.store.get()["network"])
        b.post("/setup", step="network", parent="br0")
        self.assertIn("The gateway does not answer", b.body)
        b.post("/setup", step="network", parent="eth0")
        self.assertIn("Network configured: eth0.", b.body)
        self.assertIn("The gateway answers through the new interface.", b.body)
        self.assertEqual(self.store.get()["network"]["gateway"], "192.168.1.1")

    def test_wans_add_test_remove(self):
        b = self.browser
        self.set_password()
        b.post("/setup", step="network", parent="eth0")
        b.get("/setup?step=wans")
        b.post("/setup", step="wans", action="next")
        self.assertEqual(self.store.get()["setup"], 2)
        b.post("/setup", step="wans", action="add", label="<b>Fiber</b>", source_ip="192.168.1.201")
        self.assertIn("&lt;b&gt;Fiber&lt;/b&gt;", b.body)
        self.assertNotIn("<b>Fiber</b>", b.body)
        b.post("/setup", step="wans", action="add", label="Bad", source_ip="192.168.1.66")
        b.post("/setup", step="wans", action="test", index="0")
        self.assertIn("Answered: 1.1.1.1, 8.8.8.8", b.body)
        b.post("/setup", step="wans", action="test", index="1")
        self.assertIn("No answer from 1.1.1.1, 8.8.8.8", b.body)
        b.post("/setup", step="wans", action="remove", index="1")
        self.assertEqual(len(self.store.get()["wans"]), 1)

    def test_whole_wizard(self):
        b = self.browser
        self.finish_setup()
        self.assertEqual(b.path(), "/")
        self.assertIn("All links are up", b.body)
        self.assertIn("<nav", b.body)
        config = self.store.get()
        self.assertTrue(config["enabled"])
        self.assertTrue(store.setup_done(config))
        self.assertEqual([wan["label"] for wan in config["wans"]], ["Fiber", "Cable"])
        b.get("/setup")
        self.assertEqual(b.path(), "/")

    def test_config_file_is_private_and_smtp_password_is_never_shown(self):
        b = self.browser
        self.finish_setup()
        path = Path(self.tmp.name) / "config.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        saved = json.loads(path.read_text())
        self.assertEqual(saved["email"]["password"], "app-password")
        self.assertNotIn(PASSWORD, path.read_text())
        self.backend.store.update(lambda config: config.__setitem__("setup", 3))
        b.get("/setup?step=email")
        self.assertIn("A password is saved.", b.body)
        self.assertNotIn("app-password", b.body)

    def test_sign_out_and_in(self):
        b = self.browser
        self.finish_setup()
        b.post("/logout")
        self.assertEqual(b.path(), "/login")
        b.get("/login")
        b.post("/login", password="wrong password")
        self.assertIn("Wrong password.", b.body)
        b.post("/login", password=PASSWORD)
        self.assertEqual(b.path(), "/")

    def test_forgotten_password_is_reset_from_the_host(self):
        b = self.browser
        self.finish_setup()
        b.post("/logout")
        self.assertIn("--reset-password", b.body)
        # what "python3 -m wanmon --reset-password" does, followed by a restart
        self.store.update(lambda config: config.__setitem__("auth", None))
        b.get("/")
        self.assertEqual(b.path(), "/setup")
        self.assertIn("The password was reset on the host.", b.body)
        self.assertNotIn('class="steps"', b.body)
        b.post("/setup", step="enable")
        b.post("/setup", step="wans", action="remove", index="0")
        self.assertEqual(len(self.store.get()["wans"]), 2)
        b.get("/setup")
        b.post("/setup", step="password", password="a brand new one", password2="a brand new one")
        self.assertEqual(b.path(), "/")
        config = self.store.get()
        self.assertTrue(auth.verify_password("a brand new one", config["auth"]))
        self.assertTrue(config["enabled"])
        self.assertEqual(config["email"]["to"], ["admin@example.com"])

    def test_second_visitor_cannot_take_over(self):
        self.set_password()
        other = Browser(self.base)
        other.get("/setup")
        self.assertEqual(other.path(), "/login")
        other.post("/setup", step="password", password="another password",
                   password2="another password")
        self.assertTrue(auth.verify_password(PASSWORD, self.store.get()["auth"]))


class PagesTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.finish_setup()

    def test_status_in_portuguese(self):
        self.backend.set_scenario("power_cut")
        self.store.update(lambda config: config["wans"].append(
            {"label": "LTE", "source_ip": "192.168.1.203"}))
        self.browser.lang = "pt-BR"
        self.assertEqual(self.browser.get("/"), 200)
        body = self.browser.body
        self.assertIn("Fora do ar: Fiber, LTE", body)
        self.assertEqual(body.count("badge-down"), 2)
        self.assertEqual(body.count("badge-up"), 1)
        self.assertIn('http-equiv="refresh"', body)

    def test_every_scenario_renders(self):
        for name in demo.SCENARIOS:
            self.backend.set_scenario(name)
            self.assertEqual(self.browser.get("/"), 200, name)

    def test_other_pages(self):
        b = self.browser
        for path in ("/wans", "/network", "/email", "/timings", "/account", "/demo"):
            self.assertEqual(b.get(path), 200, path)
        self.assertEqual(b.get("/nope"), 404)
        self.assertEqual(b.get("/static/style.css"), 200)
        self.assertEqual(b.get("/static/../web.py"), 404)

    def test_viewing_needs_no_password_but_changing_does(self):
        b = self.browser
        b.post("/logout")
        for path in ("/", "/wans", "/network", "/email", "/account", "/timings"):
            self.assertEqual(b.get(path), 200, path)
            self.assertEqual(b.path(), path)
        self.assertIn("You are viewing only.", b.body)
        self.assertIn("<fieldset class=\"readonly\" disabled>", b.body)
        b.get("/email")
        self.assertNotIn("app-password", b.body)
        b.get("/wans")
        self.assertNotIn("Remove", b.body)
        b.post("/wans", action="test", index="0")       # a manual test needs no password
        self.assertEqual(b.path(), "/wans")
        self.assertIn("Answered: 1.1.1.1, 8.8.8.8", b.body)
        b.post("/wans", action="remove", index="0")
        self.assertEqual(b.path(), "/login")
        self.assertEqual(len(self.store.get()["wans"]), 2)
        b.get("/login")
        b.post("/timings", interval="30", retry_interval="10", down_after="60", up_after="0",
               ping_timeout="2", targets="1.1.1.1", timezone="UTC")
        self.assertEqual(b.path(), "/login")
        self.assertEqual(self.store.get()["timings"]["interval"], 60)

    def test_wans_page(self):
        b = self.browser
        b.get("/wans?edit=0")
        self.assertIn("Editing Fiber", b.body)
        b.post("/wans", action="save", index="0", label="Fibre", source_ip="192.168.1.202")
        self.assertIn("A WAN already uses this address.", b.body)
        b.post("/wans", action="save", index="0", label="Fibre", source_ip="192.168.1.201")
        self.assertEqual(self.store.get()["wans"][0], {"label": "Fibre",
                                                       "source_ip": "192.168.1.201"})
        b.post("/wans", action="add", label="LTE", source_ip="192.168.1.203")
        self.assertEqual(len(self.store.get()["wans"]), 3)
        b.post("/wans", action="remove", index="2")
        b.post("/wans", action="remove", index="1")
        b.post("/wans", action="remove", index="0")
        self.assertIn("At least one WAN is needed.", b.body)
        self.assertEqual(len(self.store.get()["wans"]), 1)

    def test_settings_pages_save(self):
        b = self.browser
        b.get("/timings")
        b.post("/timings", interval="30", retry_interval="40", down_after="60", up_after="0",
               ping_timeout="2", targets="1.1.1.1", timezone="UTC")
        self.assertIn("Cannot be longer than the normal interval.", b.body)
        b.post("/timings", interval="30", retry_interval="10", down_after="60", up_after="0",
               ping_timeout="2", targets="1.1.1.1", timezone="UTC")
        self.assertEqual(b.path(), "/timings")
        self.assertIn("Saved.", b.body)
        self.assertEqual(self.store.get()["timings"]["interval"], 30)
        b.post("/timings", interval="30", retry_interval="10", down_after="60", up_after="0",
               ping_timeout="2", targets="1.1.1.1", timezone="Mars/Olympus")
        self.assertIn("Unknown time zone.", b.body)
        b.post("/timings", interval="30", retry_interval="10", down_after="60", up_after="0",
               ping_timeout="2", targets="1.1.1.1", timezone="Europe/London")
        self.assertEqual(self.store.get()["timezone"], "Europe/London")
        self.store.update(lambda config: config.__setitem__("timezone", None))
        b.get("/timings")
        self.assertIn('value="%s"' % self.backend.host_timezone(), b.body)
        b.get("/email")
        b.post("/email", action="next", smtp_host="mail.example.com", smtp_port="465",
               security="ssl", username="alerts@example.com", smtp_password="",
               to="admin@example.com", subject_prefix="[WAN]", language="en", **{"from": ""})
        email = self.store.get()["email"]
        self.assertEqual((email["smtp_host"], email["password"]),
                         ("mail.example.com", "app-password"))
        b.get("/network")
        self.assertIn("The gateway answers through the new interface.", b.body)
        b.post("/network", parent="wlan0")
        self.assertIn("This interface is Wi-Fi", b.body)
        self.assertEqual(self.store.get()["network"]["parent"], "eth0")

    def test_account_changes_the_password(self):
        b = self.browser
        other = Browser(self.base)
        other.get("/login")
        other.post("/login", password=PASSWORD)
        new = PASSWORD + " staple"
        b.get("/account")
        b.post("/account", current_password="nope", password=new, password2=new)
        self.assertIn("This is not the current password.", b.body)
        b.post("/account", current_password=PASSWORD, password=new, password2=new)
        self.assertIn("Password changed.", b.body)
        self.assertTrue(auth.verify_password(new, self.store.get()["auth"]))
        other.get("/account")
        self.assertIn("You are viewing only.", other.body)

    def test_demo_shortcuts(self):
        b = self.browser
        b.get("/demo")
        b.post("/demo", action="erase")
        self.assertIsNone(self.store.get()["auth"])
        b.get("/")
        self.assertEqual(b.path(), "/setup")
        self.set_password()
        b.get("/demo")
        b.post("/demo", action="sample")
        self.assertEqual(b.path(), "/")
        self.assertEqual(len(self.store.get()["wans"]), 3)


if __name__ == "__main__":
    unittest.main()
