"""Mail configuration, secrets and outgoing mail, split out of messaging.py."""

from __future__ import annotations

import base64
from email.message import EmailMessage
import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from .mail_fetch import MailError
from .mail_schemas import InboxSettingsInput

logger = logging.getLogger(__name__)


def _cipher(m):
    key = base64.urlsafe_b64encode(hashlib.sha256(m.SECRET_KEY.encode()).digest())
    return Fernet(key)


def _load_inbox(m, community):
    config = InboxSettingsInput(**community.data.get("mailbox", {}))
    encrypted = community.data.get("mailbox_password_encrypted", "")
    if not encrypted:
        return config, ""
    try:
        password = _cipher(m).decrypt(encrypted.encode()).decode()
    except (InvalidToken, ValueError, TypeError) as error:
        raise MailError("Das gespeicherte Postfachpasswort kann nicht entschlüsselt werden. Bitte erneut speichern.") from error
    return config, password


def _mail_config(m, db, reveal_secrets=False):
    stored = m.read_setting(db, "mail_config", {})
    security = os.getenv("SMTP_TLS", "starttls")
    security = security if security in {"starttls", "ssl"} else "starttls"
    try:
        port = int(os.getenv("SMTP_PORT", "465" if security == "ssl" else "587"))
    except ValueError:
        port = 465 if security == "ssl" else 587
    config = {
        "provider": m.read_setting(db, "mail_provider", os.getenv("MAIL_PROVIDER", "smtp")),
        "sender": os.getenv("MAIL_FROM", ""),
        "smtp_host": os.getenv("SMTP_HOST", ""),
        "smtp_port": port,
        "smtp_security": security,
        "smtp_username": os.getenv("SMTP_USER", ""),
        "graph_tenant_id": os.getenv("GRAPH_TENANT_ID", ""),
        "graph_client_id": os.getenv("GRAPH_CLIENT_ID", ""),
    }
    config.update({key: value for key, value in stored.items()
                   if key in {"sender", "smtp_host", "smtp_port", "smtp_security", "smtp_username",
                              "graph_tenant_id", "graph_client_id"}})
    config["provider"] = m.read_setting(db, "mail_provider", stored.get("provider", config["provider"]))
    smtp_encrypted = stored.get("smtp_password_encrypted", "")
    graph_encrypted = stored.get("graph_client_secret_encrypted", "")
    config["smtp_password_configured"] = bool(smtp_encrypted or os.getenv("SMTP_PASSWORD"))
    config["graph_client_secret_configured"] = bool(graph_encrypted or os.getenv("GRAPH_CLIENT_SECRET"))
    if reveal_secrets:
        for key, encrypted, environment_key in (
            ("smtp_password", smtp_encrypted, "SMTP_PASSWORD"),
            ("graph_client_secret", graph_encrypted, "GRAPH_CLIENT_SECRET"),
        ):
            if encrypted:
                try:
                    config[key] = _cipher(m).decrypt(encrypted.encode()).decode()
                except (InvalidToken, ValueError, TypeError) as error:
                    raise HTTPException(503, "Gespeicherte E-Mail-Zugangsdaten können nicht entschlüsselt werden. Einstellungen erneut speichern; SECRET_KEY prüfen.") from error
            else:
                config[key] = os.getenv(environment_key, "")
    return config


def provider_status(m):
    with m.SessionLocal() as db:
        config = _mail_config(m, db)
    provider = config["provider"]
    sender = config["sender"]
    smtp = all((sender, config["smtp_host"], config["smtp_username"], config["smtp_password_configured"]))
    graph = all((sender, config["graph_tenant_id"], config["graph_client_id"], config["graph_client_secret_configured"]))
    return {"provider": provider, "sender": sender, "smtp_configured": smtp, "graph_configured": graph,
            "configured": smtp if provider == "smtp" else graph,
            "reminder_hour_utc": 6}


def send_mail(m, recipient, subject, text):
    config = provider_status(m)
    if not config["configured"]:
        raise MailError("Der gewählte Mailversand ist nicht vollständig konfiguriert.")
    try:
        with m.SessionLocal() as db:
            credentials = _mail_config(m, db, reveal_secrets=True)
        credentials["provider"] = config["provider"]
        if config["provider"] == "smtp":
            mode = credentials["smtp_security"]
            if mode not in ("starttls", "ssl"):
                raise MailError("SMTP_TLS muss starttls oder ssl sein; unverschlüsselter Versand ist nicht erlaubt.")
            message = EmailMessage()
            message["From"] = credentials["sender"]
            message["To"] = recipient
            message["Subject"] = subject
            message.set_content(text)
            port = int(credentials["smtp_port"])
            connection = smtplib.SMTP_SSL if mode == "ssl" else smtplib.SMTP
            kwargs = {"timeout": 20}
            if mode == "ssl":
                kwargs["context"] = ssl.create_default_context()
            with connection(credentials["smtp_host"], port, **kwargs) as smtp:
                if mode == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                smtp.login(credentials["smtp_username"], credentials["smtp_password"])
                refused = smtp.send_message(message)
                if refused:
                    raise MailError("Der Mailserver hat den Empfänger abgewiesen.")
        else:
            tenant = credentials["graph_tenant_id"]
            if not re.fullmatch(r"[a-fA-F0-9-]{36}", tenant):
                raise MailError("GRAPH_TENANT_ID muss eine Tenant-UUID sein.")
            data = urlencode({"client_id": credentials["graph_client_id"],
                              "client_secret": credentials["graph_client_secret"],
                              "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}).encode()
            with urlopen(Request(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data=data), timeout=20) as response:
                access = json.load(response)["access_token"]
            from urllib.parse import quote
            payload = {"message": {"subject": subject, "body": {"contentType": "Text", "content": text},
                                   "toRecipients": [{"emailAddress": {"address": recipient}}]}, "saveToSentItems": True}
            request = Request(f"https://graph.microsoft.com/v1.0/users/{quote(config['sender'], safe='')}/sendMail",
                              data=json.dumps(payload).encode(), headers={"Authorization": f"Bearer {access}",
                                                                         "Content-Type": "application/json"})
            with urlopen(request, timeout=20) as response:
                if response.status != 202:
                    raise MailError("Microsoft Graph hat die E-Mail nicht angenommen.")
    except (OSError, ValueError, KeyError, smtplib.SMTPException, HTTPError, URLError) as error:
        logger.warning("Mailversand fehlgeschlagen (%s)", type(error).__name__)
        raise MailError("Mailversand fehlgeschlagen. Provider, TLS, Zugang und Empfänger prüfen; Zustellung gegebenenfalls unklar.") from error
