"""HTTP server and page rendering. Server-rendered HTML, no JavaScript."""

import copy
import html
import secrets
import smtplib
import sys
import threading
import time
import zoneinfo
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, urlsplit

from . import __version__, auth, i18n, mailer
from . import demo as demo_module
from . import store as st
from .backend import DOWN, SUSPECT, UP

ROOT = Path(__file__).parent
REFRESH_SECONDS = 10
RESEND_SECONDS = 60     # wait before the same test email may be sent again
BUSY_SECONDS = 1        # reload this often while a test is running in the background
MAX_BODY = 64 * 1024
NAV = (
    ("status", "/"),
    ("wans", "/wans"),
    ("network", "/network"),
    ("notifications", "/notifications"),
    ("timings", "/timings"),
    ("account", "/account"),
)
STATIC = {"style.css": "text/css; charset=utf-8"}
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' data:; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
EMAIL_FIELDS = ("smtp_host", "smtp_port", "security", "username", "from", "to",
                "subject_prefix", "language")
# What decides whether an email arrives. Only a change to one of these asks for a new test;
# the subject prefix and the language of the messages do not.
DELIVERY = ("smtp_host", "smtp_port", "security", "username", "password", "from", "to")
SETTINGS = ("wans", "network", "notifications", "timings")
MASK = "\u2022" * 8       # stands in the password box for a stored SMTP password
TIMING_FIELDS = st.NUMBERS
RESET_COMMAND = "docker exec multiwanmon python3 -m multiwanmon --reset-password"
TICK = "\u2713\ufe0e"      # text-style check mark and cross, never the emoji glyphs
CROSS = "\u2717\ufe0e"


class App:
    def __init__(self, store, backend, sessions, demo: bool = False) -> None:
        self.store = store
        self.backend = backend
        self.sessions = sessions
        self.demo = demo


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        """A browser that went away is not news; anything else gets one line, not a traceback."""
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError)):
            print("multiwanmon: request failed: %r" % error, flush=True)


def make_server(host: str, port: int, app: App) -> Server:
    handler = type("BoundHandler", (Handler,), {"app": app})
    return Server((host, port), handler)


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def render(name: str, **context) -> str:
    """Fill a template. Every value must already be HTML-safe."""
    text = (ROOT / "templates" / name).read_text(encoding="utf-8")
    return Template(text).substitute(context)


def same_delivery(one: dict, other: dict) -> bool:
    return all(one[name] == other[name] for name in DELIVERY)


def fmt_time(moment: datetime, now: datetime) -> str:
    if moment.date() == now.date():
        return moment.strftime("%H:%M:%S")
    return moment.strftime("%Y-%m-%d %H:%M")


