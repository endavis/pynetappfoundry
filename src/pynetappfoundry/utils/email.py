"""Email utility functions."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

_file_name = Path(__file__).name


def send_email(
    config: Config,
    subject: str = "",
    body: str = "",
    body_type: str = "plain",
    mailto: str | None = None,
    mailfrom: str | None = None,
    high_priority: bool = False,
    raise_on_error: bool = False,
) -> None:
    """Send an email using SMTP settings from config.

    Args:
        config: Configuration object with SMTP settings.
        subject: Email subject.
        body: Email body content.
        body_type: MIME type of body ('plain' or 'html').
        mailto: Recipient email address.
        mailfrom: Sender email address.
        high_priority: If True, mark email as high priority.
        raise_on_error: If True, re-raise a failed send instead of only logging it.
    """
    # Email configuration
    smtp_settings = config.get_smtp_settings()
    smtp_server = smtp_settings.server
    smtp_port = smtp_settings.port
    smtp_user = smtp_settings.user
    smtp_password = smtp_settings.password.get_secret_value()
    use_auth = str(smtp_settings.auth).strip().lower() in {"true", "1", "yes", "on"}
    tls_mode = smtp_settings.tls
    timeout = smtp_settings.timeout

    if not mailto:
        logging.error(f"{_file_name} : No To Email address specified")
        return
    if not mailfrom:
        logging.error(f"{_file_name} : No From Email address specified")
        return

    # Create the email message
    msg = MIMEMultipart()
    msg["From"] = mailfrom
    msg["To"] = mailto
    msg["Subject"] = subject
    if high_priority:
        msg["X-Priority"] = "1"  # High priority
        msg["X-MSMail-Priority"] = "High"  # High priority for MS Outlook
    msg.attach(MIMEText(body, body_type))

    # Send the email
    try:
        if tls_mode == "none" and (use_auth or smtp_password):
            raise ValueError(
                "Refusing to send SMTP credentials without TLS; set tls to 'starttls' or 'ssl'"
            )
        context = ssl.create_default_context()
        if tls_mode == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                smtp_server, smtp_port, timeout=timeout, context=context
            )
        else:
            server = smtplib.SMTP(smtp_server, smtp_port, timeout=timeout)
            if tls_mode == "starttls":
                server.starttls(context=context)
        if use_auth:
            server.login(smtp_user, smtp_password)
        server.sendmail(mailfrom, mailto, msg.as_string())
        server.quit()
    except Exception as e:
        logging.error(f"{_file_name} : Failed to send email: {smtp_server} {e}")
        if raise_on_error:
            raise
