"""Explicitly configured mail delivery and WEG-scoped reminder jobs."""

import asyncio
import base64
import binascii
from collections import Counter
import imaplib
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import json
import logging
import os
import poplib
from pathlib import Path
import re
import smtplib
import ssl
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator, model_validator
from sqlalchemy import DateTime, ForeignKey, JSON, String, Text, UniqueConstraint, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from .document_limits import MAX_DOCUMENT_BYTES
from .meter_alerts import alerts_only, evaluate_community

logger = logging.getLogger(__name__)

# MIME base64 uses up to 76 characters per line, plus CRLF; allow room for headers and body.
_MAX_ENCODED_DOCUMENT_BYTES = 4 * ((MAX_DOCUMENT_BYTES + 2) // 3)
MAX_MAIL_BYTES = _MAX_ENCODED_DOCUMENT_BYTES + 2 * ((_MAX_ENCODED_DOCUMENT_BYTES + 75) // 76) + 2 * 1024 * 1024


class MailError(Exception):
    pass


def _mail_size_error():
    return MailError(f"Eine E-Mail überschreitet das Importlimit von {MAX_MAIL_BYTES:,} Bytes.".replace(",", "."))


class GroupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    user_ids: list[int] = Field(default_factory=list, max_length=500)


class ReminderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    lead_days: int = Field(default=7, ge=0, le=365)
    user_ids: list[int] = Field(default_factory=list, max_length=500)
    group_ids: list[int] = Field(default_factory=list, max_length=100)


class ProviderInput(BaseModel):
    provider: str = Field(pattern="^(smtp|graph)$")


class MailSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: str = Field(pattern="^(smtp|graph)$")
    sender: str = Field(default="", max_length=255)
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: str = Field(default="starttls", pattern="^(starttls|ssl)$")
    smtp_username: str = Field(default="", max_length=255)
    smtp_password: str = Field(default="", max_length=4000)
    graph_tenant_id: str = Field(default="", max_length=253)
    graph_client_id: str = Field(default="", max_length=253)
    graph_client_secret: str = Field(default="", max_length=4000)

    @field_validator("sender")
    @classmethod
    def validate_sender(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value


class InboxSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: bool = False
    protocol: str = Field(default="graph", pattern="^(graph|imap|pop3)$")
    mailbox: str = Field(default="", max_length=255)
    host: str = Field(default="", max_length=253)
    port: int = Field(default=993, ge=1, le=65535)
    security: str = Field(default="ssl", pattern="^(ssl|starttls)$")
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=4000)
    folder: str = Field(default="Inbox", min_length=1, max_length=120)
    subject_pattern: str = Field(default=r"\b(?P<number>[A-Z]{1,6}-\d{1,8})\b", max_length=200)
    poll_interval_minutes: int = Field(default=5, ge=1, le=60)
    auto_create_unknown: bool = False
    default_category: str = Field(default="Allgemein", min_length=1, max_length=100)
    default_priority: str = Field(default="Mittel", min_length=1, max_length=20)
    default_assignee: str = Field(default="", max_length=120)

    @model_validator(mode="before")
    @classmethod
    def set_default_port(cls, values):
        if isinstance(values, dict) and "port" not in values:
            values = {**values, "port": 995 if values.get("protocol") == "pop3" else 993}
        return values

    @field_validator("mailbox")
    @classmethod
    def validate_mailbox(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value

    @field_validator("subject_pattern")
    @classmethod
    def validate_subject_pattern(cls, value):
        try:
            pattern = re.compile(value, re.IGNORECASE)
        except re.error as error:
            raise ValueError("Ungültiger Betreff-Ausdruck.") from error
        if "number" not in pattern.groupindex:
            raise ValueError("Der Betreff-Ausdruck muss eine benannte Gruppe (?P<number>...) enthalten.")
        return value


class MailImportAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    work_item_id: int = Field(gt=0)


class MailBodyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    body: str = Field(max_length=100000)
    expected_body: str = Field(max_length=100000)

    @field_validator("body")
    @classmethod
    def reject_mail_separator(cls, value):
        if re.search(r"\r?\n\r?\n--- E-Mail [^\r\n]* ---\r?\nBetreff: [^\r\n]*\r?\nAbsender: [^\r\n]*\r?\n", value):
            raise ValueError("Der E-Mail-Text enthält eine interne E-Mail-Trennmarkierung.")
        return value


def protected_mail_sections(description):
    marker = re.compile(r"\r?\n\r?\n--- E-Mail [^\r\n]* ---\r?\nBetreff: [^\r\n]*\r?\nAbsender: [^\r\n]*\r?\n")
    match = marker.search(description)
    return description[match.start():] if match else ""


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


class _TextFromHtml(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, _attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in {"br", "p", "div", "li"} and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        elif tag in {"p", "div", "li"} and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _plain_body(body):
    if not isinstance(body, dict):
        return ""
    content = body.get("content", "")
    if not isinstance(content, str):
        return ""
    if str(body.get("contentType", "")).lower() == "html":
        parser = _TextFromHtml()
        parser.feed(content)
        content = "".join(parser.parts)
    return re.sub(r"\n{3,}", "\n\n", content).strip()[:100000]


def _address(value):
    if not isinstance(value, dict):
        return "", ""
    address = value.get("emailAddress", {})
    if not isinstance(address, dict):
        return "", ""
    return str(address.get("name", ""))[:255], str(address.get("address", ""))[:255]


def _format_original_sender(value):
    value = str(value).replace("\u00a0", " ").strip()
    name, address = parseaddr(value)
    if not re.fullmatch(r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}", address, re.IGNORECASE):
        match = re.search(r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,}", value, re.IGNORECASE)
        if not match:
            return ""
        address = match.group(0)
        name = value[:match.start()]
        name = re.sub(r"(?i)mailto:\s*$", "", name)
        name = name.strip().rstrip("<[").strip().strip("\"'")
    if not name:
        return address
    escaped_name = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped_name}" <{address}>'


def _original_sender(body, reply_to=""):
    for line in body.splitlines():
        match = re.match(r"^[ \t\u00a0]*(?:from|von)\s*:?\s*(.+?)\s*$", line, re.IGNORECASE)
        if not match:
            continue
        sender = _format_original_sender(match.group(1))
        if sender:
            return sender[:255]
    return _format_original_sender(reply_to)[:255]


def _parse_mail_message(raw, identifier):
    if len(raw) > MAX_MAIL_BYTES:
        raise _mail_size_error()
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    from_name, from_address = parseaddr(str(parsed.get("From", "")))
    sender_name, sender_address = parseaddr(str(parsed.get("Sender", "")))
    reply_to = str(parsed.get("Reply-To", ""))
    attachments = []
    plain_body = ""
    html_body = ""
    for part in parsed.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disposition = part.get_content_disposition()
        payload = part.get_payload(decode=True) or b""
        if filename or disposition == "attachment":
            if filename and disposition != "inline":
                attachments.append({
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": str(filename).replace("\\", "/").rsplit("/", 1)[-1],
                    "contentType": part.get_content_type(),
                    "size": len(payload),
                    "isInline": False,
                    "contentBytes": base64.b64encode(payload).decode("ascii"),
                })
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeDecodeError):
            charset = part.get_content_charset() or "utf-8"
            content = payload.decode(charset, errors="replace")
        if not isinstance(content, str):
            continue
        if part.get_content_type() == "text/plain" and not plain_body:
            plain_body = content
        elif part.get_content_type() == "text/html" and not html_body:
            html_body = content

    date_header = parsed.get("Date")
    received_at = None
    if date_header:
        try:
            received_at = parsedate_to_datetime(str(date_header))
            if received_at.tzinfo is None:
                received_at = received_at.replace(tzinfo=timezone.utc)
            received_at = received_at.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass
    body = plain_body or html_body
    message_id = str(parsed.get("Message-ID") or "")
    if not message_id:
        message_id = "sha256:" + hashlib.sha256(raw).hexdigest()
    return {
        "id": identifier,
        "internetMessageId": message_id,
        "subject": str(parsed.get("Subject") or ""),
        "from": {"emailAddress": {"name": from_name, "address": from_address}},
        "sender": {"emailAddress": {
            "name": sender_name or from_name, "address": sender_address or from_address,
        }},
        "replyTo": [{"emailAddress": {
            "name": parseaddr(reply_to)[0], "address": parseaddr(reply_to)[1],
        }}] if reply_to else [],
        "receivedDateTime": received_at.isoformat() if received_at else "",
        "body": {"contentType": "html" if not plain_body and html_body else "text", "content": body},
        "hasAttachments": bool(attachments),
        "_attachments": attachments,
    }


def _imap_connect(config, password):
    context = ssl.create_default_context()
    if config.security == "ssl":
        return imaplib.IMAP4_SSL(config.host, config.port, ssl_context=context, timeout=20)
    connection = imaplib.IMAP4(config.host, config.port, timeout=20)
    connection.starttls(ssl_context=context)
    return connection


def _imap_messages(config, password, since):
    connection = None
    try:
        connection = _imap_connect(config, password)
        if connection.login(config.username, password)[0] != "OK":
            raise MailError("IMAP-Anmeldung fehlgeschlagen.")
        if connection.select(config.folder, readonly=True)[0] != "OK":
            raise MailError(f"IMAP-Ordner „{config.folder}“ konnte nicht geöffnet werden.")
        status, response = connection.uid("search", None, "SINCE", since.strftime("%d-%b-%Y"))
        if status != "OK":
            raise MailError("IMAP-Postfach konnte nicht durchsucht werden.")
        identifiers = response[0].split() if response and response[0] else []
        for uid in identifiers[-250:]:
            status, size_data = connection.uid("fetch", uid, "(RFC822.SIZE)")
            size_match = re.search(rb"RFC822\.SIZE\s+(\d+)", b" ".join(
                item for item in size_data if isinstance(item, bytes)
            ))
            if status != "OK":
                continue
            if size_match and int(size_match.group(1)) > MAX_MAIL_BYTES:
                raise _mail_size_error()
            status, response = connection.uid("fetch", uid, "(UID BODY.PEEK[])")
            raw = next((item[1] for item in response if isinstance(item, tuple)
                        and len(item) > 1 and isinstance(item[1], bytes)), None)
            if status != "OK" or raw is None:
                raise MailError("Eine Nachricht konnte nicht über IMAP abgerufen werden.")
            yield _parse_mail_message(raw, f"imap:{uid.decode('ascii', errors='replace')}")
    except MailError:
        raise
    except (OSError, imaplib.IMAP4.error, ValueError) as error:
        raise MailError("IMAP-Verbindung oder -Abruf fehlgeschlagen. Server, TLS und Zugang prüfen.") from error
    finally:
        if connection is not None:
            try:
                connection.logout()
            except (OSError, imaplib.IMAP4.error):
                pass


def _pop3_connect(config, password):
    context = ssl.create_default_context()
    if config.security == "ssl":
        return poplib.POP3_SSL(config.host, config.port, timeout=20, context=context)
    connection = poplib.POP3(config.host, config.port, timeout=20)
    connection.stls(context=context)
    return connection


def _pop3_messages(config, password, since):
    connection = None
    try:
        connection = _pop3_connect(config, password)
        connection.user(config.username)
        connection.pass_(password)
        _, list_lines, _ = connection.list()
        sizes = {}
        for line in list_lines:
            values = line.split()
            if len(values) == 2:
                try:
                    sizes[int(values[0])] = int(values[1])
                except ValueError:
                    continue
        try:
            _, uidl_lines, _ = connection.uidl()
            identifiers = []
            for line in uidl_lines:
                values = line.split(maxsplit=1)
                if len(values) == 2:
                    try:
                        identifiers.append((int(values[0]), values[1].decode("ascii", errors="replace")))
                    except ValueError:
                        continue
        except poplib.error_proto:
            identifiers = [(number, f"num:{number}") for number in sizes]
        for number, uid in identifiers[-250:]:
            if sizes.get(number, 0) > MAX_MAIL_BYTES:
                raise _mail_size_error()
            _, lines, _ = connection.retr(number)
            yield _parse_mail_message(b"\r\n".join(lines) + b"\r\n", f"pop3:{uid}")
    except MailError:
        raise
    except (OSError, poplib.error_proto, ValueError) as error:
        raise MailError("POP3-Verbindung oder -Abruf fehlgeschlagen. Server, TLS und Zugang prüfen.") from error
    finally:
        if connection is not None:
            try:
                connection.quit()
            except (OSError, poplib.error_proto):
                pass


def _fetch_protocol_message(config, password, identifier):
    protocol, separator, uid = identifier.partition(":")
    if not separator or not uid:
        raise MailError("Die gespeicherte Nachrichtenkennung ist ungültig.")
    if protocol == "imap":
        connection = None
        try:
            connection = _imap_connect(config, password)
            connection.login(config.username, password)
            if connection.select(config.folder, readonly=True)[0] != "OK":
                raise MailError(f"IMAP-Ordner „{config.folder}“ konnte nicht geöffnet werden.")
            status, response = connection.uid("fetch", uid.encode("ascii"), "(UID BODY.PEEK[])")
            raw = next((item[1] for item in response if isinstance(item, tuple)
                        and len(item) > 1 and isinstance(item[1], bytes)), None)
            if status != "OK" or raw is None:
                raise MailError("Die E-Mail ist im IMAP-Postfach nicht mehr verfügbar.")
            return _parse_mail_message(raw, identifier)
        except MailError:
            raise
        except (OSError, imaplib.IMAP4.error, ValueError) as error:
            raise MailError("Die E-Mail konnte nicht erneut über IMAP abgerufen werden.") from error
        finally:
            if connection is not None:
                try:
                    connection.logout()
                except (OSError, imaplib.IMAP4.error):
                    pass
    if protocol == "pop3":
        connection = None
        try:
            connection = _pop3_connect(config, password)
            connection.user(config.username)
            connection.pass_(password)
            message_number = int(uid[4:]) if uid.startswith("num:") and uid[4:].isdigit() else None
            if message_number is None:
                _, uidl_lines, _ = connection.uidl()
                for line in uidl_lines:
                    values = line.split(maxsplit=1)
                    if len(values) == 2 and values[1].decode("ascii", errors="replace") == uid:
                        message_number = int(values[0])
                        break
            if message_number is None:
                raise MailError("Die E-Mail ist im POP3-Postfach nicht mehr verfügbar.")
            _, lines, _ = connection.retr(message_number)
            return _parse_mail_message(b"\r\n".join(lines) + b"\r\n", identifier)
        except MailError:
            raise
        except (OSError, poplib.error_proto, ValueError) as error:
            raise MailError("Die E-Mail konnte nicht erneut über POP3 abgerufen werden.") from error
        finally:
            if connection is not None:
                try:
                    connection.quit()
                except (OSError, poplib.error_proto):
                    pass
    raise MailError("Die gespeicherte Nachrichtenkennung gehört nicht zu IMAP oder POP3.")


def _graph_token(m, db):
    credentials = _mail_config(m, db, reveal_secrets=True)
    tenant = credentials["graph_tenant_id"]
    client_id = credentials["graph_client_id"]
    secret = credentials["graph_client_secret"]
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", tenant) or not client_id or not secret:
        raise MailError("Für den Posteingang Microsoft-Graph-Zugangsdaten mit Mail.Read-Berechtigung konfigurieren.")
    data = urlencode({
        "client_id": client_id, "client_secret": secret,
        "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials",
    }).encode()
    request = Request(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data=data)
    try:
        with urlopen(request, timeout=20) as response:
            token = json.load(response).get("access_token")
    except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
        raise MailError("Microsoft-Graph-Anmeldung für den Posteingang fehlgeschlagen.") from error
    if not token:
        raise MailError("Microsoft Graph hat kein Zugriffstoken für den Posteingang geliefert.")
    return token


def _graph_json(token, url):
    if urlparse(url).hostname != "graph.microsoft.com" or urlparse(url).scheme != "https":
        raise MailError("Microsoft Graph hat einen ungültigen Folgelink geliefert.")
    request = Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"',
    })
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except (OSError, ValueError, KeyError, HTTPError, URLError) as error:
        raise MailError("E-Mails konnten nicht aus Microsoft Graph gelesen werden.") from error


