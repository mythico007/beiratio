"""Mail parsing and IMAP/POP3 retrieval, split out of messaging.py."""

from __future__ import annotations

import base64
import imaplib
from datetime import timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import poplib
import re
import ssl

from .document_limits import MAX_DOCUMENT_BYTES


# MIME base64 uses up to 76 characters per line, plus CRLF; allow room for headers and body.
_MAX_ENCODED_DOCUMENT_BYTES = 4 * ((MAX_DOCUMENT_BYTES + 2) // 3)
MAX_MAIL_BYTES = _MAX_ENCODED_DOCUMENT_BYTES + 2 * ((_MAX_ENCODED_DOCUMENT_BYTES + 75) // 76) + 2 * 1024 * 1024


class MailError(Exception):
    pass


def _mail_size_error():
    return MailError(f"Eine E-Mail überschreitet das Importlimit von {MAX_MAIL_BYTES:,} Bytes.".replace(",", "."))


from .mail_schemas import (  # noqa: E402,F401
    GroupInput, InboxSettingsInput, MailBodyUpdate, MailImportAssignment, MailSettingsInput,
    ProviderInput, ReminderInput, protected_mail_sections,
)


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
