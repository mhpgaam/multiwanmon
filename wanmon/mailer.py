"""Sending email with smtplib. At this stage only the test message exists."""

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import i18n

TIMEOUT = 15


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


def send_test(email: dict) -> None:
    lang = email["language"]
    send(email, i18n.t(lang, "mail.test.subject"), i18n.t(lang, "mail.test.body") + "\n")