def _graph_messages(token, mailbox, folder, since):
    query = urlencode({
        "$filter": f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "$select": "id,internetMessageId,subject,from,sender,replyTo,receivedDateTime,body,hasAttachments",
        "$orderby": "receivedDateTime asc",
        "$top": "50",
    })
    url = (f"https://graph.microsoft.com/v1.0/users/{quote(mailbox, safe='')}/mailFolders/"
           f"{quote(folder, safe='')}/messages?{query}")
    while url:
        page = _graph_json(token, url)
        for message in page.get("value", []):
            if isinstance(message, dict) and "@removed" not in message:
                yield message
        next_url = page.get("@odata.nextLink")
        url = next_url if isinstance(next_url, str) else ""


def _graph_attachments(token, mailbox, message_id):
    query = urlencode({"$select": "name,contentType,size,isInline,contentBytes"})
    url = (f"https://graph.microsoft.com/v1.0/users/{quote(mailbox, safe='')}/messages/"
           f"{quote(message_id, safe='')}/attachments?{query}")
    while url:
        page = _graph_json(token, url)
        for attachment in page.get("value", []):
            if isinstance(attachment, dict):
                yield attachment
        next_url = page.get("@odata.nextLink")
        url = next_url if isinstance(next_url, str) else ""


def _mail_note(subject, sender, received_at, body, forwarded=False, original_sender=""):
    received_at = received_at.replace(tzinfo=timezone.utc) if received_at and not received_at.tzinfo else received_at
    return (
        f"\n\n--- E-Mail {received_at.isoformat() if received_at else ''} ---\n"
        f"Betreff: {subject}\nAbsender: {sender}\n"
        + (f"Weitergeleitet; ursprünglicher Absender: {original_sender or 'nicht ermittelt'}\n" if forwarded else "")
        + body
    )


