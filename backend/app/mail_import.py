"""Mailbox polling, mail notes and attachment import, split out of messaging.py."""

from __future__ import annotations

import base64
import binascii
from collections import Counter
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import re
import uuid
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .mail_config import _load_inbox
from .mail_fetch import (
    MailError, _address, _imap_messages, _original_sender,
    _plain_body, _pop3_messages,
)
from .mail_graph import _graph_attachments, _graph_messages, _graph_token
from .mail_schemas import InboxSettingsInput

logger = logging.getLogger(__name__)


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
