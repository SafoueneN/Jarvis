"""Lecture IMAP (lecture seule, ne marque rien comme lu) et envoi SMTP."""
import email
import html
import imaplib
import re
import smtplib
from email import policy
from email.message import EmailMessage as MimeMessage
from email.utils import parsedate_to_datetime

from sqlmodel import Session, select

from ..config import settings
from ..models import EmailMessage
from .reminders import to_utc_naive


class EmailConfigError(RuntimeError):
    pass


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw))


def _body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        content = part.get_payload(decode=True).decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        content = _html_to_text(content)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", content)).strip()


def fetch_recent(limit: int = 20, folder: str = "INBOX") -> list[dict]:
    if not settings.imap_configured:
        raise EmailConfigError("IMAP non configuré (IMAP_HOST / IMAP_USER / IMAP_PASSWORD dans .env).")
    out = []
    with imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port) as imap:
        imap.login(settings.imap_user, settings.imap_password)
        imap.select(folder, readonly=True)
        _, data = imap.search(None, "ALL")
        for num in reversed(data[0].split()[-limit:]):
            _, msg_data = imap.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(msg_data[0][1], policy=policy.default)
            try:
                received = to_utc_naive(parsedate_to_datetime(msg["date"])) if msg["date"] else None
            except (TypeError, ValueError):
                received = None
            body = _body(msg)
            out.append({
                "message_id": (msg["message-id"] or f"<no-id-{folder}-{num.decode()}>").strip(),
                "sender": str(msg["from"] or ""),
                "subject": str(msg["subject"] or "(sans objet)"),
                "received_at": received,
                "snippet": body[:240].replace("\n", " "),
                "body": body[:8000],
            })
    return out


def sync_inbox(session: Session, limit: int = 20) -> int:
    known = set(session.exec(select(EmailMessage.message_id)).all())
    new = [EmailMessage(**m) for m in fetch_recent(limit) if m["message_id"] not in known]
    session.add_all(new); session.commit()
    return len(new)


def send(to: str, subject: str, body: str) -> None:
    if not settings.smtp_configured:
        raise EmailConfigError("SMTP non configuré (SMTP_HOST / SMTP_USER / SMTP_PASSWORD dans .env).")
    msg = MimeMessage()
    msg["From"] = settings.email_from or settings.smtp_user
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30) as s:
            s.login(settings.smtp_user, settings.smtp_password); s.send_message(msg)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as s:
            s.starttls(); s.login(settings.smtp_user, settings.smtp_password); s.send_message(msg)
