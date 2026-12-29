"""Ways to reach a person outside the app. To add WhatsApp, write a class like EmailChannel and list it."""

import smtplib
import socket
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Protocol

from app.config import get_settings
from app.jobs import PermanentError
from app.models import User

APP_NAME = "GeM Bids"
MOST = 50
TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class Message:
    text: str
    link: str


class Channel(Protocol):
    label: str

    def ready(self) -> bool: ...  # whether it is set up at all
    def reaches(self, user: User) -> bool: ...  # whether this person has an address for it
    def send(self, user: User, messages: list[Message]) -> None: ...  # raises if not accepted
    def explain(self, error: Exception) -> str: ...  # plain words for the settings page


class EmailChannel:
    label = "Email"

    def ready(self) -> bool:
        s = get_settings()
        return bool(s.smtp_host and s.email_from)

    def reaches(self, user: User) -> bool:
        # Demo logins use example.com, where no mailbox exists.
        return not user.email.endswith(("@example.com", "@example.org", "@example.net"))

    def compose(self, user: User, messages: list[Message]) -> EmailMessage:
        s = get_settings()
        mail = EmailMessage()
        # Tender titles come from outside. Line breaks are removed, so they cannot add mail headers.
        first = " ".join(messages[0].text.split())
        mail["Subject"] = (
            first if len(first) <= 120 else first[:119] + "…"
        ) if len(messages) == 1 else f"{len(messages)} alerts from {APP_NAME}"  # fmt: skip
        mail["From"] = formataddr((APP_NAME, s.email_from))
        mail["To"] = user.email
        mail["Date"] = formatdate()
        mail["Message-ID"] = make_msgid(domain=s.email_from.rpartition("@")[2] or "localhost")
        mail["Auto-Submitted"] = "auto-generated"
        body = [f"Hello {user.name},", ""]
        for message in messages[:MOST]:
            body += [message.text, message.link, ""]
        if len(messages) > MOST:
            body += [f"And {len(messages) - MOST} more in the app: {s.app_url}", ""]
        body += ["--", f"To choose which emails you get, open {s.app_url.rstrip('/')}/alerts"]
        mail.set_content("\n".join(body))
        return mail

    def send(self, user: User, messages: list[Message]) -> None:
        s = get_settings()
        mail = self.compose(user, messages)
        secure = ssl.create_default_context()
        me = socket.gethostname()  # given, because the library's own lookup can hang on slow DNS
        server: smtplib.SMTP
        if s.smtp_security == "ssl":
            server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, me, timeout=TIMEOUT_SECONDS, context=secure)
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, me, timeout=TIMEOUT_SECONDS)
        with server:
            if s.smtp_security == "starttls":
                server.starttls(context=secure)
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password)
            try:
                server.send_message(mail)
            except smtplib.SMTPRecipientsRefused as exc:
                codes = [code for code, _ in exc.recipients.values()]
                if all(code >= 500 for code in codes):
                    raise PermanentError("The mail server refused this address.") from None
                raise

    def explain(self, error: Exception) -> str:
        if isinstance(error, PermanentError):
            return str(error)
        if isinstance(error, smtplib.SMTPAuthenticationError):
            return "The mail server refused the user name or password (SMTP_USERNAME, SMTP_PASSWORD)."
        if isinstance(error, ssl.SSLError | smtplib.SMTPNotSupportedError):
            return "A secure connection was not possible. Check SMTP_PORT and SMTP_SECURITY."
        if isinstance(error, smtplib.SMTPSenderRefused):
            return "The mail server does not let us send from EMAIL_FROM."
        # Every SMTP error is also an OSError, so the network ones are what is left without them.
        lost = isinstance(error, smtplib.SMTPServerDisconnected)
        if lost or (isinstance(error, OSError) and not isinstance(error, smtplib.SMTPException)):
            return "The mail server could not be reached. Check SMTP_HOST and SMTP_PORT."
        return "The mail server did not accept the message."


CHANNELS: dict[str, Channel] = {"email": EmailChannel()}