def _remove_mail_note(description, entry, new_body=None):
    header = re.compile(
        r"\n\n--- E-Mail ([^\n]*) ---\nBetreff: " + re.escape(entry.subject)
        + r"\nAbsender: " + (re.escape(entry.sender) if entry.sender else r"(?:Unbekannt)?") + r"\n"
    )
    expected_date = entry.received_at
    if expected_date and not expected_date.tzinfo:
        expected_date = expected_date.replace(tzinfo=timezone.utc)
    body = (
        f"Weitergeleitet; ursprünglicher Absender: {entry.original_sender or 'nicht ermittelt'}\n"
        if entry.forwarded else ""
    ) + entry.body
    changed = False
    matches = []
    for match in header.finditer(description):
        try:
            received_at = datetime.fromisoformat(match[1]) if match[1] else None
            if received_at and not received_at.tzinfo:
                received_at = received_at.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if received_at != expected_date:
            continue
        if description.startswith(body, match.end()):
            matches.append(match)
            continue
        changed = True
    if matches:
        if new_body is not None and len(matches) != 1:
            raise HTTPException(409, "Der Mailtext im Vorgang ist nicht eindeutig. Bitte die Zuordnung prüfen.")
        match = matches[0]
        replacement = (description[match.start():match.end()]
                       + (f"Weitergeleitet; ursprünglicher Absender: {entry.original_sender or 'nicht ermittelt'}\n"
                          if entry.forwarded else "") + new_body) if new_body is not None else ""
        return description[:match.start()] + replacement + description[match.end() + len(body):]
    if changed:
        raise HTTPException(409, "Der Mailtext im bisherigen Vorgang wurde verändert. Bitte zuerst den ursprünglichen Mailtext wiederherstellen.")
    if new_body is not None:
        raise HTTPException(409, "Der Mailtext im bisherigen Vorgang wurde nicht gefunden. Bitte die Zuordnung prüfen.")
    return description


def _mail_attachment_documents(m, db, entry, previous):
    if entry.attachment_document_ids:
        return list(db.scalars(m.scoped_query(db, m.Document).where(
            m.Document.id.in_(entry.attachment_document_ids)).with_for_update()))
    if not entry.attachments:
        return []
    others = list(db.scalars(m.scoped_query(db, m.MailImport).where(
        m.MailImport.id != entry.id, m.MailImport.subject == entry.subject)))
    received_date = entry.received_at.date() if entry.received_at else None
    for other in others:
        other_date = other.received_at.date() if other.received_at else None
        if (not other.attachment_document_ids and other_date == received_date
                and set(other.attachments).intersection(entry.attachments)):
            raise HTTPException(409, "Die Anhänge dieser älteren E-Mail sind nicht eindeutig identifizierbar. Die Zuordnung wurde nicht geändert.")
    owned = {document_id for other in others for document_id in other.attachment_document_ids}
    documents = [
        document for document in db.scalars(m.scoped_query(db, m.Document).where(
            m.Document.uploaded_by == "E-Mail-Import",
            m.Document.notes == f"E-Mail-Anhang: {entry.subject[:500]}",
        ).with_for_update())
        if document.id not in owned and document.document_date == received_date
        and (document.original_filename or document.name) in entry.attachments
        and (not previous or document.id in previous.document_ids or previous.id in (document.work_item_ids or []))
    ]
    if Counter(document.original_filename or document.name for document in documents) != Counter(entry.attachments):
        raise HTTPException(409, "Die Anhänge dieser älteren E-Mail sind nicht eindeutig identifizierbar. Die Zuordnung wurde nicht geändert.")
    entry.attachment_document_ids = [document.id for document in documents]
    return documents


