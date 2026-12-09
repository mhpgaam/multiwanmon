import http.cookiejar
import json
import re
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from multiwanmon import auth, demo, i18n, store, web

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
        status = self._open(urllib.request.Request(self.base + path, data=data))
        # A page waiting for a background test reloads itself; follow it to the result.
        self.waited = 0
        while 'http-equiv="refresh"' in self.body and self.path() != "/":
            self.waited += 1
            self.busy = self.body
            time.sleep(0.02)
            status = self.get(self.path())
        return status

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
        self.mails = []                 # (settings, code) of every test email "sent"
        self.mail_error = None
        original = web.mailer.send_test
        web.mailer.send_test = self.fake_send_test
        self.addCleanup(setattr, web.mailer, "send_test", original)

    def fake_send_test(self, email, code):
        if self.mail_error:
            raise OSError(self.mail_error)
        self.mails.append((email, code))

    def set_password(self, browser=None):
        browser = browser or self.browser
        browser.get("/setup")
        browser.post("/setup", password=PASSWORD, password2=PASSWORD)

    def set_network(self, parent="eth0", targets="1.1.1.1, 8.8.8.8"):
        b = self.browser
        b.post("/network", action="test", parent=parent, targets=targets)
        b.post("/network", action="next", parent=parent, targets=targets)

    EMAIL = {"enabled": "1", "smtp_host": "smtp.example.com", "smtp_port": "587",
             "security": "starttls", "username": "alerts@example.com",
             "smtp_password": "app-password", "from": "", "to": "admin@example.com",
             "subject_prefix": "[WAN]", "language": "en"}

    def post_email(self, action, **change):
        fields = {**self.EMAIL, "action": action, **change}
        self.browser.get("/notifications")
        self.browser.post("/notifications", **{k: v for k, v in fields.items() if v is not None})

    def save_email(self, **change):
        """Send the test email, then save with the code it carried."""
        self.post_email("test", **change)
        change = {**change, "smtp_password": web.MASK}          # what the browser sends back
        self.post_email("next", code=self.mails[-1][1], **change)

    def configure(self):
        """Password, network, two WANs and email, the way a user would do it page by page."""
        b = self.browser
        self.set_password()
        self.set_network()
        for label, ip in (("Fiber", "192.168.1.201"), ("Cable", "192.168.1.202")):
            b.post("/wans", action="add", label=label, source_ip=ip)
        self.save_email()

    finish_setup = configure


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
        self.assertEqual(timings["interval"], 60)
        self.assertEqual(store.check_targets("1.1.1.1 8.8.8.8"), (["1.1.1.1", "8.8.8.8"], {}))
        check = lambda **change: store.check_timings({**good, **change})[1]
        self.assertEqual(check(interval="x"), {"interval": "err.number"})
        self.assertEqual(check(interval="0"), {"interval": "err.positive"})
        self.assertEqual(check(down_after="-1"), {"down_after": "err.not_negative"})
        self.assertEqual(check(retry_interval="61"), {"retry_interval": "err.timings.retry"})
        self.assertEqual(check(ping_timeout="10"), {"ping_timeout": "err.timings.timeout"})
        self.assertEqual(store.check_targets("")[1], {"targets": "err.targets.empty"})
        self.assertEqual(store.check_targets("example.com")[1],
                         {"targets": "err.targets.invalid"})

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
        self.assertRegex(b.body, r"multiwanmon v\d+\.\d+\.\d+</span>")     # on every page

    def test_password_rules(self):
        b = self.browser
        b.get("/setup")
        b.post("/setup", password="", password2="")
        self.assertIn("Type a password.", b.body)
        self.assertEqual(store.check_password("x", "x"), {})
        b.post("/setup", password=PASSWORD, password2=PASSWORD + "x")
        self.assertIn("The two passwords are different.", b.body)
        self.assertIsNone(self.store.get()["auth"])

    def test_post_without_valid_csrf_is_refused(self):
        b = self.browser
        b.get("/setup")
        status = b.post("/setup", csrf="forged", password=PASSWORD, password2=PASSWORD)
        self.assertEqual(status, 403)
        self.assertIsNone(self.store.get()["auth"])

    def test_the_password_is_the_whole_setup(self):
        b = self.browser
        self.set_password()
        self.assertEqual(b.path(), "/")                     # straight to the normal pages
        self.assertIn("<nav", b.body)
        self.assertIn("No WAN has been added yet.", b.body)
        config = self.store.get()
        self.assertEqual((config["network"], config["wans"]), (None, []))
        self.assertFalse(config["email"]["enabled"])
        self.assertEqual(config["timings"]["interval"], 60)
        b.get("/setup")
        self.assertEqual(b.path(), "/")
        b.get("/wans")                                      # no WAN before the network
        self.assertIn("The network has not been chosen yet.", b.body)
        self.assertNotIn('name="source_ip"', b.body)
        b.post("/wans", action="add", label="Fiber", source_ip="192.168.1.201")
        self.assertEqual(self.store.get()["wans"], [])
        for path in ("/network", "/notifications", "/timings", "/account"):
            self.assertEqual(b.get(path), 200, path)

    def test_network_checks(self):
        b = self.browser
        self.set_password()
        test = lambda **fields: b.post("/network", action="test", **fields)
        go = lambda **fields: b.post("/network", action="next", **fields)
        good = {"parent": "eth0", "targets": "1.1.1.1, 8.8.8.8"}
        b.get("/network")
        self.assertRegex(b.body, r'value="next" disabled')          # locked before any test
        go(**good)
        self.assertIn("Test again.", b.body)                        # cannot skip the test
        test(parent="br0", targets="1.1.1.1")
        self.assertIn("The gateway does not answer", b.body)
        self.assertRegex(b.body, r'value="next" disabled')
        test(**good)
        self.assertIn("The gateway answers through the new interface.", b.body)
        self.assertNotRegex(b.body, r'value="next" disabled')
        self.assertIsNone(self.store.get()["network"])              # a test saves nothing
        test(**good)                                                # and can be repeated
        go(parent="eth0", targets="9.9.9.9")                        # changed after the test
        self.assertIn("Test again.", b.body)
        self.assertRegex(b.body, r'value="next" disabled')
        self.assertNotIn("The gateway answers", b.body)
        self.assertIsNone(self.store.get()["network"])
        test(parent="wlan0", targets="9.9.9.9")                     # Wi-Fi is fine
        go(parent="wlan0", targets="9.9.9.9")
        self.assertIn("Saved.", b.body)
        config = self.store.get()
        self.assertEqual((config["network"]["parent"], config["timings"]["targets"]),
                         ("wlan0", ["9.9.9.9"]))

    def test_slow_tests_say_so_instead_of_hanging(self):
        b = self.browser
        self.set_password()
        slow = lambda fn: lambda *args: (time.sleep(0.2), fn(*args))[1]
        self.backend.apply_network = slow(self.backend.apply_network)
        web.mailer.send_test = slow(self.fake_send_test)
        b.get("/network")
        b.post("/network", action="test", parent="eth0", targets="1.1.1.1")
        self.assertGreater(b.waited, 0)
        self.assertIn("Testing…", b.busy)
        self.assertRegex(b.busy, r'value="test" formnovalidate disabled')
        self.assertIn("The gateway answers through the new interface.", b.body)
        self.post_email("test")
        self.assertGreater(b.waited, 0)
        self.assertIn("Sending the test email…", b.busy)
        self.assertNotIn("Code from the test email", b.busy)
        self.assertIn("Code from the test email", b.body)
        self.assertEqual(len(self.mails), 1)

    def test_wans_add_test_remove(self):
        b = self.browser
        self.set_password()
        self.set_network()
        b.get("/wans")
        b.post("/wans", action="add", label="<b>Fiber</b>", source_ip="192.168.1.201")
        self.assertIn("&lt;b&gt;Fiber&lt;/b&gt;", b.body)
        self.assertNotIn("<b>Fiber</b>", b.body)
        b.post("/wans", action="add", label="Bad", source_ip="192.168.1.66")
        b.post("/wans", action="test", index="0")
        self.assertRegex(b.body, r"Answered at \d\d:\d\d:\d\d: 1\.1\.1\.1, 8\.8\.8\.8")
        b.post("/wans", action="test", index="1")
        self.assertRegex(b.body, r"No answer at \d\d:\d\d:\d\d from 1\.1\.1\.1, 8\.8\.8\.8")
        b.post("/wans", action="remove", index="1")
        b.post("/wans", action="remove", index="0")                 # the list may be emptied
        self.assertEqual(self.store.get()["wans"], [])

    def test_email_is_saved_only_with_the_code_of_a_test(self):
        b = self.browser
        self.set_password()
        b.get("/notifications")
        self.assertNotIn(" checked", b.body)
        self.assertNotIn(web.MASK, b.body)                          # no password yet: empty box
        self.assertNotIn(" required", b.body)       # hidden fields must not block saving
        self.assertIn("It needs an SMTP server with a login and a password", b.body)
        self.assertIn('value="next" formnovalidate', b.body)
        self.assertIn("btn secondary locked", b.body)               # Save starts locked
        b.post("/notifications", action="next")                     # off, nothing typed
        self.assertIn("Saved.", b.body)
        self.post_email("next")                                     # no test: refused
        self.assertIn("Send a test email.", b.body)
        self.assertFalse(self.store.get()["email"]["enabled"])
        self.post_email("test", to="")
        self.assertIn("Add at least one recipient.", b.body)
        self.assertIn('name="enabled" value="1" checked', b.body)
        self.mail_error = "connection refused"
        self.post_email("test")
        self.assertIn("could not be sent: connection refused", b.body)
        self.mail_error = None
        self.post_email("test")
        settings, code = self.mails[-1]
        self.assertRegex(code, r"^\d{6}$")
        self.assertEqual(settings["password"], "app-password")
        self.assertIn("Code from the test email", b.body)
        self.assertIn("Send the test email again", b.body)
        self.assertIn("cool cool-60", b.body)
        self.post_email("test", smtp_password=web.MASK)             # resend, too soon
        self.assertRegex(b.body, r"Wait \d+ s before sending it again.")
        self.assertEqual(len(self.mails), 1)
        for session in self.server.RequestHandlerClass.app.sessions._items.values():
            if "email_test" in session.notes:
                session.notes["email_test"]["sent_at"] -= web.RESEND_SECONDS
        self.post_email("test", smtp_password=web.MASK)             # later: a new code
        self.assertEqual(len(self.mails), 2)
        self.assertEqual(self.mails[-1][0], settings)
        self.post_email("next", smtp_password=web.MASK, code=code)
        if self.mails[-1][1] != code:
            self.assertIn("This is not the code of the last test email.", b.body)
        settings, code = self.mails[-1]
        self.assertIn('value="%s"' % web.MASK, b.body)              # shown as filled, masked
        self.assertNotIn("app-password", b.body)
        self.assertNotIn(code, b.body)
        self.assertEqual(self.store.get()["email"]["smtp_host"], "")    # a test saves nothing
        wrong = "%06d" % ((int(code) + 1) % 10 ** 6)
        self.post_email("next", smtp_password=web.MASK, code=wrong)
        self.assertIn("This is not the code of the last test email.", b.body)
        self.assertFalse(self.store.get()["email"]["enabled"])
        self.post_email("next", smtp_password=web.MASK, code=code, smtp_host="other.example.com")
        self.assertIn("Send a test email.", b.body)                 # changed after the test
        self.assertFalse(self.store.get()["email"]["enabled"])
        self.post_email("next", smtp_password=web.MASK, code=code)  # the tested ones, with the code
        self.assertIn("Saved.", b.body)
        saved = self.store.get()["email"]
        self.assertEqual((saved["enabled"], saved["password"]), (True, "app-password"))

    def test_email_switch_keeps_everything(self):
        b = self.browser
        self.set_password()
        self.save_email()
        before = self.store.get()["email"]
        self.post_email("next", enabled=None, smtp_host="", smtp_password="", to="")    # off
        self.assertEqual(self.store.get()["email"], {**before, "enabled": False})
        self.assertNotIn('name="enabled" value="1" checked', b.body)
        self.assertIn('value="smtp.example.com"', b.body)           # still there, only hidden
        self.assertIn('value="%s"' % web.MASK, b.body)
        sent = len(self.mails)
        self.post_email("next", smtp_password=web.MASK)     # back on, as saved: no new test
        self.assertEqual(self.store.get()["email"], before)
        self.assertEqual(len(self.mails), sent)
        # The language and the subject prefix do not affect delivery: no new test for them.
        self.post_email("next", smtp_password=web.MASK, language="pt-BR", subject_prefix="[Link]")
        self.assertIn("Saved.", b.body)
        saved = self.store.get()["email"]
        self.assertEqual((saved["language"], saved["subject_prefix"]), ("pt-BR", "[Link]"))
        self.assertEqual(len(self.mails), sent)
        self.assertNotRegex(b.body, r'name="subject_prefix"[^>]*data-base')
        self.assertRegex(b.body, r'name="smtp_host"[^>]*data-base')
        self.post_email("next", smtp_password=web.MASK, to="other@example.com")
        self.assertIn("Send a test email.", b.body)                 # but a recipient does
        self.assertEqual(self.store.get()["email"]["to"], ["admin@example.com"])
        self.save_email(smtp_password="another")
        self.assertEqual(self.store.get()["email"]["password"], "another")

    def test_config_file_is_private_and_smtp_password_is_never_shown(self):
        b = self.browser
        self.configure()
        path = Path(self.tmp.name) / "config.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        saved = json.loads(path.read_text())
        self.assertEqual(saved["email"]["password"], "app-password")
        self.assertNotIn(PASSWORD, path.read_text())
        b.get("/notifications")
        self.assertNotIn("app-password", b.body)

    def test_old_config_files_still_load(self):
        path = Path(self.tmp.name) / "config.json"
        old = store.default_config()
        del old["email"]["enabled"]
        old.update(setup=6, enabled=True)
        path.write_text(json.dumps(old))
        config = self.store.get()
        self.assertFalse(config["email"]["enabled"])
        self.assertNotIn("setup", config)

    def test_sign_out_and_in(self):
        b = self.browser
        self.configure()
        b.post("/logout")
        self.assertEqual(b.path(), "/login")
        b.get("/login")
        b.post("/login", password="wrong password")
        self.assertIn("Wrong password.", b.body)
        b.post("/login", password=PASSWORD)
        self.assertEqual(b.path(), "/")
        b.post("/logout")
        b.get("/notifications")                 # signing in from a page comes back to it
        self.assertIn('href="/login?next=/notifications"', b.body)
        b.get("/login?next=/notifications")
        b.post("/login", password="wrong password", next="/notifications")
        b.post("/login", password=PASSWORD,
               next=re.search(r'name="next" value="([^"]*)"', b.body).group(1))
        self.assertEqual(b.path(), "/notifications")
        b.post("/logout")
        b.get("/login?next=//example.com/")     # never to another site
        self.assertIn('name="next" value="/"', b.body)

    def test_forgotten_password_is_reset_from_the_host(self):
        b = self.browser
        self.configure()
        b.post("/logout")
        self.assertIn("--reset-password", b.body)
        # what "python3 -m multiwanmon --reset-password" does, from another process
        store.Store(self.tmp.name).update(lambda config: config.__setitem__("auth", None))
        b.get("/")
        self.assertEqual(b.path(), "/setup")
        self.assertIn("The password was reset on the host.", b.body)
        b.post("/wans", action="remove", index="0")
        self.assertEqual(len(self.store.get()["wans"]), 2)
        b.get("/setup")
        b.post("/setup", password="a brand new one", password2="a brand new one")
        self.assertEqual(b.path(), "/")
        config = self.store.get()
        self.assertTrue(auth.verify_password("a brand new one", config["auth"]))
        self.assertEqual(config["email"]["to"], ["admin@example.com"])

    def test_second_visitor_cannot_take_over(self):
        self.set_password()
        other = Browser(self.base)
        other.get("/setup")
        self.assertEqual(other.path(), "/")
        other.get("/login")
        other.post("/setup", password="another password", password2="another password")
        self.assertEqual(other.path(), "/")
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
        for path in ("/wans", "/network", "/notifications", "/timings", "/account", "/demo"):
            self.assertEqual(b.get(path), 200, path)
        self.assertEqual(b.get("/nope"), 404)
        self.assertEqual(b.get("/static/style.css"), 200)
        self.assertEqual(b.get("/static/../web.py"), 404)

    def test_viewing_needs_no_password_but_changing_does(self):
        b = self.browser
        b.post("/logout")
        for path in ("/", "/wans", "/network", "/notifications", "/account", "/timings"):
            self.assertEqual(b.get(path), 200, path)
            self.assertEqual(b.path(), path)
        self.assertIn("You are viewing only.", b.body)
        self.assertIn("<fieldset class=\"readonly\" disabled>", b.body)
        b.get("/notifications")
        self.assertNotIn("app-password", b.body)
        b.get("/wans")
        self.assertNotIn("Remove", b.body)
        b.post("/wans", action="test", index="0")       # a manual test needs no password
        self.assertEqual(b.path(), "/wans")
        self.assertRegex(b.body, r"Answered at \d\d:\d\d:\d\d: 1\.1\.1\.1, 8\.8\.8\.8")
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
        self.assertIn('<option value="%s" selected>' % self.backend.host_timezone(), b.body)
        self.assertIn('<option value="Asia/Kolkata">Asia/Kolkata (UTC+05:30)', b.body)
        self.assertNotIn("datalist", b.body)
        self.save_email(smtp_host="mail.example.com", smtp_port="465", security="ssl",
                        smtp_password=web.MASK)
        email = self.store.get()["email"]
        self.assertEqual((email["smtp_host"], email["password"]),
                         ("mail.example.com", "app-password"))
        b.get("/network")
        self.assertIn("The gateway answers through the new interface.", b.body)
        self.assertRegex(b.body, r'value="next" disabled')
        b.post("/network", action="test", parent="br0", targets="9.9.9.9")
        self.assertIn("The WANs already added are outside this network.", b.body)
        b.post("/network", action="test", parent="wlan0", targets="9.9.9.9")
        self.assertEqual(self.store.get()["network"]["parent"], "eth0")
        b.post("/network", action="next", parent="wlan0", targets="9.9.9.9")
        self.assertIn("Saved.", b.body)
        self.assertEqual(self.store.get()["network"]["parent"], "wlan0")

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

    def test_reset_all_from_the_host(self):
        b = self.browser
        self.assertEqual(b.get("/wans"), 200)
        store.Store(self.tmp.name).erase()      # what "python3 -m multiwanmon --reset-all" does
        b.get("/wans")
        self.assertEqual(b.path(), "/setup")
        self.assertIn("Choose the administrator password.", b.body)
        self.assertEqual(self.store.get()["wans"], [])
        self.assertFalse((Path(self.tmp.name) / "config.json").exists())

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
