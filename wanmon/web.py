"""HTTP server and page rendering. Server-rendered HTML, no JavaScript."""

import copy
import html
import smtplib
import time
import zoneinfo
from datetime import datetime
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, urlsplit

from . import auth, i18n, mailer
from . import demo as demo_module
from . import store as st
from .backend import DOWN, SUSPECT, UP
from .store import SETUP_STEPS

ROOT = Path(__file__).parent
REFRESH_SECONDS = 10
MAX_BODY = 64 * 1024
NAV = (
    ("status", "/"),
    ("wans", "/wans"),
    ("network", "/network"),
    ("email", "/email"),
    ("timings", "/timings"),
    ("account", "/account"),
)
STATIC = {"style.css": "text/css; charset=utf-8"}
CSP = ("default-src 'none'; style-src 'self'; img-src 'self' data:; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
EMAIL_FIELDS = ("smtp_host", "smtp_port", "security", "username", "from", "to",
                "subject_prefix", "language")
SETTINGS = ("wans", "network", "email", "timings")     # pages that reuse the wizard's forms
TIMING_FIELDS = st.NUMBERS + ("targets",)
RESET_COMMAND = "docker exec wanmon python3 -m wanmon --reset-password"
TICK = "\u2713\ufe0e"      # text-style check mark and cross, never the emoji glyphs
CROSS = "\u2717\ufe0e"


class App:
    def __init__(self, store, backend, sessions, demo: bool = False) -> None:
        self.store = store
        self.backend = backend
        self.sessions = sessions
        self.demo = demo


def make_server(host: str, port: int, app: App) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    return ThreadingHTTPServer((host, port), handler)


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def render(name: str, **context) -> str:
    """Fill a template. Every value must already be HTML-safe."""
    text = (ROOT / "templates" / name).read_text(encoding="utf-8")
    return Template(text).substitute(context)


def fmt_time(moment: datetime, now: datetime) -> str:
    if moment.date() == now.date():
        return moment.strftime("%H:%M:%S")
    return moment.strftime("%Y-%m-%d %H:%M")


def advance(config: dict, step: str) -> None:
    config["setup"] = max(config["setup"], SETUP_STEPS.index(step) + 1)


class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "wanmon"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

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
        self.session = None
        self.wizard = self.route == "/setup"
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
        if self.cfg["auth"] is None:
            return None if route == "/setup" else "/setup"
        if not self.session.authed:
            # Once the setup is finished anyone may look at every page and run a manual test;
            # changing things needs the password.
            harmless = self.command == "GET" or (route == "/wans"
                                                 and self.field("action") == "test")
            public = harmless and st.setup_done(self.cfg) and route != "/setup"
            return None if public or route == "/login" else "/login"
        if route == "/login":
            return "/"
        if not st.setup_done(self.cfg):
            return None if route in ("/setup", "/logout") else "/setup"
        if route == "/setup":
            return "/"
        return None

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
                  refresh: bool = False, bare: bool = False) -> None:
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
            user = '<a class="btn quiet logout" href="/login">{}</a>'.format(esc(self.tr("btn.login")))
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
            meta = '<meta http-equiv="refresh" content="{}">'.format(REFRESH_SECONDS)
        body = render(
            "base.html",
            lang=esc(self.lang),
            title=esc(heading) + " · wanmon",
            refresh=meta,
            nav=nav,
            user=user,
            demo=banner,
            heading=esc(heading),
            content=content,
            lang_label=esc(self.tr("lang.label")),
            langs=langs,
        )
        self.send_body(status, "text/html; charset=utf-8", body.encode("utf-8"))

    def page_error(self, status: int) -> None:
        content = '<p class="note">{text}</p><p><a href="/">{back}</a></p>'.format(
            text=esc(self.tr("error.%d.text" % status)), back=esc(self.tr("error.back")))
        self.send_page("", self.tr("error.%d" % status), content, status=status, bare=True)

    # --- form building -----------------------------------------------------------

    def csrf_input(self) -> str:
        return '<input type="hidden" name="csrf" value="{}">'.format(esc(self.session.csrf))

    def form_open(self, action: str, step: str = "", cls: str = "form") -> str:
        hidden = '<input type="hidden" name="step" value="{}">'.format(esc(step)) if step else ""
        return '<form class="{}" method="post" action="{}">{}{}'.format(
            cls, action, self.csrf_input(), hidden)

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
                     error: str = "") -> str:
        control = '<select id="f-{0}" name="{0}">{1}</select>'.format(name, "".join(
            '<option value="{}"{}>{}</option>'.format(
                esc(value), " selected" if value == selected else "", esc(text))
            for value, text in options))
        return self._wrap(name, label_key, control, "", error)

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
                last_check=esc(fmt_time(wan.last_check.astimezone(zone), now)),
            ))

        content = render(
            "status.html",
            worst=esc(worst),
            summary="<br>".join(esc(line) for line in lines),
            cards="".join(cards),
            updated=esc(self.tr("status.updated", time=now.strftime("%H:%M:%S"),
                                seconds=REFRESH_SECONDS)),
        )
        self.send_page("status", self.tr("status.title"), content, refresh=True)

    # --- settings pages (the wizard's forms, one per page) --------------------------

    def page_settings(self, key: str, errors: dict | None = None,
                      values: dict | None = None) -> None:
        errors = errors or {}
        flash = self.session.pop_flash()
        content = self._notices(errors, flash) + getattr(self, "_setup_" + key)(
            errors, values, flash)
        self.send_page(key, self.tr("nav." + key), content)

    def _notices(self, errors: dict, flash: dict) -> str:
        out = self.notice("error", self.tr(errors["_"])) if "_" in errors else ""
        if "notice" in flash:
            out += self.notice(*flash["notice"])
        return out

    def _form(self, step: str, cls: str = "form") -> str:
        return self.form_open("/setup" if self.wizard else "/" + step,
                              step if self.wizard else "", cls)

    def _url(self, step: str, query: str = "") -> str:
        if self.wizard:
            return "/setup?step=" + step + ("&" + query if query else "")
        return "/" + step + ("?" + query if query else "")

    def _show(self, step: str, errors: dict, values: dict | None = None) -> None:
        if self.wizard:
            self.page_setup(errors, values)
        else:
            self.page_settings(step, errors, values)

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
                                   help_key="help.password" if name == "password" else "",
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

    def page_login(self, error: str = "") -> None:
        content = (self.form_open("/login")
                   + self.text_field("password", "field.password", kind="password", error=error,
                                     attrs='autocomplete="current-password" autofocus required')
                   + '<p class="actions">{}</p></form>'.format(self.button("btn.login"))
                   + '<p class="note forgot">{} <code>{}</code></p>'.format(
                       esc(self.tr("login.forgot")), esc(RESET_COMMAND)))
        self.send_page("", self.tr("login.title"), content, bare=True)

    def post_login(self) -> None:
        if auth.verify_password(self.raw("password"), self.cfg["auth"]):
            self._sign_in()
            self.redirect("/")
        else:
            time.sleep(1)
            self.page_login("err.login")

    def post_logout(self) -> None:
        self.app.sessions.drop(self.session.token)
        self.session = self.app.sessions.create()
        self._set_session_cookie()
        self.redirect("/login")

    def set_lang(self) -> None:
        target = self._param("next")
        if not target.startswith("/") or target.startswith("//") or "\\" in target:
            target = "/"
        code = self._param("l")
        if code in i18n.LANGS:
            self.out_headers.append(
                ("Set-Cookie",
                 "lang={}; Path=/; Max-Age=31536000; SameSite=Lax; HttpOnly".format(code)))
        self.redirect(target)

    # --- setup wizard ------------------------------------------------------------

    def _reached(self) -> int:
        return min(self.cfg["setup"], len(SETUP_STEPS) - 1)

    def page_setup(self, errors: dict | None = None, values: dict | None = None) -> None:
        errors = errors or {}
        if self.cfg["auth"] is None and st.setup_done(self.cfg):
            # The password was removed with --reset-password; every other setting was kept.
            self.send_page("", self.tr("reset.title"),
                           self._setup_password(errors, None, {}), bare=True)
            return
        reached = self._reached()
        wanted = self._param("step") or self.field("step")
        index = SETUP_STEPS.index(wanted) if wanted in SETUP_STEPS else reached
        index = min(index, reached)
        step = SETUP_STEPS[index]
        flash = self.session.pop_flash()
        body = getattr(self, "_setup_" + step)(errors, values, flash)

        items = []
        for position, name in enumerate(SETUP_STEPS):
            label = esc(self.tr("setup.step." + name))
            if position == index:
                items.append('<li class="current" aria-current="step">{}</li>'.format(label))
            elif position <= reached:
                items.append('<li class="done"><a href="/setup?step={}">{}</a></li>'.format(
                    name, label))
            else:
                items.append("<li>{}</li>".format(label))
        content = '<ol class="steps" aria-label="{}">{}</ol><h2>{}. {}</h2>{}{}'.format(
            esc(self.tr("setup.steps")), "".join(items), index + 1,
            esc(self.tr("setup.step." + step)), self._notices(errors, flash), body)
        self.send_page("", self.tr("setup.title"), content, bare=True)

    def post_setup(self) -> None:
        step = self.field("step")
        allowed = step in SETUP_STEPS and SETUP_STEPS.index(step) <= self._reached()
        if not allowed or (self.cfg["auth"] is None and step != "password"):
            self.redirect("/setup")
            return
        getattr(self, "_save_" + step)()

    def _intro(self, key: str) -> str:
        return '<p class="intro">{}</p>'.format(esc(self.tr(key)))

    def _continue(self, step: str) -> str:
        return '<p class="actions"><a class="btn primary" href="/setup?step={}">{}</a></p>'.format(
            step, esc(self.tr("btn.continue")))

    # step 1: password

    def _setup_password(self, errors, values, flash) -> str:
        if self.cfg["auth"] is not None:
            return self._intro("setup.password.done") + self._continue("network")
        intro = "reset.intro" if st.setup_done(self.cfg) else "setup.password.intro"
        return (self._intro(intro)
                + self.form_open("/setup", "password")
                + self.text_field("password", "field.password", kind="password",
                                  help_key="help.password", error=errors.get("password", ""),
                                  attrs='autocomplete="new-password" autofocus required')
                + self.text_field("password2", "field.password2", kind="password",
                                  error=errors.get("password2", ""),
                                  attrs='autocomplete="new-password" required')
                + '<p class="actions">{}</p></form>'.format(self.button("btn.set_password")))

    def _save_password(self) -> None:
        if self.cfg["auth"] is not None:
            self.redirect("/setup")
            return
        password = self.raw("password")
        errors = st.check_password(password, self.raw("password2"))
        if errors:
            self.page_setup(errors)
            return
        record = auth.hash_password(password)

        def change(config):
            config["auth"] = record
            advance(config, "password")
        self.app.store.update(change)
        self._sign_in()
        self.redirect("/setup")

    # step 2: network

    def _checks(self, results) -> str:
        items = "".join(
            '<li class="{cls}"><span class="mark" aria-hidden="true">{mark}</span> {text}</li>'
            .format(cls="ok" if passed else "fail", mark=TICK if passed else CROSS,
                    text=esc(self.tr("diag.%s.%s" % (name, "ok" if passed else "fail"))))
            for name, passed in results)
        return '<h3>{}</h3><ul class="checks">{}</ul>'.format(esc(self.tr("diag.title")), items)

    def _setup_network(self, errors, values, flash) -> str:
        network = self.cfg["network"]
        interfaces = self.app.backend.interfaces()
        if values is None:
            first = interfaces[0]["name"] if interfaces else ""
            values = {"parent": network["parent"] if network else first}
        radios = "".join(
            '<label class="radio"><input type="radio" name="parent" value="{name}"{checked}>'
            '<span><strong>{name}</strong> <span class="muted">{subnet} · {gateway}</span>'
            '{wifi}</span></label>'.format(
                name=esc(iface["name"]),
                checked=" checked" if iface["name"] == values["parent"] else "",
                subnet=esc(iface["subnet"]),
                gateway=esc(self.tr("iface.gateway", gateway=iface["gateway"])),
                wifi=' <span class="tag">{}</span>'.format(esc(self.tr("iface.wifi")))
                if iface["wifi"] else "")
            for iface in interfaces)
        parent_error = ""
        if "parent" in errors:
            parent_error = '<p class="error">{}</p>'.format(esc(self.tr(errors["parent"])))
        results = flash.get("diag")
        passed = results is None or all(ok for _, ok in results)
        saved = network is not None and not errors and passed

        out = self._intro("setup.network.intro")
        if saved:
            out += self.notice("ok", self.tr("setup.network.saved", parent=network["parent"]))
        out += (self._form("network")
                + '<fieldset class="field{}"><legend>{}</legend>{}{}</fieldset>'.format(
                    " invalid" if parent_error else "", esc(self.tr("field.parent")),
                    radios, parent_error)
                + '<p class="actions">{}</p></form>'.format(
                    self.button("btn.save_test",
                                cls="secondary" if saved and self.wizard else "primary")))
        if results is None and network is not None and not self.wizard and not errors:
            results = self.app.backend.diagnose()
        if results:
            out += self._checks(results)
        if saved and self.wizard:
            out += self._continue("wans")
        return out

    def _save_network(self) -> None:
        backend = self.app.backend
        values = {"parent": self.field("parent")}
        network, errors = st.check_network(values["parent"], backend.interfaces(),
                                           self.cfg["wans"])
        if errors:
            self._show("network", errors, values)
            return
        results = backend.apply_network(network)
        self.session.flash["diag"] = results
        if not all(ok for _, ok in results):
            self._show("network", {}, values)
            return

        def change(config):
            config["network"] = network
            advance(config, "network")
        self.app.store.update(change)
        self.redirect(self._url("network"))

    # step 3: WANs

    def _wan_index(self, text: str) -> int | None:
        return int(text) if text.isdigit() and int(text) < len(self.cfg["wans"]) else None

    def _setup_wans(self, errors, values, flash) -> str:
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
        if wans:
            rows = []
            for index, wan in enumerate(wans):
                result = tests.get(index)
                if result is None:
                    cell = '<span class="muted">{}</span>'.format(
                        esc(self.tr("wans.not_tested")))
                else:
                    answered = [target for target, ok in result if ok]
                    if answered:
                        cell = '<span class="ok">{} {}</span>'.format(TICK,
                            esc(self.tr("test.ok", targets=", ".join(answered))))
                    else:
                        cell = '<span class="fail">{} {}</span>'.format(CROSS, esc(self.tr(
                            "test.fail", targets=", ".join(target for target, _ in result))))
                actions = '{}<input type="hidden" name="index" value="{}">{}</form>'.format(
                    self._form("wans", cls="inline"), index,
                    self.button("btn.test", "test", "secondary small"))
                if self.session.authed:
                    actions = (
                        '{form}<input type="hidden" name="index" value="{index}">{test} '
                        '<a class="btn secondary small" href="{edit_url}">{edit}</a> {remove}'
                        "</form>").format(
                            form=self._form("wans", cls="inline"), index=index,
                            test=self.button("btn.test", "test", "secondary small"),
                            edit_url=esc(self._url("wans", "edit=%d" % index)),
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
                self.button("btn.save", "save"), esc(self._url("wans")),
                esc(self.tr("btn.cancel")))
            head = '<h3>{}</h3><input type="hidden" name="index" value="{}">'.format(
                esc(self.tr("wans.editing", label=wans[editing]["label"])), editing)
        out += (self._form("wans", cls="form add") + head
                + '<div class="row">'
                + self.text_field("label", "field.label", values["label"],
                                  help_key="help.label", error=errors.get("label", ""),
                                  attrs='maxlength="32" autocomplete="off"')
                + self.text_field("source_ip", "field.source_ip", values["source_ip"],
                                  help_key="help.source_ip", error=errors.get("source_ip", ""),
                                  attrs='inputmode="decimal" autocomplete="off"')
                + "</div>"
                + '<p class="actions">{}</p></form>'.format(buttons))
        if wans and self.wizard and editing is None:
            out += (self._form("wans")
                    + '<p class="actions">{}</p></form>'.format(
                        self.button("btn.continue", "next")))
        return out

    def _save_wans(self) -> None:
        backend = self.app.backend
        wans = self.cfg["wans"]
        action = self.field("action")
        index = self._wan_index(self.field("index"))
        if action == "add" or (action == "save" and index is not None):
            skip = index if action == "save" else None
            values = {"label": self.field("label"), "source_ip": self.field("source_ip")}
            wan, errors = st.check_wan(values["label"], values["source_ip"], self.cfg, skip)
            changed = skip is None or (wan and wan["source_ip"] != wans[skip]["source_ip"])
            if not errors and changed and backend.ip_in_use(wan["source_ip"]):
                errors = {"source_ip": "err.ip.in_use"}
            if errors:
                self._show("wans", errors, values)
                return
            if skip is None:
                self.app.store.update(lambda config: config["wans"].append(wan))
            else:
                self.app.store.update(lambda config: config["wans"].__setitem__(skip, wan))
                self.session.notes.get("tests", {}).pop(skip, None)
        elif action == "test" and index is not None:
            self.session.notes.setdefault("tests", {})[index] = backend.test_wan(
                wans[index], self.cfg["timings"])
        elif action == "remove" and index is not None:
            if len(wans) == 1 and not self.wizard:
                self._show("wans", {"_": "err.wans.last"})
                return
            self.app.store.update(lambda config: config["wans"].pop(index))
            self.session.notes.pop("tests", None)   # positions changed
        elif action == "next" and self.wizard:
            if not wans:
                self.page_setup({"_": "err.wans.none"})
                return
            self.app.store.update(lambda config: advance(config, "wans"))
            self.redirect("/setup?step=email")
            return
        self.redirect(self._url("wans"))

    # step 4: email

    def _setup_email(self, errors, values, flash) -> str:
        email = self.cfg["email"]
        if values is None:
            values = {name: str(email[name]) for name in EMAIL_FIELDS if name != "to"}
            values["to"] = "\n".join(email["to"])
            if not email["smtp_host"] and self.lang in st.MAIL_LANGS:
                values["language"] = self.lang      # first visit: follow the UI language
        out = self._intro("setup.email.intro")
        security = [(code, self.tr("security." + code)) for code in st.SECURITY]
        languages = [(code, i18n.LANG_NAMES[code]) for code in st.MAIL_LANGS]
        password_help = "help.smtp_password.saved" if email["password"] else \
            "help.smtp_password.empty"

        def text(name, **options):
            return self.text_field(name, "field." + name, values[name],
                                   error=errors.get(name, ""), **options)

        out += (self._form("email")
                + '<div class="row">'
                + text("smtp_host", attrs='autocomplete="off" required')
                + text("smtp_port", help_key="help.smtp_port",
                       attrs='inputmode="numeric" autocomplete="off" required')
                + "</div>"
                + self.select_field("security", "field.security", security, values["security"],
                                    error=errors.get("security", ""))
                + '<div class="row">'
                + text("username", help_key="help.username", attrs='autocomplete="off"')
                + self.text_field("smtp_password", "field.smtp_password", kind="password",
                                  help_key=password_help, attrs='autocomplete="new-password"')
                + "</div>"
                + text("from", help_key="help.from", attrs='autocomplete="off"')
                + self.area_field("to", "field.to", values["to"], help_key="help.to",
                                  error=errors.get("to", ""))
                + '<div class="row">'
                + text("subject_prefix", attrs='maxlength="30" autocomplete="off"')
                + self.select_field("language", "field.language", languages, values["language"],
                                    error=errors.get("language", ""))
                + "</div>"
                + '<p class="actions">{} {}</p></form>'.format(
                    self.button("btn.save_continue" if self.wizard else "btn.save", "next"),
                    self.button("btn.save_send_test", "test", "secondary")))
        return out

    def _save_email(self) -> None:
        form = {name: self.raw(name) for name in EMAIL_FIELDS + ("smtp_password",)}
        email, errors = st.check_email(form, self.cfg["email"])
        if errors:
            del form["smtp_password"]
            self._show("email", errors, form)
            return
        self.app.store.update(lambda config: config.__setitem__("email", email))
        if self.field("action") == "test":
            try:
                mailer.send_test(email)
                self.session.flash["notice"] = (
                    "ok", self.tr("email.test.ok", to=", ".join(email["to"])))
            except (OSError, smtplib.SMTPException) as error:
                self.session.flash["notice"] = (
                    "error", self.tr("email.test.fail", error=str(error) or type(error).__name__))
            self.redirect(self._url("email"))
            return
        if not self.wizard:
            self._saved()
            self.redirect("/email")
            return
        self.app.store.update(lambda config: advance(config, "email"))
        self.redirect("/setup?step=timings")

    # step 5: timings

    def _setup_timings(self, errors, values, flash) -> str:
        timings = self.cfg["timings"]
        if values is None:
            values = {name: str(timings[name]) for name in st.NUMBERS}
            values["targets"] = ", ".join(timings["targets"])
            values["timezone"] = self.timezone()
        zones = "".join('<option value="{}">'.format(esc(name))
                        for name in sorted(zoneinfo.available_timezones()))
        fields = "".join(
            self.text_field(name, "field." + name, values[name],
                            help_key="" if name == "ping_timeout" else "help." + name,
                            error=errors.get(name, ""),
                            attrs='inputmode="numeric" autocomplete="off" required')
            for name in st.NUMBERS)
        return (self._intro("setup.timings.intro")
                + self._form("timings")
                + '<div class="grid">' + fields + "</div>"
                + self.text_field("targets", "field.targets", values["targets"],
                                  help_key="help.targets", error=errors.get("targets", ""),
                                  attrs='autocomplete="off" required')
                + self.text_field("timezone", "field.timezone", values["timezone"],
                                  help_key="help.timezone", error=errors.get("timezone", ""),
                                  attrs='list="zones" autocomplete="off" required')
                + '<datalist id="zones">{}</datalist>'.format(zones)
                + '<p class="actions">{}</p></form>'.format(
                    self.button("btn.save_continue" if self.wizard else "btn.save")))

    def _save_timings(self) -> None:
        form = {name: self.field(name) for name in TIMING_FIELDS + ("timezone",)}
        timings, errors = st.check_timings(form)
        timezone, zone_errors = st.check_timezone(form["timezone"])
        errors.update(zone_errors)
        if errors:
            self._show("timings", errors, form)
            return
        if not self.wizard:
            self.app.store.update(
                lambda config: config.update(timings=timings, timezone=timezone))
            self._saved()
            self.redirect("/timings")
            return

        def change(config):
            config.update(timings=timings, timezone=timezone)
            advance(config, "timings")
        self.app.store.update(change)
        self.redirect("/setup?step=enable")

    # step 6: enable

    def _setup_enable(self, errors, values, flash) -> str:
        cfg = self.cfg
        network, timings = cfg["network"], cfg["timings"]
        rows = (
            ("summary.network", "{} · {}".format(network["parent"], network["subnet"])),
            ("summary.wans", ", ".join("{} ({})".format(wan["label"], wan["source_ip"])
                                       for wan in cfg["wans"])),
            ("summary.email", ", ".join(cfg["email"]["to"])),
            ("summary.timings", self.tr("summary.timings.value", interval=timings["interval"],
                                        down_after=timings["down_after"])),
        )
        summary = "".join("<div><dt>{}</dt><dd>{}</dd></div>".format(esc(self.tr(key)), esc(value))
                          for key, value in rows)
        return (self._intro("setup.enable.intro")
                + '<dl class="summary-list">{}</dl>'.format(summary)
                + '<p class="note">{}</p>'.format(esc(self.tr("setup.enable.reminder")))
                + self.form_open("/setup", "enable")
                + '<p class="actions">{}</p></form>'.format(self.button("btn.start")))

    def _save_enable(self) -> None:
        def change(config):
            config["enabled"] = True
            advance(config, "enable")
        self.app.store.update(change)
        self.redirect("/")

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
                        for name in ("wlan0", "br0", "in_use", "fail"))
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
        self.send_page("", self.tr("demo.title"), content,
                       bare=not (self.session.authed and st.setup_done(self.cfg)))

    def post_demo(self) -> None:
        action = self.field("action")
        if action == "erase":
            self.app.store.reset()
            self.app.sessions.clear()
            self.redirect("/setup")
        elif action == "sample" and self.session.authed:
            def change(config):
                config.update(copy.deepcopy(demo_module.SAMPLE))
                config["setup"] = len(SETUP_STEPS)
                config["enabled"] = True
            self.app.store.update(change)
            self.redirect("/")
        else:
            self.redirect("/demo")