def _store_mail_attachments(m, db, message, item, subject, received_at, token="", mailbox="", document_ids=None):
    attachment_names = []
    skipped_attachments = []
    created_files = []
    total_limit = m.document_upload_bytes(db)
    total_size = 0
    try:
        attachments = message.get("_attachments")
        if attachments is None:
            attachments = _graph_attachments(token, mailbox, str(message.get("id") or ""))
        for attachment in attachments:
            if attachment.get("isInline") or attachment.get("@odata.type") != "#microsoft.graph.fileAttachment":
                continue
            raw_name = str(attachment.get("name") or "").replace("\\", "/").rsplit("/", 1)[-1]
            extension = Path(raw_name).suffix.lower()
            if not raw_name or extension not in m.ALLOWED_EXTENSIONS:
                skipped_attachments.append(f"{raw_name or 'Anhang'} (Dateityp nicht unterstützt)")
                continue
            try:
                size = int(attachment.get("size", 0))
            except (TypeError, ValueError):
                size = 0
            remaining = total_limit - total_size
            if size < 0 or size > remaining:
                skipped_attachments.append(f"{raw_name} (Größenlimit überschritten)")
                continue
            encoded = attachment.get("contentBytes")
            if not isinstance(encoded, str):
                skipped_attachments.append(f"{raw_name} (Dateiinhalt fehlt)")
                continue
            if len(encoded) > 4 * ((remaining + 2) // 3) + 4:
                skipped_attachments.append(f"{raw_name} (Größenlimit überschritten)")
                continue
            try:
                content = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                skipped_attachments.append(f"{raw_name} (ungültiger Dateiinhalt)")
                continue
            if len(content) > remaining:
                skipped_attachments.append(f"{raw_name} (Größenlimit überschritten)")
                continue
            stored_name = f"{uuid.uuid4().hex}{extension}"
            destination = m.UPLOAD_DIR / stored_name
            created_files.append(destination)
            destination.write_bytes(content)
            document = m.Document(
                community_id=db.info["community_id"], name=raw_name[:255],
                category=item.category, version="1.0", filename=stored_name,
                original_filename=raw_name[:255],
                content_type=str(attachment.get("contentType") or "application/octet-stream")[:120],
                uploaded_by="E-Mail-Import",
                document_date=received_at.date() if received_at else None,
                notes=f"E-Mail-Anhang: {subject[:500]}",
                storage_type="local", size_bytes=len(content), work_item_ids=[item.id],
            )
            db.add(document)
            item.documents.append(document)
            db.flush()
            if document_ids is not None:
                document_ids.append(document.id)
            attachment_names.append(raw_name[:255])
            total_size += len(content)
    except BaseException:
        for path in created_files:
            path.unlink(missing_ok=True)
        raise
    return attachment_names, skipped_attachments, created_files


def poll_mailbox(m, community_id, force=False):
    with m.SessionLocal() as db:
        community = db.get(m.CommunityRecord, community_id)
        if community is None:
            return {"imported": 0, "linked": 0, "created": 0, "review": 0, "errors": []}
        db.info["community_id"] = community_id
        config = InboxSettingsInput(**community.data.get("mailbox", {}))
        if not config.enabled:
            return {"imported": 0, "linked": 0, "created": 0, "review": 0, "errors": []}
        if not config.mailbox:
            raise MailError("Postfachadresse fehlt.")

        now = datetime.now(timezone.utc)
        state = dict(community.data.get("mailbox_state", {}))
        last_poll = state.get("last_poll")
        if not force and last_poll:
            try:
                last = datetime.fromisoformat(last_poll.replace("Z", "+00:00"))
            except ValueError:
                last = now - timedelta(minutes=config.poll_interval_minutes)
            if now - last < timedelta(minutes=config.poll_interval_minutes):
                return {"imported": 0, "linked": 0, "created": 0, "review": 0, "errors": []}

        result = {"imported": 0, "linked": 0, "created": 0, "review": 0, "errors": []}
        created_files = []
        try:
            mailbox_password = _load_inbox(m, community)[1] if config.protocol != "graph" else ""
            token = _graph_token(m, db) if config.protocol == "graph" else ""
            last_received = state.get("last_received")
            try:
                since = datetime.fromisoformat(last_received.replace("Z", "+00:00")) if last_received else now - timedelta(minutes=5)
            except ValueError:
                since = now - timedelta(minutes=5)
            since = since.astimezone(timezone.utc) - timedelta(minutes=2)
            pattern = re.compile(config.subject_pattern, re.IGNORECASE)
            messages = (
                _graph_messages(token, config.mailbox, config.folder, since)
                if config.protocol == "graph" else
                _imap_messages(config, mailbox_password, since)
                if config.protocol == "imap" else
                _pop3_messages(config, mailbox_password, since)
            )
            for message in messages:
                key = str(message.get("internetMessageId") or message.get("id") or "").strip()
                if not key:
                    result["errors"].append("Eine Nachricht ohne Message-ID wurde übersprungen.")
                    continue
                exists = db.scalar(select(m.MailImport.id).where(
                    m.MailImport.community_id == community_id,
                    m.MailImport.mailbox == config.mailbox,
                    m.MailImport.message_key == key,
                ))
                if exists:
                    continue

                subject = str(message.get("subject") or "(Ohne Betreff)")[:998]
                body = _plain_body(message.get("body"))
                from_name, from_address = _address(message.get("from"))
                _, sender_address = _address(message.get("sender"))
                sender = from_address or sender_address
                forwarded = bool(
                    re.match(r"^\s*(?:(?:fwd?|wg)\s*:|\[\s*(?:fwd?|wg)\s*\])", subject, re.IGNORECASE)
                    or re.search(
                        r"(?im)^[ \t]*[- ]*(?:original message|forwarded message|"
                        r"ursprüngliche nachricht|weitergeleitete nachricht)[- ]*[ \t]*$",
                        body,
                    )
                    or sender_address and from_address and sender_address.casefold() != from_address.casefold()
                )
                reply_to = next((entry.get("emailAddress", {}) for entry in (message.get("replyTo") or [])
                                 if isinstance(entry, dict) and isinstance(entry.get("emailAddress"), dict)), {})
                reply_to_name = str(reply_to.get("name", "")).strip()
                reply_to_address = str(reply_to.get("address", "")).strip()
                reply_to_value = f"{reply_to_name} <{reply_to_address}>" if reply_to_address else ""
                original_sender = _original_sender(body, reply_to_value) if forwarded else ""

                received_at = None
                received_value = message.get("receivedDateTime")
                if isinstance(received_value, str):
                    try:
                        received_at = datetime.fromisoformat(received_value.replace("Z", "+00:00")).astimezone(timezone.utc)
                    except ValueError:
                        pass
                matches = {
                    value.strip() for match in pattern.finditer(subject)
                    if (value := match.groupdict().get("number")) and value.strip()
                }
                number = next(iter(matches)) if len(matches) == 1 else ""
                item = None
                status, detail = "review", "Keine eindeutige Vorgangsnummer im Betreff gefunden."
                if len(matches) > 1:
                    detail = "Mehrere Vorgangsnummern im Betreff gefunden; bitte manuell zuordnen."
                elif number and len(number) > 80:
                    number = ""
                    detail = "Die erkannte Vorgangsnummer ist zu lang; bitte manuell zuordnen."
                elif number:
                    found = list(db.scalars(m.scoped_query(db, m.WorkItem).where(
                        func.lower(m.WorkItem.number) == number.casefold()
                    ).with_for_update()))
                    if len(found) == 1:
                        item = found[0]
                        status, detail = "linked", "Vorgang anhand der Betreffnummer zugeordnet."
                    elif len(found) > 1:
                        detail = "Die Vorgangsnummer ist nicht eindeutig; bitte manuell zuordnen."
                    elif config.auto_create_unknown:
                        statuses = m.read_setting(db, "item_statuses", m.DEFAULT_ITEM_STATUSES) or m.DEFAULT_ITEM_STATUSES
                        item = m.WorkItem(
                            community_id=community_id, number=number, title=subject[:240],
                            category=config.default_category, status=statuses[0],
                            priority=config.default_priority, assignee=config.default_assignee,
                            description="",
                        )
                        db.add(item)
                        db.flush()
                        db.add(m.AuditLog(
                            community_id=community_id, actor="E-Mail-Import", action="create",
                            entity="work_item", entity_id=item.id,
                            details=f"Automatisch aus E-Mail angelegt: {subject[:500]}",
                        ))
                        status, detail = "created", "Vorgang automatisch aus der E-Mail angelegt."
                    else:
                        detail = "Vorgangsnummer unbekannt; automatische Anlage ist deaktiviert."

                attachment_names = []
                attachment_document_ids = []
                skipped_attachments = []
                if item is not None and message.get("hasAttachments"):
                    attachment_names, skipped_attachments, files = _store_mail_attachments(
                        m, db, message, item, subject, received_at, token=token, mailbox=config.mailbox,
                        document_ids=attachment_document_ids,
                    )
                    created_files.extend(files)

                if item is not None and status in {"linked", "created"}:
                    email_note = _mail_note(subject, sender or from_name or "Unbekannt", received_at, body, forwarded, original_sender)
                    item.description = (item.description or "") + email_note
                    item.updated_at = now

                if skipped_attachments:
                    detail += " Übersprungene Anhänge: " + "; ".join(skipped_attachments)
                imported = m.MailImport(
                    community_id=community_id, mailbox=config.mailbox, message_key=key,
                    graph_id=str(message.get("id") or "")[:512],
                    source_protocol=config.protocol,
                    subject=subject, sender=sender or from_name, original_sender=original_sender,
                    forwarder=sender_address if forwarded else "", forwarded=forwarded,
                    received_at=received_at, number=number, work_item_id=item.id if item else None,
                    body=body, attachments=attachment_names, attachment_document_ids=attachment_document_ids,
                    status=status, detail=detail,
                )
                db.add(imported)
                result["imported"] += 1
                result["created" if status == "created" else "linked" if status == "linked" else "review"] += 1

            state["last_received"] = now.isoformat()
            state["last_poll"] = now.isoformat()
            state["last_error"] = ""
            community.data = {**community.data, "mailbox_state": state}
            db.commit()
            created_files.clear()
        except (MailError, ValueError, OSError, SQLAlchemyError) as error:
            db.rollback()
            for path in created_files:
                path.unlink(missing_ok=True)
            for key in ("imported", "linked", "created", "review"):
                result[key] = 0
            community = db.get(m.CommunityRecord, community_id)
            state = dict((community.data if community else {}).get("mailbox_state", {}))
            state["last_poll"] = now.isoformat()
            state["last_error"] = str(error)[:2000]
            if community:
                community.data = {**community.data, "mailbox_state": state}
                db.commit()
            result["errors"].append(str(error))
            logger.warning("E-Mail-Import für WEG %s fehlgeschlagen: %s", community_id, type(error).__name__)
        return result


def register(m):
    class UserGroup(m.CommunityOwned, m.Base):
        __tablename__ = "user_groups"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str] = mapped_column(String(120))
        user_ids: Mapped[list] = mapped_column(JSON, default=list)

    class ReminderDelivery(m.CommunityOwned, m.Base):
        __tablename__ = "reminder_deliveries"
        __table_args__ = (UniqueConstraint("community_id", "user_id", "day"),)
        id: Mapped[int] = mapped_column(primary_key=True)
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
        day: Mapped[str] = mapped_column(String(10))
        status: Mapped[str] = mapped_column(String(20), default="pending")
        detail: Mapped[str] = mapped_column(Text, default="")
        recipient: Mapped[str] = mapped_column(String(255))

    class MailImport(m.CommunityOwned, m.Base):
        __tablename__ = "mail_imports"
        __table_args__ = (UniqueConstraint("community_id", "mailbox", "message_key",
                                          name="uq_mail_import_message"),)
        id: Mapped[int] = mapped_column(primary_key=True)
        mailbox: Mapped[str] = mapped_column(String(255))
        message_key: Mapped[str] = mapped_column(String(512))
        graph_id: Mapped[str] = mapped_column(String(512), default="")
        source_protocol: Mapped[str] = mapped_column(String(10), default="graph", server_default="graph")
        subject: Mapped[str] = mapped_column(String(998), default="")
        sender: Mapped[str] = mapped_column(String(255), default="")
        original_sender: Mapped[str] = mapped_column(String(255), default="")
        forwarder: Mapped[str] = mapped_column(String(255), default="")
        forwarded: Mapped[bool] = mapped_column(default=False)
        received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
        number: Mapped[str] = mapped_column(String(80), default="")
        work_item_id: Mapped[int | None] = mapped_column(ForeignKey("work_items.id", ondelete="SET NULL"), nullable=True)
        body: Mapped[str] = mapped_column(Text, default="")
        attachments: Mapped[list] = mapped_column(JSON, default=list)
        attachment_document_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
        status: Mapped[str] = mapped_column(String(20), default="unmatched")
        detail: Mapped[str] = mapped_column(Text, default="")
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    m.UserGroup, m.ReminderDelivery, m.MailImport = UserGroup, ReminderDelivery, MailImport

    def member_ids(db):
        return {user.id for user in db.scalars(select(m.User).where(
            (m.User.role == "admin") | m.User.id.in_(select(m.CommunityMember.user_id).where(
                m.CommunityMember.community_id == db.info["community_id"]))))}

    def validate_recipients(db, body):
        if len(set(body.user_ids)) != len(body.user_ids) or not set(body.user_ids).issubset(member_ids(db)):
            raise HTTPException(400, "Empfänger müssen eindeutige Benutzer dieser WEG sein.")
        if isinstance(body, ReminderInput):
            ids = {group.id for group in db.scalars(m.scoped_query(db, UserGroup))}
            if not set(body.group_ids).issubset(ids):
                raise HTTPException(400, "Mindestens eine Gruppe gehört nicht zu dieser WEG.")

    def mailbox_data(db, community):
        state = community.data.get("mailbox_state", {})
        inbox = InboxSettingsInput(**community.data.get("mailbox", {}))
        inbox_data = inbox.model_dump(exclude={"password"})
        inbox_data["password"] = ""
        inbox_data["password_configured"] = bool(community.data.get("mailbox_password_encrypted"))
        imports = []
        for entry in db.scalars(m.scoped_query(db, MailImport).order_by(MailImport.id.desc()).limit(100)):
            item = m.scoped_record(db, m.WorkItem, entry.work_item_id) if entry.work_item_id else None
            imports.append({
                "id": entry.id, "subject": entry.subject, "sender": entry.sender,
                "original_sender": entry.original_sender, "forwarder": entry.forwarder,
                "forwarded": entry.forwarded, "received_at": entry.received_at.isoformat() if entry.received_at else "",
                "number": entry.number, "work_item_id": entry.work_item_id,
                "work_item_number": item.number if item else "",
                "status": entry.status, "detail": entry.detail, "body": entry.body[:12000],
                "body_truncated": len(entry.body) > 12000, "attachments": entry.attachments,
            })
        items = [{
            "id": item.id, "number": item.number or "", "title": item.title,
        } for item in db.scalars(m.scoped_query(db, m.WorkItem).order_by(m.WorkItem.updated_at.desc()).limit(500))]
        return {
            "inbox": inbox_data,
            "mailbox_state": {"last_poll": state.get("last_poll", ""), "last_error": state.get("last_error", "")},
            "mail_imports": imports,
            "work_items": items,
        }

    @m.app.get("/api/groups")
    def groups(db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        return [{"id": group.id, "name": group.name, "user_ids": group.user_ids}
                for group in db.scalars(m.scoped_query(db, UserGroup).order_by(UserGroup.name))]

    @m.app.post("/api/groups", status_code=201)
    def create_group(body: GroupInput, db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        validate_recipients(db, body)
        group = UserGroup(community_id=db.info["community_id"], **body.model_dump())
        db.add(group)
        db.flush()
        m.record_audit(db, user, "create", "group", group.id, group.name)
        db.commit()
        return {"id": group.id, **body.model_dump()}

    @m.app.put("/api/groups/{group_id}")
    def update_group(group_id: int, body: GroupInput, db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        validate_recipients(db, body)
        group = m.scoped_record(db, UserGroup, group_id)
        if not group:
            raise HTTPException(404, "Gruppe nicht gefunden")
        group.name, group.user_ids = body.name, body.user_ids
        m.record_audit(db, user, "update", "group", group.id, group.name)
        db.commit()
        return {"id": group.id, **body.model_dump()}

    @m.app.delete("/api/groups/{group_id}", status_code=204)
    def delete_group(group_id: int, db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        group = m.scoped_record(db, UserGroup, group_id)
        if not group:
            raise HTTPException(404, "Gruppe nicht gefunden")
        community = db.get(m.CommunityRecord, db.info["community_id"])
        settings = ReminderInput(**community.data.get("reminders", {}))
        if group.id in settings.group_ids:
            raise HTTPException(409, "Gruppe wird für Erinnerungen verwendet. Zuerst dort entfernen.")
        if group.id in m.read_setting(db, "mfa_policy", {}).get("group_ids", []):
            raise HTTPException(409, "Gruppe wird für die OTP-Pflicht verwendet. Zuerst im Kontoschutz entfernen.")
        m.record_audit(db, user, "delete", "group", group.id, group.name)
        db.delete(group)
        db.commit()

    @m.app.get("/api/settings/messaging")
    def get_messaging(db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        community = db.get(m.CommunityRecord, db.info["community_id"])
        config = _mail_config(m, db)
        return {**provider_status(m), **mailbox_data(db, community),
                "reminders": ReminderInput(**community.data.get("reminders", {})).model_dump(),
                "smtp": {"host": config["smtp_host"], "port": config["smtp_port"],
                         "security": config["smtp_security"], "username": config["smtp_username"],
                         "password_configured": config["smtp_password_configured"]},
                "graph": {"tenant_id": config["graph_tenant_id"], "client_id": config["graph_client_id"],
                          "client_secret_configured": config["graph_client_secret_configured"]},
                "deliveries": [{"id": row.id, "day": row.day, "recipient": row.recipient, "status": row.status, "detail": row.detail}
                               for row in db.scalars(m.scoped_query(db, ReminderDelivery).order_by(ReminderDelivery.id.desc()).limit(100))]}

    @m.app.put("/api/settings/mailbox")
    def set_mailbox(body: InboxSettingsInput, db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        if body.enabled and not body.mailbox:
            raise HTTPException(422, "Bitte die E-Mail-Adresse des Postfachs angeben.")
        if body.enabled and body.protocol != "graph":
            if not body.host or any(character.isspace() for character in body.host) or any(
                character in body.host for character in "/@\\"
            ):
                raise HTTPException(422, "Bitte einen gültigen IMAP- oder POP3-Server angeben.")
            if not body.username:
                raise HTTPException(422, "Für IMAP/POP3 wird ein Benutzername benötigt.")
        categories = m.read_setting(db, "item_categories", m.DEFAULT_ITEM_CATEGORIES)
        if body.default_category not in categories:
            raise HTTPException(422, "Die Standardkategorie muss eine gültige Vorgangskategorie sein.")
        community = db.get(m.CommunityRecord, db.info["community_id"])
        state = dict(community.data.get("mailbox_state", {}))
        previous = InboxSettingsInput(**community.data.get("mailbox", {}))
        stored_password = community.data.get("mailbox_password_encrypted", "")
        credentials_changed = (
            previous.protocol != body.protocol or previous.mailbox != body.mailbox
            or previous.host != body.host or previous.port != body.port or previous.username != body.username
        )
        if body.enabled and body.protocol != "graph" and not body.password and (
            not stored_password or credentials_changed
        ):
            raise HTTPException(422, "Bitte das Postfachpasswort eingeben.")
        if body.enabled and (
            not previous.enabled or previous.protocol != body.protocol or previous.mailbox != body.mailbox
            or previous.host != body.host or previous.port != body.port or previous.security != body.security
            or previous.username != body.username or previous.folder != body.folder
        ):
            now = datetime.now(timezone.utc)
            state["last_received"] = (now - timedelta(minutes=5)).isoformat()
            state["last_poll"] = (now - timedelta(minutes=body.poll_interval_minutes)).isoformat()
            state["last_error"] = ""
        data = {
            **community.data,
            "mailbox": body.model_dump(exclude={"password"}),
            "mailbox_state": state,
        }
        if body.password:
            data["mailbox_password_encrypted"] = _cipher(m).encrypt(body.password.encode()).decode()
        community.data = data
        m.record_audit(db, user, "update", "community", community.id, "Postfachimport-Einstellungen geändert")
        db.commit()
        return mailbox_data(db, community)

    @m.app.post("/api/settings/mailbox/poll")
    def poll_configured_mailbox(db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        community = db.get(m.CommunityRecord, db.info["community_id"])
        if not InboxSettingsInput(**community.data.get("mailbox", {})).enabled:
            raise HTTPException(409, "Der Posteingangsimport ist nicht aktiviert.")
        return poll_mailbox(m, db.info["community_id"], force=True)

    @m.app.get("/api/items/{item_id}/mail-imports")
    def item_mail_imports(item_id: int, db=Depends(m.get_scoped_db),
                          user=Depends(m.require_permission("items", "view"))):
        if m.scoped_record(db, m.WorkItem, item_id) is None:
            raise HTTPException(404, "Vorgang nicht gefunden.")
        return [{
            "id": entry.id, "subject": entry.subject, "sender": entry.sender,
            "received_at": (entry.received_at.replace(tzinfo=timezone.utc)
                            if entry.received_at and not entry.received_at.tzinfo else entry.received_at).isoformat()
            if entry.received_at else "",
            "body": entry.body, "forwarded": entry.forwarded, "original_sender": entry.original_sender,
            "attachments": entry.attachments, "work_item_id": entry.work_item_id,
        } for entry in db.scalars(m.scoped_query(db, MailImport).where(
            MailImport.work_item_id == item_id).order_by(MailImport.id.desc()))]

    def require_mail_change(db, user):
        if not (m.has_permission(db, user, "mail_imports", "edit")
                and m.has_permission(db, user, "items", "edit")):
            raise HTTPException(403, "Die Bearbeitung erfordert Rechte für E-Mails und Vorgänge.")

    @m.app.get("/api/mail-imports/unassigned")
    def unassigned_mail_imports(offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100),
                                db=Depends(m.get_scoped_db),
                                user=Depends(m.require_permission("mail_imports", "view"))):
        if not m.has_permission(db, user, "items", "view"):
            raise HTTPException(403, "Das Ansehen-Recht für Vorgänge ist erforderlich.")
        query = m.scoped_query(db, MailImport).where(MailImport.work_item_id.is_(None))
        total = db.scalar(query.with_only_columns(func.count()).order_by(None))
        entries = db.scalars(query.order_by(MailImport.id.desc()).offset(offset).limit(limit))
        return {"total": total, "entries": [{
            "id": entry.id, "subject": entry.subject, "sender": entry.sender,
            "received_at": (entry.received_at.replace(tzinfo=timezone.utc)
                            if entry.received_at and not entry.received_at.tzinfo else entry.received_at).isoformat()
            if entry.received_at else "",
            "body": entry.body, "forwarded": entry.forwarded, "original_sender": entry.original_sender,
            "attachments": entry.attachments, "work_item_id": None,
        } for entry in entries]}

    @m.app.patch("/api/mail-imports/{import_id}")
    def update_mail_body(import_id: int, body: MailBodyUpdate, db=Depends(m.get_scoped_db),
                         user=Depends(m.require_permission("mail_imports", "edit"))):
        require_mail_change(db, user)
        entry = db.scalar(m.scoped_query(db, MailImport).where(MailImport.id == import_id).with_for_update())
        if entry is None:
            raise HTTPException(404, "E-Mail nicht gefunden.")
        if entry.body != body.expected_body:
            raise HTTPException(409, "Die E-Mail wurde zwischenzeitlich geändert. Bitte neu laden.")
        if entry.body == body.body:
            return {"id": entry.id, "body": entry.body}
        item = db.scalar(m.scoped_query(db, m.WorkItem).where(m.WorkItem.id == entry.work_item_id).with_for_update()) if entry.work_item_id else None
        if entry.work_item_id and item is None:
            raise HTTPException(409, "Der zugeordnete Vorgang ist nicht verfügbar.")
        if item:
            item.description = _remove_mail_note(item.description or "", entry, body.body)
            item.updated_at = datetime.now(timezone.utc)
        old_hash = hashlib.sha256(entry.body.encode("utf-8")).hexdigest()
        entry.body = body.body
        m.record_audit(db, user, "update", "mail_import", entry.id,
                       json.dumps({"work_item_id": entry.work_item_id, "before_sha256": old_hash,
                                   "after_sha256": hashlib.sha256(body.body.encode("utf-8")).hexdigest()}))
        db.commit()
        return {"id": entry.id, "body": entry.body}

    def change_mail_assignment(db, user, import_id, target_id):
        require_mail_change(db, user)
        entry = db.scalar(m.scoped_query(db, MailImport).where(MailImport.id == import_id).with_for_update())
        if entry is None:
            raise HTTPException(404, "E-Mail nicht gefunden.")
        if entry.work_item_id == target_id:
            return {"id": entry.id, "work_item_id": target_id, "status": entry.status}
        ids = [value for value in (entry.work_item_id, target_id) if value is not None]
        items = {item.id: item for item in db.scalars(m.scoped_query(db, m.WorkItem).where(
            m.WorkItem.id.in_(ids)).order_by(m.WorkItem.id).with_for_update())}
        previous = items.get(entry.work_item_id)
        item = items.get(target_id)
        if target_id is not None and item is None:
            raise HTTPException(404, "Vorgang nicht gefunden.")
        created_files = []
        try:
            if (entry.attachment_document_ids or entry.attachments) and not m.has_permission(db, user, "documents", "edit"):
                raise HTTPException(403, "Die Zuordnung importierter Anhänge erfordert das Bearbeiten-Recht für Dokumente.")
            documents = _mail_attachment_documents(m, db, entry, previous)
            previous_description = _remove_mail_note(previous.description or "", entry) if previous else ""
            skipped = []
            if (item is not None and entry.work_item_id is None and entry.detail != "Zuordnung manuell entfernt."
                    and entry.graph_id and not entry.attachments and not entry.attachment_document_ids):
                if not m.has_permission(db, user, "documents", "create"):
                    raise HTTPException(403, "Das erstmalige Laden möglicher Anhänge erfordert das Einfügen-Recht für Dokumente.")
                community = db.get(m.CommunityRecord, db.info["community_id"])
                try:
                    config, mailbox_password = _load_inbox(m, community)
                    config = config.model_copy(update={"protocol": entry.source_protocol})
                    if config.protocol == "graph":
                        token = _graph_token(m, db)
                        message = {"id": entry.graph_id}
                    else:
                        token = ""
                        message = _fetch_protocol_message(config, mailbox_password, entry.graph_id)
                    document_ids = []
                    names, skipped, files = _store_mail_attachments(
                        m, db, message, item, entry.subject, entry.received_at,
                        token=token, mailbox=config.mailbox, document_ids=document_ids,
                    )
                    entry.attachments = names
                    entry.attachment_document_ids = document_ids
                    created_files.extend(files)
                except (MailError, OSError, ValueError, SQLAlchemyError) as error:
                    raise HTTPException(503, f"E-Mail-Anhänge konnten nicht geladen werden: {error}") from error
            now = datetime.now(timezone.utc)
            if previous:
                previous.description = previous_description
                previous.updated_at = now
            for document in documents:
                links = list(document.work_item_ids or [])
                if previous:
                    links = [value for value in links if value != previous.id]
                    if document in previous.documents:
                        previous.documents.remove(document)
                if item is not None:
                    if item.id not in links:
                        links.append(item.id)
                    if document not in item.documents:
                        item.documents.append(document)
                document.work_item_ids = links
            if item is not None:
                item.description = (item.description or "") + _mail_note(
                    entry.subject, entry.sender, entry.received_at, entry.body, entry.forwarded, entry.original_sender)
                item.updated_at = now
            old_id = entry.work_item_id
            entry.work_item_id = target_id
            entry.number = (item.number or "") if item is not None else ""
            entry.status = "linked" if item is not None else "review"
            entry.detail = "Manuell zugeordnet." if item is not None else "Zuordnung manuell entfernt."
            if skipped:
                entry.detail += " Übersprungene Anhänge: " + "; ".join(skipped)
            m.record_audit(db, user, "link" if item is not None else "unlink", "mail_import", entry.id,
                           json.dumps({"before": old_id, "after": target_id, "attachment_document_ids": entry.attachment_document_ids}))
            db.commit()
        except BaseException:
            db.rollback()
            for path in created_files:
                path.unlink(missing_ok=True)
            raise
        return {"id": entry.id, "work_item_id": target_id, "status": entry.status}

    @m.app.put("/api/settings/mail-imports/{import_id}")
    def assign_mail_import(import_id: int, body: MailImportAssignment, db=Depends(m.get_scoped_db),
                           user=Depends(m.require_permission("mail_imports", "edit"))):
        return change_mail_assignment(db, user, import_id, body.work_item_id)

    @m.app.delete("/api/settings/mail-imports/{import_id}", status_code=204)
    def unlink_mail_import(import_id: int, db=Depends(m.get_scoped_db), user=Depends(m.require_permission("mail_imports", "edit"))):
        change_mail_assignment(db, user, import_id, None)

    @m.app.put("/api/settings/mail-config")
    def set_mail_config(body: MailSettingsInput, db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        stored = m.read_setting(db, "mail_config", {})
        values = body.model_dump(exclude={"smtp_password", "graph_client_secret"})
        for field, stored_key in (("smtp_password", "smtp_password_encrypted"),
                                  ("graph_client_secret", "graph_client_secret_encrypted")):
            previous = stored.get(stored_key, "")
            secret = getattr(body, field)
            values[stored_key] = _cipher(m).encrypt(secret.encode()).decode() if secret else previous
        setting = db.get(m.AppSetting, "mail_config")
        if setting is None:
            db.add(m.AppSetting(key="mail_config", value=json.dumps(values, ensure_ascii=False)))
        else:
            setting.value = json.dumps(values, ensure_ascii=False)
        provider_setting = db.get(m.AppSetting, "mail_provider")
        if provider_setting is None:
            db.add(m.AppSetting(key="mail_provider", value=json.dumps(body.provider)))
        else:
            provider_setting.value = json.dumps(body.provider)
        safe_values = {key: value for key, value in values.items()
                       if key not in {"smtp_password_encrypted", "graph_client_secret_encrypted"}}
        m.record_audit(db, user, "update", "settings", 0,
                       json.dumps({"key": "mail_config", "after": safe_values}, ensure_ascii=False))
        db.commit()
        config = _mail_config(m, db)
        return {**provider_status(m), "smtp": {"host": config["smtp_host"], "port": config["smtp_port"],
                "security": config["smtp_security"], "username": config["smtp_username"],
                "password_configured": config["smtp_password_configured"]},
                "graph": {"tenant_id": config["graph_tenant_id"], "client_id": config["graph_client_id"],
                          "client_secret_configured": config["graph_client_secret_configured"]}}

    @m.app.put("/api/settings/mail-provider")
    def set_provider(body: ProviderInput, db=Depends(m.get_db), user=Depends(m.require_roles("admin"))):
        m.save_setting(db, user, "mail_provider", body.provider)
        return provider_status(m)

    @m.app.put("/api/settings/reminders")
    def set_reminders(body: ReminderInput, db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        validate_recipients(db, body)
        if body.enabled and not provider_status(m)["configured"]:
            raise HTTPException(400, "Vor dem Aktivieren einen vollständig konfigurierten Mailprovider auswählen.")
        if body.enabled and not (body.user_ids or body.group_ids):
            raise HTTPException(400, "Mindestens einen Empfänger oder eine Gruppe auswählen.")
        community = db.get(m.CommunityRecord, db.info["community_id"])
        community.data = {**community.data, "reminders": body.model_dump()}
        m.record_audit(db, user, "update", "community", community.id, "Erinnerungseinstellungen geändert")
        db.commit()
        return body

    @m.app.post("/api/settings/mail-test")
    def test_mail(user=Depends(m.require_roles("admin"))):
        try:
            send_mail(m, user.email, "Beiratio – Versandtest", "Der E-Mail-Versand von Beiratio ist erreichbar.")
        except MailError as error:
            raise HTTPException(503, str(error)) from error
        return {"detail": "Test-E-Mail vom Versanddienst angenommen."}

    @m.app.post("/api/settings/reminders/run")
    def run_reminders(db=Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        run_daily(m, db.info["community_id"])
        return get_messaging(db, user)

    return UserGroup, ReminderDelivery


def run_daily(m, community_id=None):
    from sqlalchemy.exc import IntegrityError
    today = date.today()
    with m.SessionLocal() as db:
        query = select(m.CommunityRecord)
        if community_id is not None:
            query = query.where(m.CommunityRecord.id == community_id)
        for community in list(db.scalars(query)):
            options = ReminderInput(**community.data.get("reminders", {}))
            if not options.enabled:
                continue
            db.info["community_id"] = community.id
            meter_lines = [
                f"Zähler {alert['meter_name']}" + (f" ({alert['meter_number']})" if alert["meter_number"] else "")
                + f" – {'KRITISCH' if alert['level'] == 'critical' else 'Warnung'}: {alert['message']}"
                for alert in alerts_only(evaluate_community(db, community.id)) if alert["notify_email"]]
            ids = set(options.user_ids)
            for group in db.scalars(m.scoped_query(db, m.UserGroup).where(m.UserGroup.id.in_(options.group_ids))):
                ids.update(group.user_ids)
            for user in list(db.scalars(select(m.User).where(m.User.id.in_(ids), m.User.active.is_(True)))):
                if community.id not in {entry.id for entry in m.accessible_communities(db, user)}:
                    continue
                lines = []
                candidates = [("items", m.WorkItem, "due_date", "title", {"Erledigt", "Abgeschlossen"}),
                              ("inspections", m.Inspection, "due_date", "inspection_type", {"Erledigt"})]
                if hasattr(m, "Warranty"):
                    candidates.append(("warranties", m.Warranty, "end_date", "title", {"Erledigt", "Abgeschlossen"}))
                for area, model, date_key, label_key, closed in candidates:
                    if not m.has_permission(db, user, area, "view"):
                        continue
                    for row in db.scalars(m.scoped_query(db, model)):
                        due = getattr(row, date_key)
                        due = str(due) if due else ""
                        if due and due <= (today + timedelta(days=options.lead_days)).isoformat() and row.status not in closed:
                            lines.append(f"{due}: {getattr(row, label_key)}")
                if m.has_permission(db, user, "projects", "view"):
                    for project in db.scalars(m.scoped_query(db, m.Project)):
                        if project.status == "Abgeschlossen":
                            continue
                        for task in project.tasks + project.milestones:
                            if not task.get("done") and task.get("due_date") and task["due_date"] <= (today + timedelta(days=options.lead_days)).isoformat():
                                lines.append(f"{task['due_date']}: {project.title} / {task['title']}")
                if meter_lines and m.has_permission(db, user, "meters", "view"):
                    lines.extend(meter_lines)
                if not lines:
                    continue
                delivery = m.ReminderDelivery(community_id=community.id, user_id=user.id, day=today.isoformat(),
                                              recipient=user.email, status="sending")
                db.add(delivery)
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    continue
                try:
                    send_mail(m, user.email, f"Beiratio – Fristen {community.name}",
                              f"{community.name}\n\n" + "\n".join(sorted(lines)) +
                              "\n\nFristen bitte in Beiratio prüfen. Überfällige offene Einträge und Zählerüberwachungen werden täglich erneut aufgeführt.")
                    delivery.status, delivery.detail = "sent", "Vom Versanddienst angenommen; keine Zustellgarantie."
                except MailError as error:
                    delivery.status, delivery.detail = "failed", str(error)
                db.commit()


async def scheduler(m):
    while True:
        try:
            if datetime.now(timezone.utc).hour >= 6:
                await asyncio.to_thread(run_daily, m)
            await asyncio.to_thread(run_mailboxes, m)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("E-Mail-Dienst fehlgeschlagen; erneuter Prüfversuch in 60 Sekunden")
        await asyncio.sleep(60)


def run_mailboxes(m):
    with m.SessionLocal() as db:
        community_ids = list(db.scalars(select(m.CommunityRecord.id)))
    for community_id in community_ids:
        try:
            poll_mailbox(m, community_id)
        except Exception:
            logger.exception("Postfachprüfung für WEG %s fehlgeschlagen", community_id)