class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "multiwanmon"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, format, *args) -> None:
        """Requests are not logged: the log holds only state changes and problems."""

    # --- request handling --------------------------------------------------------

    def do_GET(self) -> None:
        self.handle_request("GET")

    def do_POST(self) -> None:
        self.handle_request("POST")

    def handle_request(self, method: str) -> None:
        url = urlsplit(self.path)
        self.route = url.path
        self.query = parse_qs(url.query)
        self.form = {}
        self.out_headers = []
        self.refresh = 0        # seconds; set by a page that is waiting for a result
        self.session = None
        self.lang = i18n.pick(self._cookie("lang"), self.headers.get("Accept-Language"))

        if method == "GET" and self.route.startswith("/static/"):
            self.send_static(self.route[len("/static/"):])
            return

        self.session = self.app.sessions.get(self._cookie("session"))
        if self.session is None:
            self.session = self.app.sessions.create()
            self._set_session_cookie()
        if method == "POST" and not self._read_form():
            return

        self.cfg = self.app.store.get()
        target = self._gate()
        if target:
            self.redirect(target)
            return
        handler = self._routes().get((method, self.route))
        if handler is None:
            self.page_error(404)
        else:
            handler()

    def _routes(self) -> dict:
        routes = {
            ("GET", "/"): self.page_status,
            ("GET", "/setup"): self.page_setup,
            ("POST", "/setup"): self.post_setup,
            ("GET", "/login"): self.page_login,
            ("POST", "/login"): self.post_login,
            ("POST", "/logout"): self.post_logout,
            ("GET", "/lang"): self.set_lang,
        }
        for key in SETTINGS:
            routes[("GET", "/" + key)] = lambda key=key: self.page_settings(key)
            routes[("POST", "/" + key)] = lambda key=key: getattr(self, "_save_" + key)()
        routes[("GET", "/account")] = self.page_account
        routes[("POST", "/account")] = self.post_account
        if self.app.demo:
            routes[("GET", "/demo")] = self.page_demo
            routes[("POST", "/demo")] = self.post_demo
        return routes

    def _gate(self) -> str | None:
        """Where to send this request instead, or None to let it through."""
        route = self.route
        if route == "/lang" or (route == "/demo" and self.app.demo):
            return None
        if self.cfg["auth"] is None:        # nothing works before the password exists
            return None if route == "/setup" else "/setup"
        if route == "/setup":
            return "/"
        if self.session.authed:
            return "/" if route == "/login" else None
        # Anyone may look at every page and run a manual test; changing things needs the
        # password.
        harmless = self.command == "GET" or (route == "/wans" and self.field("action") == "test")
        return None if harmless or route == "/login" else "/login"

    def _read_form(self) -> bool:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        kind = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if not 0 <= length <= MAX_BODY or kind != "application/x-www-form-urlencoded":
            self.close_connection = True
            self.page_error(400)
            return False
        body = self.rfile.read(length).decode("utf-8", "replace")
        self.form = parse_qs(body, keep_blank_values=True)
        if not auth.same(self.raw("csrf"), self.session.csrf):
            self.page_error(403)
            return False
        return True

    # --- small helpers -----------------------------------------------------------

    def tr(self, key: str, **values) -> str:
        return i18n.t(self.lang, key, **values)

    def timezone(self) -> str:
        return self.cfg.get("timezone") or self.app.backend.host_timezone()

    def _cookie(self, name: str) -> str | None:
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        return jar[name].value if name in jar else None

    def _param(self, name: str) -> str:
        return self.query.get(name, [""])[0]

    def raw(self, name: str) -> str:
        return self.form.get(name, [""])[0]

    def field(self, name: str) -> str:
        return self.raw(name).strip()

    def _set_session_cookie(self) -> None:
        max_age = auth.SESSION_TTL if self.session.authed else auth.ANONYMOUS_TTL
        self.out_headers.append(("Set-Cookie", "session={}; Path=/; Max-Age={}; HttpOnly; "
                                 "SameSite=Lax".format(self.session.token, max_age)))

    def _sign_in(self) -> None:
        self.app.sessions.drop(self.session.token)
        self.session = self.app.sessions.create(authed=True)
        self._set_session_cookie()

    # --- responses ---------------------------------------------------------------

    def send_body(self, status: int, content_type: str, body: bytes, headers=()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        for name, value in (*self.out_headers, *headers):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, location: str) -> None:
        self.send_body(303, "text/plain; charset=utf-8", b"", headers=(("Location", location),))

    def send_static(self, name: str) -> None:
        if name not in STATIC:
            self.page_error(404)
            return
        self.send_body(200, STATIC[name], (ROOT / "static" / name).read_bytes())

    def send_page(self, page: str, heading: str, content: str, *, status: int = 200,
                  refresh: int = 0, bare: bool = False) -> None:
        """bare pages (setup, sign in, errors) have no main menu."""
        nav = ""
        if not bare:
            nav = '<nav aria-label="{}">{}</nav>'.format(esc(self.tr("nav.label")), "".join(
                '<a href="{href}"{current}>{label}</a>'.format(
                    href=href,
                    current=' aria-current="page"' if key == page else "",
                    label=esc(self.tr("nav." + key)))
                for key, href in NAV))
        user = ""
        if not bare and not self.session.authed:
            user = '<a class="btn quiet logout" href="/login?next={}">{}</a>'.format(
                quote(self.route, safe="/"), esc(self.tr("btn.login")))
            if page == "wans":          # only the "test now" buttons are left, and they work
                content = self.notice("info", self.tr("readonly.notice")) + content
            elif page in SETTINGS or page == "account":
                # Read-only view: a disabled fieldset switches off every control inside it.
                content = '{}<fieldset class="readonly" disabled>{}</fieldset>'.format(
                    self.notice("info", self.tr("readonly.notice")), content)
        if self.session and self.session.authed:
            user = ('<form class="logout" method="post" action="/logout">{}'
                    '<button class="btn quiet">{}</button></form>').format(
                        self.csrf_input(), esc(self.tr("btn.logout")))
        langs = "".join(
            '<strong>{name}</strong>'.format(name=esc(i18n.LANG_NAMES[code]))
            if code == self.lang else
            '<a href="/lang?l={code}&amp;next={next}">{name}</a>'.format(
                code=quote(code), next=quote(self.route, safe="/"),
                name=esc(i18n.LANG_NAMES[code]))
            for code in i18n.LANGS)
        banner = ""
        if self.app.demo:
            banner = '<p class="demo">{text} <a href="/demo">{link}</a></p>'.format(
                text=esc(self.tr("demo.banner")), link=esc(self.tr("demo.link")))
        meta = ""
        if refresh:
            meta = '<meta http-equiv="refresh" content="{}">'.format(refresh)
        body = render(
            "base.html",
            lang=esc(self.lang),
            title=esc(heading) + " · multiwanmon",
            refresh=meta,
            nav=nav,
            user=user,
            demo=banner,
            heading=esc(heading),
            content=content,
            lang_label=esc(self.tr("lang.label")),
            langs=langs,
            version=esc(__version__),
        )
        self.send_body(status, "text/html; charset=utf-8", body.encode("utf-8"))

    def page_error(self, status: int) -> None:
        content = '<p class="note">{text}</p><p><a href="/">{back}</a></p>'.format(
            text=esc(self.tr("error.%d.text" % status)), back=esc(self.tr("error.back")))
        self.send_page("", self.tr("error.%d" % status), content, status=status, bare=True)

    # --- form building -----------------------------------------------------------

    def csrf_input(self) -> str:
        return '<input type="hidden" name="csrf" value="{}">'.format(esc(self.session.csrf))

    def form_open(self, action: str, cls: str = "form") -> str:
        return '<form class="{}" method="post" action="{}">{}'.format(
            cls, action, self.csrf_input())

    def _wrap(self, name: str, label_key: str, control: str, help_key: str, error: str) -> str:
        parts = ['<div class="field{}">'.format(" invalid" if error else ""),
                 '<label for="f-{}">{}</label>'.format(name, esc(self.tr(label_key))),
                 control]
        # Some address texts name the configured network.
        subnet = (self.cfg["network"] or {}).get("subnet", "")
        if help_key:
            parts.append('<p class="help">{}</p>'.format(esc(self.tr(help_key, subnet=subnet))))
        if error:
            parts.append('<p class="error">{}</p>'.format(esc(self.tr(error, subnet=subnet))))
        parts.append("</div>")
        return "".join(parts)

    def text_field(self, name: str, label_key: str, value="", *, kind: str = "text",
                   help_key: str = "", error: str = "", attrs: str = "") -> str:
        control = '<input id="f-{0}" name="{0}" type="{1}" value="{2}"{3}>'.format(
            name, kind, esc(value), " " + attrs if attrs else "")
        return self._wrap(name, label_key, control, help_key, error)

    def area_field(self, name: str, label_key: str, value="", *, help_key: str = "",
                   error: str = "") -> str:
        control = '<textarea id="f-{0}" name="{0}" rows="3">{1}</textarea>'.format(
            name, esc(value))
        return self._wrap(name, label_key, control, help_key, error)

    def select_field(self, name: str, label_key: str, options, selected: str, *,
                     help_key: str = "", error: str = "") -> str:
        control = '<select id="f-{0}" name="{0}">{1}</select>'.format(name, "".join(
            '<option value="{}"{}>{}</option>'.format(
                esc(value), " selected" if value == selected else "", esc(text))
            for value, text in options))
        return self._wrap(name, label_key, control, help_key, error)

    def button(self, label_key: str, action: str = "", cls: str = "primary") -> str:
        value = ' name="action" value="{}"'.format(action) if action else ""
        return '<button class="btn {}"{}>{}</button>'.format(cls, value, esc(self.tr(label_key)))

    def notice(self, kind: str, text: str) -> str:
        return '<p class="notice notice-{}" role="status">{}</p>'.format(kind, esc(text))

    # --- status ------------------------------------------------------------------

    def page_status(self) -> None:
        zone = zoneinfo.ZoneInfo(self.timezone())
        now = datetime.now(zone)
        wans = self.app.backend.status()
        timings = self.cfg["timings"]

        down = [w.label for w in wans if w.state == DOWN]
        suspect = [w.label for w in wans if w.state == SUSPECT]
        lines = []
        if down:
            lines.append(self.tr("status.summary.down", names=", ".join(down)))
        if suspect:
            lines.append(self.tr("status.summary.suspect", names=", ".join(suspect)))
        if not wans:
            lines.append(self.tr("status.empty"))
        elif not lines:
            lines.append(self.tr("status.summary.all_up"))
        worst = DOWN if down else SUSPECT if suspect else UP

        cards = []
        for wan in wans:
            elapsed = (now - wan.since).total_seconds()
            when = fmt_time(wan.since.astimezone(zone), now)
            detail = self.tr("status.%s_since" % wan.state, when=when, dur=i18n.duration(elapsed))
            if wan.state == SUSPECT:
                left = max(0, timings["down_after"] - elapsed)
                detail += " " + self.tr("status.suspect_deadline", left=i18n.duration(left))
            cards.append(render(
                "status_wan.html",
                state=esc(wan.state),
                badge=esc(wan.state.upper()),
                label=esc(wan.label),
                detail=esc(detail),
                probe_ip_label=esc(self.tr("status.probe_ip")),
                probe_ip=esc(wan.source_ip),
                last_check_label=esc(self.tr("status.last_check")),
                last_check=esc(fmt_time(wan.last_check.astimezone(zone), now)
                               if wan.last_check else "\u2013"),
            ))

        waiting, error = self.app.backend.mail_pending()
        notice = ""
        if waiting:
            notice = self.notice("error", self.tr("status.mail_pending", count=waiting,
                                                  seconds=mailer.RETRY, error=error))
        content = notice + render(
            "status.html",
            worst=esc(worst),
            summary="<br>".join(esc(line) for line in lines),
            cards="".join(cards),
            updated=esc(self.tr("status.updated", time=now.strftime("%H:%M:%S"),
                                seconds=REFRESH_SECONDS)),
        )
        self.send_page("status", self.tr("status.title"), content, refresh=REFRESH_SECONDS)

    # --- settings pages ------------------------------------------------------------

    def page_settings(self, key: str, errors: dict | None = None,
                      values: dict | None = None) -> None:
        errors = errors or {}
        flash = self.session.pop_flash()
        content = self._notices(errors, flash) + getattr(self, "_form_" + key)(errors, values)
        self.send_page(key, self.tr("nav." + key), content, refresh=self.refresh)

    def _busy(self, key: str) -> str:
        """Shown while a test runs: the page reloads by itself until the result is there."""
        self.refresh = BUSY_SECONDS
        return '<p class="notice notice-info busy" role="status">{}</p>'.format(
            esc(self.tr(key)))

    def _notices(self, errors: dict, flash: dict) -> str:
        out = self.notice("error", self.tr(errors["_"])) if "_" in errors else ""
        if "notice" in flash:
            out += self.notice(*flash["notice"])
        return out

    def _saved(self) -> None:
        self.session.flash["notice"] = ("ok", self.tr("saved"))

    # --- account -----------------------------------------------------------------

    def page_account(self, errors: dict | None = None) -> None:
        errors = errors or {}
        flash = self.session.pop_flash()
        langs = " · ".join(
            "<strong>{}</strong>".format(esc(i18n.LANG_NAMES[code])) if code == self.lang else
            '<a href="/lang?l={}&amp;next=/account">{}</a>'.format(
                quote(code), esc(i18n.LANG_NAMES[code]))
            for code in i18n.LANGS)

        def password(name, autocomplete):
            label = "field.new_password" if name == "password" else "field." + name
            return self.text_field(name, label, kind="password",
                                   error=errors.get(name, ""),
                                   attrs='autocomplete="{}" required'.format(autocomplete))

        content = (self._notices(errors, flash)
                   + "<h2>{}</h2>".format(esc(self.tr("account.password")))
                   + self.form_open("/account")
                   + password("current_password", "current-password")
                   + password("password", "new-password")
                   + password("password2", "new-password")
                   + '<p class="actions">{}</p></form>'.format(self.button("btn.change_password"))
                   + "<h2>{}</h2>".format(esc(self.tr("account.lang")))
                   + '<p>{}</p><p class="note">{}</p>'.format(
                       langs, esc(self.tr("account.lang.help")))
                   + "<h2>{}</h2>".format(esc(self.tr("account.forgot")))
                   + '<p class="note forgot">{} <code>{}</code></p>'.format(
                       esc(self.tr("login.forgot")), esc(RESET_COMMAND)))
        self.send_page("account", self.tr("nav.account"), content)

    def post_account(self) -> None:
        if not auth.verify_password(self.raw("current_password"), self.cfg["auth"]):
            time.sleep(1)
            self.page_account({"current_password": "err.password.current"})
            return
        password = self.raw("password")
        errors = st.check_password(password, self.raw("password2"))
        if errors:
            self.page_account(errors)
            return
        record = auth.hash_password(password)
        self.app.store.update(lambda config: config.__setitem__("auth", record))
        self.app.sessions.clear()               # signs out every other browser
        self.session = self.app.sessions.create(authed=True)
        self._set_session_cookie()
        self.session.flash["notice"] = ("ok", self.tr("account.password.changed"))
        self.redirect("/account")

    # --- sign in and out ---------------------------------------------------------

    def _next(self) -> str:
        """The page to go back to after signing in; only a path of this site is accepted."""
        target = self._param("next") or self.field("next")
        if not target.startswith("/") or target.startswith("//") or "\\" in target:
            target = "/"
        return target

    def page_login(self, error: str = "") -> None:
        content = (self.form_open("/login")
                   + '<input type="hidden" name="next" value="{}">'.format(esc(self._next()))
                   + self.text_field("password", "field.password", kind="password", error=error,
                                     attrs='autocomplete="current-password" autofocus required')
                   + '<p class="actions">{}</p></form>'.format(self.button("btn.login"))
                   + '<p class="note forgot">{} <code>{}</code></p>'.format(
                       esc(self.tr("login.forgot")), esc(RESET_COMMAND)))
        self.send_page("", self.tr("login.title"), content, bare=True)

    def post_login(self) -> None:
        if auth.verify_password(self.raw("password"), self.cfg["auth"]):
            self._sign_in()
            self.redirect(self._next())     # back to the page the sign-in was started from
        else:
            time.sleep(1)
            self.page_login("err.login")

    def post_logout(self) -> None:
        self.app.sessions.drop(self.session.token)
        self.session = self.app.sessions.create()
        self._set_session_cookie()
        self.redirect("/login")

    def set_lang(self) -> None:
        target = self._next()
        code = self._param("l")
        if code in i18n.LANGS:
            self.out_headers.append(
                ("Set-Cookie",
                 "lang={}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly".format(code)))
        self.redirect(target)

    # --- first visit: create the password --------------------------------------------

    def page_setup(self, errors: dict | None = None) -> None:
        errors = errors or {}
        # Settings without a password: it was removed with --reset-password.
        reset = self.cfg["network"] is not None or bool(self.cfg["wans"])
        content = (self._intro("reset.intro" if reset else "setup.password.intro")
                   + self.form_open("/setup")
                   + self.text_field("password", "field.password", kind="password",
                                     error=errors.get("password", ""),
                                     attrs='autocomplete="new-password" autofocus required')
                   + self.text_field("password2", "field.password2", kind="password",
                                     error=errors.get("password2", ""),
                                     attrs='autocomplete="new-password" required')
                   + '<p class="actions">{}</p></form>'.format(self.button("btn.set_password")))
        self.send_page("", self.tr("reset.title" if reset else "setup.title"), content, bare=True)

    def post_setup(self) -> None:
        password = self.raw("password")
        errors = st.check_password(password, self.raw("password2"))
        if errors:
            self.page_setup(errors)
            return
        record = auth.hash_password(password)
        self.app.store.update(lambda config: config.__setitem__("auth", record))
        self.app.sessions.clear()       # after a reset, whoever was signed in no longer is
        self.session = self.app.sessions.create(authed=True)
        self._set_session_cookie()
        self.redirect("/")

    def _intro(self, key: str) -> str:
        return '<p class="intro">{}</p>'.format(esc(self.tr(key)))

    # --- network ---------------------------------------------------------------------

    def _checks(self, results) -> str:
        items = "".join(
            '<li class="{cls}"><span class="mark" aria-hidden="true">{mark}</span> {text}</li>'
            .format(cls="ok" if passed else "fail", mark=TICK if passed else CROSS,
                    text=esc(self.tr("diag.%s.%s" % (name, "ok" if passed else "fail"))))
            for name, passed in results)
        return '<h3>{}</h3><ul class="checks">{}</ul>'.format(esc(self.tr("diag.title")), items)

    def _form_network(self, errors, values) -> str:
        network = self.cfg["network"]
        interfaces = self.app.backend.interfaces()
        saved = {"parent": network["parent"] if network else "",
                 "targets": ", ".join(self.cfg["timings"]["targets"])}
        tested = self.session.notes.get("network_test")     # the last test of this session
        if values is None:
            values = dict(tested["values"]) if tested else dict(saved)
            if not values["parent"] and interfaces:
                values["parent"] = interfaces[0]["name"]
        running = bool(tested) and tested["results"] is None
        results = tested["results"] if tested and tested["values"] == values else None
        # Save is unlocked by a passed test of exactly these values.
        ready = not errors and results is not None and tested["passed"]
        # What is on screen was tested. The page has no JavaScript, so the stylesheet does the
        # reacting: as soon as another interface is picked, or the addresses stop matching the
        # pattern below, it hides the result and locks Save. The server checks again when the
        # form arrives.
        baseline = results is not None
        pattern = ""
        if baseline:
            pattern = ' pattern="{}"'.format(esc(values["targets"].replace(".", "\\.")))
        radios = "".join(
            '<label class="radio"><input type="radio" name="parent" value="{name}"{checked}>'
            '<span><strong>{name}</strong> <span class="muted">{subnet} · {gateway}</span>'
            '</span></label>'.format(
                name=esc(iface["name"]),
                checked=(" checked data-tested" if baseline else " checked")
                if iface["name"] == values["parent"] else "",
                subnet=esc(iface["subnet"]),
                gateway=esc(self.tr("iface.gateway", gateway=iface["gateway"])))
            for iface in interfaces)
        parent_error = ""
        if "parent" in errors:
            parent_error = '<p class="error">{}</p>'.format(esc(self.tr(errors["parent"])))
        proceed = '<button class="btn {}" name="action" value="next"{}>{}</button>'.format(
            "primary" if ready else "secondary", "" if ready else " disabled",
            esc(self.tr("btn.save")))
        busy = " disabled" if running else ""
        out = (self._intro("setup.network.intro")
               + '<div class="{}">'.format("tested" if baseline else "untested")
               + self.form_open("/network")
               + '<fieldset class="field{}"><legend>{}</legend>{}{}</fieldset>'.format(
                   " invalid" if parent_error else "", esc(self.tr("field.parent")),
                   radios, parent_error)
               + self.text_field("targets", "field.targets", values["targets"],
                                 help_key="help.targets", error=errors.get("targets", ""),
                                 attrs='autocomplete="off" required' + pattern)
               + '<p class="actions"><button class="btn {}" name="action" value="test" '
                 'formnovalidate{}>{}</button> {}</p><p class="retest">{}</p></form>'.format(
                     "secondary" if ready else "primary", busy,
                     esc(self.tr("btn.test_network")), proceed,
                     esc(self.tr("err.network.retest"))))
        if running:
            out += self._busy("network.testing")
        elif results is None and network is not None and not errors and values == saved:
            results = self.app.backend.diagnose()
        if results:
            out += '<div class="results">{}</div>'.format(self._checks(results))
        return out + "</div>"

    def _save_network(self) -> None:
        """"Test" checks the typed values and saves nothing; only Save saves."""
        backend = self.app.backend
        notes = self.session.notes
        values = {"parent": self.field("parent"), "targets": self.field("targets")}
        network, errors = st.check_network(values["parent"], backend.interfaces(),
                                           self.cfg["wans"])
        targets, target_errors = st.check_targets(values["targets"])
        errors.update(target_errors)
        if errors:
            notes.pop("network_test", None)
            self.page_settings("network", errors, values)
            return
        running = notes.get("network_test")
        if running and running["results"] is None:     # a second click while it is testing
            self.redirect("/network")
            return
        if self.field("action") == "test":
            # The test takes seconds: it runs in the background and the page, which says
            # "Testing" meanwhile, reloads until the result is there.
            record = {"values": values, "results": None, "passed": False}
            notes["network_test"] = record

            def run() -> None:
                try:
                    results = backend.apply_network(network)
                except Exception as error:
                    print("multiwanmon: network test failed: %r" % error, flush=True)
                    results = [("lan", False)]
                record["passed"] = all(ok for _, ok in results)
                record["results"] = results
            threading.Thread(target=run, daemon=True).start()
            self.redirect("/network")
            return

        tested = notes.pop("network_test", None)
        if not (tested and tested["passed"] and tested["values"] == values):
            # Something was changed after the test: the result no longer counts.
            self.page_settings("network", {"_": "err.network.retest"}, values)
            return

        def change(config):
            config["network"] = network
            config["timings"]["targets"] = targets
        self.app.store.update(change)
        self._saved()
        self.redirect("/network")

    # --- WANs ------------------------------------------------------------------------

    def _wan_index(self, text: str) -> int | None:
        return int(text) if text.isdigit() and int(text) < len(self.cfg["wans"]) else None

    def _form_wans(self, errors, values) -> str:
        wans = self.cfg["wans"]
        tests = self.session.notes.get("tests", {})
        editing = self._wan_index(self._param("edit") if self.command == "GET"
                                  else self.field("index") if self.field("action") == "save"
                                  else "")
        if not self.session.authed:
            editing = None
        if values is None:
            values = dict(wans[editing]) if editing is not None else {"label": "", "source_ip": ""}
        out = self._intro("setup.wans.intro")
        if self.cfg["network"] is None:     # the addresses are checked against the network
            return (self.notice("warn", self.tr("wans.need_network"))
                    + '<p class="actions"><a class="btn primary" href="/network">{}</a></p>'
                    .format(esc(self.tr("wans.go_network"))))
        if wans:
            rows = []
            for index, wan in enumerate(wans):
                if index not in tests:
                    cell = '<span class="muted">{}</span>'.format(
                        esc(self.tr("wans.not_tested")))
                else:
                    result, when = tests[index]     # the time shows that a repeat did run
                    answered = [target for target, ok in result if ok]
                    if answered:
                        cell = '<span class="ok">{} {}</span>'.format(TICK, esc(self.tr(
                            "test.ok", time=when, targets=", ".join(answered))))
                    else:
                        cell = '<span class="fail">{} {}</span>'.format(CROSS, esc(self.tr(
                            "test.fail", time=when,
                            targets=", ".join(target for target, _ in result))))
                actions = '{}<input type="hidden" name="index" value="{}">{}</form>'.format(
                    self.form_open("/wans", "inline"), index,
                    self.button("btn.test", "test", "secondary small"))
                if self.session.authed:
                    actions = (
                        '{form}<input type="hidden" name="index" value="{index}">{test} '
                        '<a class="btn secondary small" href="{edit_url}">{edit}</a> {remove}'
                        "</form>").format(
                            form=self.form_open("/wans", "inline"), index=index,
                            test=self.button("btn.test", "test", "secondary small"),
                            edit_url="/wans?edit=%d" % index,
                            edit=esc(self.tr("btn.edit")),
                            remove=self.button("btn.remove", "remove", "danger small"))
                rows.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                    esc(wan["label"]), esc(wan["source_ip"]), cell, actions))
            out += ('<table class="list"><thead><tr><th>{}</th><th>{}</th><th>{}</th>'
                    '<th><span class="hidden">{}</span></th></tr></thead><tbody>{}</tbody>'
                    "</table>").format(
                        esc(self.tr("wans.col.label")), esc(self.tr("wans.col.ip")),
                        esc(self.tr("wans.col.test")), esc(self.tr("wans.col.actions")),
                        "".join(rows))
        if not self.session.authed:
            return out
        if editing is None:
            buttons = self.button("btn.add_wan", "add", "secondary" if wans else "primary")
            head = ""
        else:
            buttons = '{} <a class="btn secondary" href="{}">{}</a>'.format(
                self.button("btn.save", "save"), "/wans",
                esc(self.tr("btn.cancel")))
            head = '<h3>{}</h3><input type="hidden" name="index" value="{}">'.format(
                esc(self.tr("wans.editing", label=wans[editing]["label"])), editing)
        out += (self.form_open("/wans", "form add") + head
                + '<div class="row">'
                + self.text_field("label", "field.label", values["label"],
                                  help_key="help.label", error=errors.get("label", ""),
                                  attrs='maxlength="32" autocomplete="off"')
                + self.text_field("source_ip", "field.source_ip", values["source_ip"],
                                  help_key="help.source_ip", error=errors.get("source_ip", ""),
                                  attrs='inputmode="decimal" autocomplete="off"')
                + "</div>"
                + '<p class="actions">{}</p></form>'.format(buttons))
        return out

    def _save_wans(self) -> None:
        backend = self.app.backend
        wans = self.cfg["wans"]
        action = self.field("action")
        index = self._wan_index(self.field("index"))
        if self.cfg["network"] is None:
            self.redirect("/wans")
            return
        if action == "add" or (action == "save" and index is not None):
            skip = index if action == "save" else None
            values = {"label": self.field("label"), "source_ip": self.field("source_ip")}
            wan, errors = st.check_wan(values["label"], values["source_ip"], self.cfg, skip)
            changed = skip is None or (wan and wan["source_ip"] != wans[skip]["source_ip"])
            if not errors and changed and backend.ip_in_use(wan["source_ip"]):
                errors = {"source_ip": "err.ip.in_use"}
            if errors:
                self.page_settings("wans", errors, values)
                return
            if skip is None:
                self.app.store.update(lambda config: config["wans"].append(wan))
            else:
                self.app.store.update(lambda config: config["wans"].__setitem__(skip, wan))
                self.session.notes.get("tests", {}).pop(skip, None)
        elif action == "test" and index is not None:
            result = backend.test_wan(wans[index], self.cfg["timings"])
            when = datetime.now(zoneinfo.ZoneInfo(self.timezone())).strftime("%H:%M:%S")
            self.session.notes.setdefault("tests", {})[index] = (result, when)
        elif action == "remove" and index is not None:
            self.app.store.update(lambda config: config["wans"].pop(index))
            self.session.notes.pop("tests", None)   # positions changed
        self.redirect("/wans")

    # --- notifications -----------------------------------------------------------------

    def _form_notifications(self, errors, values) -> str:
        stored = self.cfg["email"]
        tested = self.session.notes.get("email_test")       # the last test of this session
        sending = bool(tested) and tested["pending"]
        failed = tested["error"] if tested and not sending else None
        fresh = values is None
        if fresh:
            base = tested["email"] if tested else stored
            values = {name: str(base[name]) for name in EMAIL_FIELDS if name != "to"}
            values["to"] = ", ".join(base["to"])
            values["enabled"] = bool(tested) or stored["enabled"]
            values["has_password"] = bool(base["password"])
            if not base["smtp_host"] and self.lang in st.MAIL_LANGS:
                values["language"] = self.lang      # first visit: follow the UI language
        # Save is unlocked by the code of a test email sent with exactly these settings, or
        # when the settings on screen are the ones already saved. No JavaScript: the fields
        # carry a pattern equal to their value, and the stylesheet locks Save as soon as one
        # stops matching. The server checks again when the form arrives.
        baseline = (fresh or values.get("baseline", False)) and not errors.keys() - {"code"}
        saved = baseline and not tested and bool(stored["smtp_host"])
        waiting = baseline and bool(tested) and not sending and not failed
        state = ""
        if fresh and sending:
            state = self._busy("email.sending")
        elif fresh and failed:
            state = self.notice("error", self.tr("email.test.fail", error=failed))
        elif waiting:
            state = self.notice("ok", self.tr("email.test.ok", to=", ".join(tested["email"]["to"])))
        security = [(code, self.tr("security." + code)) for code in st.SECURITY]
        languages = [(code, i18n.LANG_NAMES[code]) for code in st.MAIL_LANGS]

        def same(value) -> str:
            if not baseline:
                return ""
            exact = "".join(char if char.isascii() and char.isalnum() else "\\u{%x}" % ord(char)
                            for char in value) or ".{0}"
            return ' pattern="{}" data-base'.format(exact)

        def text(name, attrs="", **options):
            if name in DELIVERY:
                attrs += same(values[name])
            return self.text_field(name, "field." + name, values[name],
                                   error=errors.get(name, ""), attrs=attrs, **options)

        def select(name, options):
            field = self.select_field(name, "field." + name, options, values[name],
                                      error=errors.get(name, ""))
            if baseline and name in DELIVERY:
                field = field.replace("<select ", "<select data-base ").replace(
                    " selected", " selected data-tested")
            return field

        def block(key):
            return '<h3>{}</h3><p class="note">{}</p>'.format(
                esc(self.tr("email.%s" % key)), esc(self.tr("email.%s.help" % key)))

        password = MASK if values.get("has_password") else ""
        code = cool = ""
        if waiting:
            # The same test may be sent again only after a while. The stylesheet unlocks the
            # button when the time is up (classes in steps of 5 s); the server checks too.
            left = RESEND_SECONDS - (time.monotonic() - tested["sent_at"])
            if left > 0:
                cool = " cool cool-%d" % min(RESEND_SECONDS, -(-left // 5) * 5)
            code = (block("code")
                    + self.text_field("code", "field.code", error=errors.get("code", ""),
                                      attrs='inputmode="numeric" autocomplete="off" required '
                                            'pattern="[0-9]{6}" maxlength="6" autofocus'))
        # Hidden fields are still sent, and the buttons skip the browser's own validation, so
        # the form can always be saved with the box cleared. Clearing it keeps every stored
        # value, the password included.
        return (self._intro("notifications.intro")
                + '<div class="notify">'
                + self.form_open("/notifications")
                + '<label class="check"><input type="checkbox" name="enabled" value="1"{}>'
                  '<span>{}</span></label>'.format(
                      " checked" if values["enabled"] else "", esc(self.tr("field.email_enabled")))
                + '<div class="email-settings">'
                + block("account")
                + '<div class="row">'
                + text("smtp_host", 'autocomplete="off"')
                + text("smtp_port", 'inputmode="numeric" autocomplete="off"',
                       help_key="help.smtp_port")
                + "</div>"
                + select("security", security)
                + '<div class="row">'
                + text("username", 'autocomplete="off"', help_key="help.username")
                # A password is never sent to the browser: the box shows a stand-in.
                + self.text_field("smtp_password", "field.smtp_password", password,
                                  kind="password", help_key="help.smtp_password",
                                  attrs='autocomplete="new-password"' + same(password))
                + "</div>"
                + text("from", 'autocomplete="off"', help_key="help.from")
                + block("recipients")
                + text("to", 'autocomplete="off"', help_key="help.to")
                + block("message")
                + '<div class="row">'
                + text("subject_prefix", 'maxlength="30" autocomplete="off"')
                + select("language", languages)
                + "</div>" + '<div class="email-settings">' + state + code + "</div></div>"
                + '<p class="actions"><span class="email-settings"><button class="btn {}{}" '
                  'name="action" value="test" formnovalidate{}>{}</button></span> '
                  '<button class="btn {}{}" name="action" value="next" formnovalidate{}>{}'
                  '</button></p><p class="retest email-settings">{}</p></form></div>'.format(
                      "secondary" if saved or waiting else "primary", cool,
                      " disabled" if sending else "",
                      esc(self.tr("btn.resend" if waiting else "btn.send_test")),
                      "primary" if saved or waiting else "secondary",
                      "" if saved or waiting else " locked",
                      " disabled" if sending else "",
                      esc(self.tr("btn.save")), esc(self.tr("err.email.retest"))))

    def _save_notifications(self) -> None:
        """"Send a test email" saves nothing; Save needs the code that the test email carried."""
        notes = self.session.notes
        tested = notes.get("email_test")
        if tested and tested["pending"]:        # a second click while the test is being sent
            self.redirect("/notifications")
            return
        if not self.field("enabled"):
            # Switched off: only the switch is saved; the rest waits as it was.
            notes.pop("email_test", None)
            self.app.store.update(lambda config: config["email"].__setitem__("enabled", False))
            self._saved()
            self.redirect("/notifications")
            return
        stored = self.cfg["email"]
        form = {name: self.raw(name) for name in EMAIL_FIELDS + ("smtp_password",)}
        typed = form["smtp_password"]
        if typed == MASK:       # untouched: the password of the test, or else the stored one
            form["smtp_password"] = tested["email"]["password"] if tested else ""
        email, errors = st.check_email(form, stored)
        # A password typed now is not kept when the form comes back with an error; the
        # stand-in keeps meaning the password of the last test, or the stored one.
        form.update(enabled=True, has_password=typed == MASK)
        del form["smtp_password"]
        if errors:
            self.page_settings("notifications", errors, form)
            return
        if self.field("action") == "test":
            if tested and not tested["error"] and same_delivery(tested["email"], email):
                left = RESEND_SECONDS - (time.monotonic() - tested["sent_at"])
                if left > 0:        # the very same test, too soon
                    self.session.flash["notice"] = (
                        "error", self.tr("err.email.wait", seconds=int(left) + 1))
                    self.redirect("/notifications")
                    return
            # Sending takes seconds: it runs in the background and the page, which says
            # "Sending" meanwhile, reloads until it is done. Nothing is saved.
            record = {"email": email, "code": "%06d" % secrets.randbelow(10 ** 6),
                      "pending": True, "error": None}
            notes["email_test"] = record

            def run() -> None:
                try:
                    mailer.send_test(email, record["code"])
                except (OSError, smtplib.SMTPException) as error:
                    record["error"] = str(error) or type(error).__name__
                except Exception as error:
                    record["error"] = repr(error)
                record["sent_at"] = time.monotonic()
                record["pending"] = False
            threading.Thread(target=run, daemon=True).start()
            self.redirect("/notifications")
            return

        if tested and not tested["error"] and same_delivery(tested["email"], email):
            if not auth.same(self.field("code"), tested["code"]):
                self.page_settings("notifications", {"code": "err.code"},
                                   {**form, "baseline": True})
                return
        elif not same_delivery(email, stored):
            # Something was changed after the test, or there was no test at all.
            self.page_settings("notifications", {"_": "err.email.retest"}, form)
            return
        notes.pop("email_test", None)
        self.app.store.update(lambda config: config.__setitem__("email", email))
        self._saved()
        self.redirect("/notifications")

    # --- timings -----------------------------------------------------------------------

    def _form_timings(self, errors, values) -> str:
        timings = self.cfg["timings"]
        if values is None:
            values = {name: str(timings[name]) for name in st.NUMBERS}
            values["timezone"] = self.timezone()
        now = datetime.now(timezone.utc)
        names = sorted(zoneinfo.available_timezones() | {values["timezone"]})
        zones = []
        for name in names:
            try:
                offset = now.astimezone(zoneinfo.ZoneInfo(name)).strftime("%z")
            except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
                continue
            zones.append((name, "{} (UTC{}:{})".format(name, offset[:3], offset[3:5])))
        fields = "".join(
            self.text_field(name, "field." + name, values[name],
                            help_key="" if name == "ping_timeout" else "help." + name,
                            error=errors.get(name, ""),
                            attrs='inputmode="numeric" autocomplete="off" required')
            for name in st.NUMBERS)
        return (self._intro("setup.timings.intro")
                + self.form_open("/timings")
                + '<div class="grid">' + fields + "</div>"
                + self.select_field("timezone", "field.timezone", zones, values["timezone"],
                                    help_key="help.timezone",
                                    error=errors.get("timezone", ""))
                + '<p class="actions">{}</p></form>'.format(
                    self.button("btn.save")))

    def _save_timings(self) -> None:
        form = {name: self.field(name) for name in TIMING_FIELDS + ("timezone",)}
        timings, errors = st.check_timings(form)
        timezone, zone_errors = st.check_timezone(form["timezone"])
        errors.update(zone_errors)
        if errors:
            self.page_settings("timings", errors, form)
            return
        timings["targets"] = self.cfg["timings"]["targets"]     # set on the Network page
        self.app.store.update(lambda config: config.update(timings=timings, timezone=timezone))
        self._saved()
        self.redirect("/timings")

    # --- demo --------------------------------------------------------------------

    def page_demo(self) -> None:
        backend = self.app.backend
        choice = self._param("s")
        if choice in demo_module.SCENARIOS:
            backend.set_scenario(choice)
            self.redirect("/")
            return
        scenarios = "".join(
            '<li><a href="/demo?s={name}">{text}</a>{mark}</li>'.format(
                name=quote(name),
                text=esc(self.tr("demo." + name)),
                mark=' <span class="tag">{}</span>'.format(esc(self.tr("demo.current")))
                if name == backend.scenario else "")
            for name in demo_module.SCENARIOS)
        hints = "".join("<li>{}</li>".format(esc(self.tr("demo.hint." + name)))
                        for name in ("br0", "in_use", "fail"))
        if self.session.authed:
            sample = self.button("demo.sample", "sample", "secondary")
        else:
            sample = '<span class="muted">{}</span>'.format(esc(self.tr("demo.sample.need")))
        content = render(
            "demo.html",
            intro=esc(self.tr("demo.intro")),
            scenarios_title=esc(self.tr("demo.scenarios")),
            scenarios=scenarios,
            hints_title=esc(self.tr("demo.hints")),
            hints=hints,
            tools_title=esc(self.tr("demo.tools")),
            form=self.form_open("/demo"),
            sample=sample,
            erase=self.button("demo.erase", "erase", "danger"),
        )
        self.send_page("", self.tr("demo.title"), content, bare=self.cfg["auth"] is None)

    def post_demo(self) -> None:
        action = self.field("action")
        if action == "erase":
            self.app.store.reset()
            self.app.sessions.clear()
            self.redirect("/setup")
        elif action == "sample" and self.session.authed:
            self.app.store.update(
                lambda config: config.update(copy.deepcopy(demo_module.SAMPLE)))
            self.redirect("/")
        else:
            self.redirect("/demo")
