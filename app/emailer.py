"""Send a submission by email with the generated file (and optional FITS data) attached.

Set up in the app's Settings (password kept in the OS keychain), or through
environment variables, which take priority:

    SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD,
    SMTP_FROM (defaults to SMTP_USER), SMTP_TLS ("starttls" | "ssl" | "none")

The submitter's own address is set as Reply-To and copied (Cc), so the agency
replies to the person who made the finding, not to the server's mailbox.
"""
from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
MAX_ATTACH_BYTES = 20 * 1024 * 1024  # most mail servers reject much more


class EmailNotConfigured(RuntimeError):
    pass


class EmailFailed(RuntimeError):
    pass


from . import settings


def configured() -> bool:
    return bool(settings.smtp_config()["host"])


def valid_address(addr: str) -> bool:
    return bool(EMAIL_RE.match(addr.strip()))


def build_message(*, to: list[str], reply_to: str, sender_name: str, subject: str, body: str,
                  attachments: list[tuple[str, bytes, str]], cc_self: bool = True) -> EmailMessage:
    cfg = settings.smtp_config()
    from_addr = cfg["from"] or cfg["user"] or "astro-assistant@localhost"
    msg = EmailMessage()
    msg["From"] = formataddr((f"{sender_name} via Astro Research Assistant", from_addr))
    msg["To"] = ", ".join(to)
    if cc_self and reply_to not in to:
        msg["Cc"] = reply_to
    msg["Reply-To"] = formataddr((sender_name, reply_to))
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=from_addr.split("@")[-1])
    msg.set_content(body)
    total = 0
    for name, data, mime in attachments:
        total += len(data)
        if total > MAX_ATTACH_BYTES:
            raise EmailFailed("Attachments exceed 20 MB; share large FITS files by link instead.")
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)
    return msg


def send(msg: EmailMessage) -> None:
    cfg = settings.smtp_config()
    host, port, mode = cfg["host"], cfg["port"], cfg["tls"]
    user, password = cfg["user"], cfg["password"]
    if not host:
        raise EmailNotConfigured("Email isn't set up yet. Add your mail server in Settings.")
    ctx = ssl.create_default_context()
    try:
        if mode == "ssl":
            server = smtplib.SMTP_SSL(host, port, context=ctx, timeout=30)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            if mode == "starttls":
                server.starttls(context=ctx)
        with server:
            if user and password:
                server.login(user, password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise EmailFailed(f"Mail server refused the message: {exc}") from exc
