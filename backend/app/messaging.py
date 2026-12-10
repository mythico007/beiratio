"""Explicitly configured mail delivery and WEG-scoped reminder jobs."""

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import logging

from fastapi import Depends, HTTPException, Query
from sqlalchemy import DateTime, ForeignKey, JSON, String, Text, UniqueConstraint, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from .meter_alerts import alerts_only, evaluate_community

logger = logging.getLogger(__name__)

from .mail_fetch import (  # noqa: E402,F401
    MAX_MAIL_BYTES, MailError, _TextFromHtml, _address, _fetch_protocol_message, _format_original_sender,
    _imap_connect, _imap_messages, _mail_size_error, _original_sender, _parse_mail_message, _plain_body,
    _pop3_connect, _pop3_messages,
)
from .mail_schemas import (  # noqa: E402,F401
    GroupInput, InboxSettingsInput, MailBodyUpdate, MailImportAssignment, MailSettingsInput,
    ProviderInput, ReminderInput, protected_mail_sections,
)
from .mail_graph import _graph_attachments, _graph_json, _graph_messages, _graph_token  # noqa: E402,F401


from .mail_config import _cipher, _load_inbox, _mail_config, provider_status, send_mail  # noqa: E402,F401
from . import mail_import  # noqa: E402
from .mail_import import (  # noqa: E402,F401
    _mail_attachment_documents, _mail_note, _remove_mail_note, _store_mail_attachments, poll_mailbox,
)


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
                        token = mail_import._graph_token(m, db)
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
