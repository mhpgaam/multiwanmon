"""Email: building the DOWN and UP messages, sending with smtplib, retrying what failed."""

import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import i18n

TIMEOUT = 15
RETRY = 30      # seconds between attempts while messages are waiting


def send(email: dict, subject: str, body: str) -> None:
    """Send one message; raises OSError or smtplib.SMTPException on failure."""
    message = EmailMessage()
    message["From"] = email["from"] or email["username"]
    message["To"] = ", ".join(email["to"])
    message["Subject"] = (email["subject_prefix"] + " " + subject).strip()
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid()
    message.set_content(body)

    context = ssl.create_default_context()
    if email["security"] == "ssl":
        server = smtplib.SMTP_SSL(email["smtp_host"], email["smtp_port"],
                                  timeout=TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(email["smtp_host"], email["smtp_port"], timeout=TIMEOUT)
    with server:
        if email["security"] == "starttls":
            server.starttls(context=context)
        if email["username"]:
            server.login(email["username"], email["password"])
        server.send_message(message)


def send_test(email: dict, code: str) -> None:
    """The test message carries a code; typing it in the UI proves that the email arrived."""
    lang = email["language"]
    send(email, i18n.t(lang, "mail.test.subject", code=code),
         i18n.t(lang, "mail.test.body", code=code) + "\n")


def alert(event, status, lang: str, zone) -> tuple[str, str]:
    """Subject and body of the message for one DOWN or UP event, with the real times."""
    started = event.started.astimezone(zone)
    moment = (event.ended or event.started).astimezone(zone)
    # An outage that crosses midnight shows the dates as well.
    full = "%Y-%m-%d %H:%M:%S" if started.date() != moment.date() else "%H:%M:%S"
    values = {
        "label": event.label,
        "short": moment.strftime("%H:%M"),
        "started": started.strftime(full),
        "ended": moment.strftime(full),
    }
    if event.ended:
        values["dur"] = i18n.duration((event.ended - event.started).total_seconds())
    now = " \u00b7 ".join("{} {}".format(wan.label, wan.state.upper()) for wan in status)
    key = "mail.%s." % event.kind
    return (i18n.t(lang, key + "subject", **values),
            i18n.t(lang, key + "body", **values) + "\n" + i18n.t(lang, "mail.now", now=now)
            + "\n")


class Outbox:
    """Messages waiting to be sent, kept in memory and sent in order.

    When sending fails (for example because every link is down) the messages stay here and
    are tried again every RETRY seconds. The SMTP settings are read at each attempt, so a
    correction made in the UI takes effect; switching the emails off drops what is waiting.
    """

    def __init__(self, store, send=send) -> None:
        self.store = store
        self.send = send
        self._queue = []        # (subject, body)
        self._error = ""        # why the last attempt failed
        self._lock = threading.Lock()
        self._wake = threading.Event()

    def add(self, subject: str, body: str) -> None:
        with self._lock:
            self._queue.append((subject, body))
        self._wake.set()

    def pending(self) -> tuple[int, str]:
        with self._lock:
            return len(self._queue), self._error

    def flush(self) -> None:
        """Send what is waiting, oldest first; stops at the first failure."""
        while True:
            with self._lock:
                if not self._queue:
                    self._error = ""
                    return
                subject, body = self._queue[0]
            email = self.store.get()["email"]
            if not email["enabled"]:
                with self._lock:
                    self._queue.clear()
                    self._error = ""
                return
            try:
                self.send(email, subject, body)
            except (OSError, smtplib.SMTPException) as error:
                text = str(error) or type(error).__name__
                with self._lock:
                    changed, self._error = text != self._error, text
                if changed:     # the same problem is logged once, not at every attempt
                    print("multiwanmon: email not sent, will retry: " + text, flush=True)
                return
            with self._lock:
                self._queue.pop(0)
            print("multiwanmon: email sent: " + subject, flush=True)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self._wake.wait(RETRY)
            self._wake.clear()
            if stop.is_set():
                break
            try:
                self.flush()
            except Exception as error:      # the sender must survive anything; try again
                print("multiwanmon: email error: %r" % error, flush=True)
