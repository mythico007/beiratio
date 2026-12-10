import base64
from datetime import date, datetime, timezone
from email.message import EmailMessage
from io import BytesIO
import json
from uuid import uuid4

import pytest

from app import mail_config, mail_fetch, mail_import, main, messaging
from test_multiweg import multiweg


def test_mail_edit_permissions_local_copy_conflicts_and_scope(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    item = client.post("/api/items", headers=first, json={"title": "Dach", "category": "Allgemein"}).json()
    target = client.post("/api/items", headers=first, json={"title": "Ziel", "category": "Allgemein"}).json()
    with main.SessionLocal() as db:
        linked = main.MailImport(community_id=communities[0], mailbox="mail@example.test",
            message_key="linked", subject="Anfrage", sender="firma@example.test", body="Original",
            work_item_id=item["id"], status="linked")
        unassigned = main.MailImport(community_id=communities[0], mailbox="mail@example.test",
            message_key="unassigned", subject="Offen", sender="firma@example.test", body="Offener Text", status="review")
        foreign = main.MailImport(community_id=communities[1], mailbox="mail@example.test",
            message_key="foreign", subject="Fremd", body="Fremd", status="review")
        db.add_all([linked, unassigned, foreign])
        db.get(main.WorkItem, item["id"]).description = "Vorher" + messaging._mail_note(
            linked.subject, linked.sender, None, linked.body) + "\nNachher"
        db.commit()
        linked_id, unassigned_id, foreign_id = linked.id, unassigned.id, foreign.id
    permissions = client.get("/api/settings", headers=first).json()["permissions"]
    original = json.loads(json.dumps(permissions))
    assert permissions["board"]["mail_imports"]["edit"] is False
    path = f"/api/mail-imports/{linked_id}"
    payload = {"expected_body": "Original", "body": "Bearbeitet"}
    assert client.get("/api/mail-imports/unassigned", headers=board_scope).status_code == 403
    assert client.patch(path, headers=board_scope, json=payload).status_code == 403
    before_item = next(row for row in client.get("/api/items", headers=first).json() if row["id"] == item["id"])
    item_payload = {key: value for key, value in before_item.items() if key not in {"id", "updated_at"}}
    item_payload["description"] = before_item["description"].replace("Original", "Verboten")
    assert client.patch(f"/api/items/{item['id']}", headers=board_scope, json=item_payload).status_code == 409
    item_payload["description"] = before_item["description"].replace("Vorher", "Beschreibung aktualisiert")
    assert client.patch(f"/api/items/{item['id']}", headers=board_scope, json=item_payload).status_code == 200
    try:
        permissions["board"]["mail_imports"].update(view=True, edit=True)
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": permissions}).status_code == 200
        response = client.get("/api/mail-imports/unassigned", headers=board_scope)
        assert response.status_code == 200
        assert [row["id"] for row in response.json()["entries"]] == [unassigned_id]
        assert response.json()["total"] == 1
        assert client.get("/api/settings/messaging", headers=board_scope).status_code == 403
        assert client.patch(f"/api/mail-imports/{foreign_id}", headers=board_scope, json=payload).status_code == 404
        changed = client.patch(path, headers=board_scope, json=payload)
        assert changed.status_code == 200, changed.text
        assert client.patch(path, headers=board_scope, json=payload).status_code == 409
        assert client.patch(path, headers=board_scope, json={"expected_body": "Bearbeitet",
            "body": "Text\n\n--- E-Mail  ---\nBetreff: Fremd\nAbsender: Andere\nText"}).status_code == 422
        with main.SessionLocal() as db:
            description = db.get(main.WorkItem, item["id"]).description
            assert description == "Beschreibung aktualisiert" + messaging._mail_note("Anfrage", "firma@example.test", None, "Bearbeitet") + "\nNachher"
            assert db.get(main.MailImport, linked_id).body == "Bearbeitet"
        assert client.patch(f"/api/mail-imports/{unassigned_id}", headers=board_scope,
                            json={"expected_body": "Offener Text", "body": "Ergänzt"}).status_code == 200
        assigned = client.put(f"/api/settings/mail-imports/{unassigned_id}", headers=board_scope,
                              json={"work_item_id": target["id"]})
        assert assigned.status_code == 200, assigned.text
        assert client.get("/api/mail-imports/unassigned", headers=board_scope).json()["total"] == 0
        assert "Ergänzt" in next(row for row in client.get("/api/items", headers=first).json() if row["id"] == target["id"])["description"]
        permissions["board"]["items"]["edit"] = False
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": permissions}).status_code == 200
        assert client.patch(path, headers=board_scope, json={"expected_body": "Bearbeitet", "body": "Verboten"}).status_code == 403
        assert client.delete(f"/api/settings/mail-imports/{linked_id}", headers=board_scope).status_code == 403
        permissions["board"]["items"]["edit"] = True
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": permissions}).status_code == 200
        with main.SessionLocal() as db:
            db.get(main.WorkItem, item["id"]).description = "Manuell geändert"
            db.commit()
        assert client.patch(path, headers=board_scope, json={"expected_body": "Bearbeitet", "body": "Neu"}).status_code == 409
        with main.SessionLocal() as db:
            assert db.get(main.MailImport, linked_id).body == "Bearbeitet"
    finally:
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": original}).status_code == 200


def test_mail_permission_migration_and_attachment_rights(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    original = client.get("/api/settings", headers=first).json()["permissions"]
    legacy = json.loads(json.dumps(original))
    for role in legacy:
        legacy[role].pop("mail_imports")
    try:
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": original}).status_code == 200
        with main.SessionLocal() as db:
            db.get(main.AppSetting, "permissions").value = json.dumps(legacy)
            db.commit()
        main.seed_database()
        permissions = client.get("/api/settings", headers=first).json()["permissions"]
        assert permissions["admin"]["mail_imports"]["edit"] is True
        assert permissions["board"]["mail_imports"]["view"] is False
        assert permissions["board"]["items"] == original["board"]["items"]
        item = client.post("/api/items", headers=first, json={"title": "Mail", "category": "Allgemein"}).json()
        upload = client.post("/api/documents", headers=first, params={"name": "Anhang.pdf", "category": "Allgemein", "version": "1"},
                             files={"file": ("Anhang.pdf", b"%PDF-test", "application/pdf")})
        assert upload.status_code == 201, upload.text
        doc_id = upload.json()["id"]
        with main.SessionLocal() as db:
            document = db.get(main.Document, doc_id)
            document.work_item_ids = [item["id"]]
            work_item = db.get(main.WorkItem, item["id"])
            work_item.documents.append(document)
            mail = main.MailImport(community_id=communities[0], mailbox="mail@example.test",
                message_key="attachment", subject="Anhang", sender="firma@example.test", body="Text",
                work_item_id=item["id"], status="linked", attachments=["Anhang.pdf"], attachment_document_ids=[doc_id])
            work_item.description = messaging._mail_note(mail.subject, mail.sender, None, mail.body)
            db.add(mail)
            db.commit()
            mail_id = mail.id
        permissions["board"]["mail_imports"].update(view=True, edit=True)
        permissions["board"]["documents"]["edit"] = False
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": permissions}).status_code == 200
        url = f"/api/settings/mail-imports/{mail_id}"
        assert client.delete(url, headers=board_scope).status_code == 403
        with main.SessionLocal() as db:
            assert db.get(main.MailImport, mail_id).work_item_id == item["id"]
            assert doc_id in db.get(main.WorkItem, item["id"]).document_ids
        permissions["board"]["documents"]["edit"] = True
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": permissions}).status_code == 200
        assert client.delete(url, headers=board_scope).status_code == 204
    finally:
        assert client.put("/api/settings/permissions", headers=first, json={"permissions": original}).status_code == 200


def test_groups_reminders_permissions_dedup_and_tenant_revocation(multiweg, monkeypatch):
    client, admin, scopes, communities, board, user_id = multiweg
    first, second, _ = scopes
    assert client.post("/api/groups", headers=board, json={"name": "Nein"}).status_code == 403
    created = client.post("/api/groups", headers=first, json={"name": "Beirat", "user_ids": [user_id]})
    assert created.status_code == 201
    group = created.json()
    assert client.get("/api/groups", headers=second).json() == []
    assert client.put(f"/api/groups/{group['id']}", headers=second, json={"name": "Falsch", "user_ids": []}).status_code == 404
    options = {"enabled": True, "lead_days": 7, "user_ids": [user_id], "group_ids": [group["id"]]}
    monkeypatch.setattr(messaging, "provider_status", lambda _: {"configured": True})
    sent = []
    monkeypatch.setattr(messaging, "send_mail", lambda *args: sent.append(args))
    assert client.put("/api/settings/reminders", headers=first, json=options).status_code == 200
    assert client.put("/api/settings/reminders", headers=second, json=options).status_code == 400
    assert client.post("/api/items", headers=first, json={
        "title": "Frist-Test", "category": "Test", "due_date": date.today().isoformat(),
    }).status_code == 201
    assert client.post("/api/items", headers=second, json={
        "title": "Nicht in der Mail", "category": "Privat", "due_date": date.today().isoformat(),
    }).status_code == 201
    result = client.post("/api/settings/reminders/run", headers=first)
    assert result.status_code == 200
    assert len(sent) == 1 and "Frist-Test" in sent[0][3] and "Nicht in der Mail" not in sent[0][3]
    assert client.post("/api/settings/reminders/run", headers=first).status_code == 200
    assert len(sent) == 1
    assert client.delete(f"/api/groups/{group['id']}", headers=first).status_code == 409
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": communities[1:2]}).status_code == 200
    assert client.post("/api/settings/reminders/run", headers=first).status_code == 200
    assert len(sent) == 1


def test_mail_failures_are_visible_not_success(multiweg, monkeypatch):
    client, _, scopes, _, _, user_id = multiweg
    first = scopes[0]
    monkeypatch.setattr(messaging, "provider_status", lambda _: {"configured": True})
    def failed(*_):
        raise messaging.MailError("Versand abgewiesen")
    monkeypatch.setattr(messaging, "send_mail", failed)
    assert client.put("/api/settings/reminders", headers=first, json={
        "enabled": True, "lead_days": 7, "user_ids": [user_id], "group_ids": [],
    }).status_code == 200
    assert client.post("/api/items", headers=first, json={
        "title": "Test", "category": "Test", "due_date": date.today().isoformat(),
    }).status_code == 201
    response = client.post("/api/settings/reminders/run", headers=first)
    assert response.status_code == 200
    assert response.json()["deliveries"][0]["status"] == "failed"
    assert "abgewiesen" in response.json()["deliveries"][0]["detail"]
    assert client.post("/api/settings/mail-test", headers=first).status_code == 503


def test_mailbox_poll_errors_are_returned_and_persisted_for_admins(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    saved = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "mailbox": "eingang@example.com", "folder": "Inbox",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": False, "default_category": "Allgemein",
        "default_priority": "Mittel", "default_assignee": "",
    })
    assert saved.status_code == 200, saved.text

    def failed(*_):
        raise messaging.MailError("Graph-Verbindung fehlgeschlagen.")
    monkeypatch.setattr(mail_import, "_graph_token", failed)

    result = client.post("/api/settings/mailbox/poll", headers=scope)
    assert result.status_code == 200
    assert result.json()["errors"] == ["Graph-Verbindung fehlgeschlagen."]
    state = client.get("/api/settings/messaging", headers=scope).json()["mailbox_state"]
    assert state["last_error"] == "Graph-Verbindung fehlgeschlagen.", state


def test_community_responses_exclude_and_updates_preserve_mailbox_data(multiweg):
    client, admin, scopes, communities, board, _ = multiweg
    scope = scopes[0]
    saved = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": False, "protocol": "pop3", "mailbox": "eingang@example.com",
        "host": "pop.example.com", "port": 995, "security": "ssl",
        "username": "eingang@example.com", "password": "Mailbox-Test-Password",
    })
    assert saved.status_code == 200, saved.text
    with main.SessionLocal() as db:
        stored = dict(db.get(main.CommunityRecord, communities[0]).data)
    internal = {"mailbox", "mailbox_state", "mailbox_password_encrypted"}
    assert internal <= stored.keys()

    for headers in (admin, board):
        response = client.get("/api/communities", headers=headers)
        assert response.status_code == 200, response.text
        community = next(row for row in response.json() if row["id"] == communities[0])
        assert internal.isdisjoint(community)
        settings = client.get("/api/settings", headers={**headers, "X-Community-ID": str(communities[0])})
        assert settings.status_code == 200, settings.text
        assert internal.isdisjoint(settings.json()["community"])

    details = client.get("/api/settings", headers=scope).json()["community"]
    details.pop("id")
    details["short_name"] = "Postfach-WEG"
    updated = client.put("/api/settings/community", headers=scope, json=details)
    assert updated.status_code == 200, updated.text
    assert updated.json()["community"]["short_name"] == "Postfach-WEG"
    assert internal.isdisjoint(updated.json()["community"])
    with main.SessionLocal() as db:
        remaining = db.get(main.CommunityRecord, communities[0]).data
        assert {key: remaining[key] for key in internal} == {key: stored[key] for key in internal}


def test_mailbox_import_links_by_subject_and_preserves_forwarding_provenance(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    item = client.post("/api/items", headers=scope, json={
        "title": "Heizungswartung", "category": "Allgemein", "number": "WO-42",
    })
    assert item.status_code == 201
    settings = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "mailbox": "eingang@example.com", "folder": "Inbox",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": False, "default_category": "Allgemein",
        "default_priority": "Mittel", "default_assignee": "",
    })
    assert settings.status_code == 200, settings.text
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
    forwarded = {
        "id": "graph-message-42", "internetMessageId": "<message-42@example.com>",
        "subject": "FW: Rückfrage zu WO-42", "from": {"emailAddress": {
            "name": "Weiterleiter", "address": "forwarder@example.com",
        }}, "sender": {"emailAddress": {
            "name": "Weiterleiter", "address": "forwarder@example.com",
        }}, "replyTo": [{"emailAddress": {
            "name": "Familie Höfele", "address": "hoefele@web.de",
        }}], "receivedDateTime": datetime.now(timezone.utc).isoformat(),
        "body": {"contentType": "text", "content":
            "-----Original Message-----\nBitte prüfen."},
    }
    monkeypatch.setattr(mail_import, "_graph_messages", lambda *_: iter([forwarded]))
    result = client.post("/api/settings/mailbox/poll", headers=scope)
    assert result.status_code == 200, result.text
    assert result.json()["linked"] == 1
    imports = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"]
    assert len(imports) == 1
    assert imports[0]["status"] == "linked"
    assert imports[0]["forwarded"] is True
    assert imports[0]["sender"] == "forwarder@example.com"
    assert imports[0]["forwarder"] == "forwarder@example.com"
    assert imports[0]["original_sender"] == '"Familie Höfele" <hoefele@web.de>'
    updated_item = client.get("/api/items", headers=scope).json()[0]
    assert 'Weitergeleitet; ursprünglicher Absender: "Familie Höfele" <hoefele@web.de>' in updated_item["description"]

    duplicate = client.post("/api/settings/mailbox/poll", headers=scope)
    assert duplicate.status_code == 200
    assert duplicate.json()["imported"] == 0


@pytest.mark.parametrize(("body", "expected"), [
    ("-----Ursprüngliche Nachricht-----\nVon: Alice Beispiel <alice@example.com>",
     '"Alice Beispiel" <alice@example.com>'),
    ("---------- Forwarded message ---------\nFrom: Alice Beispiel [mailto:alice@example.com]",
     '"Alice Beispiel" <alice@example.com>'),
    ('-----Ursprüngliche Nachricht-----\nVon "Familie Höfele" <hoefele@web.de <mailto:hoefele@web.de>>',
     '"Familie Höfele" <hoefele@web.de>'),
])
def test_original_sender_is_extracted_from_forwarded_mail_headers(body, expected):
    assert messaging._original_sender(body) == expected


def test_original_sender_uses_reply_to_when_forwarded_body_has_no_from_header():
    assert messaging._original_sender(
        "Weitergeleitete Nachricht\nBitte beachten.", '"Familie Höfele" <hoefele@web.de>',
    ) == '"Familie Höfele" <hoefele@web.de>'


def test_mailbox_import_can_create_unknown_work_items_or_leave_them_for_review(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    settings = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "mailbox": "eingang@example.com", "folder": "Inbox",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": True, "default_category": "Allgemein",
        "default_priority": "Hoch", "default_assignee": "Beirat",
    })
    assert settings.status_code == 200, settings.text
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
    message = {
        "id": "graph-message-99", "internetMessageId": "<message-99@example.com>",
        "subject": "Defektes Ventil WO-99", "from": {"emailAddress": {"address": "hausmeister@example.com"}},
        "sender": {"emailAddress": {"address": "hausmeister@example.com"}},
        "receivedDateTime": datetime.now(timezone.utc).isoformat(),
        "body": {"contentType": "text", "content": "Das Ventil ist undicht."},
    }
    monkeypatch.setattr(mail_import, "_graph_messages", lambda *_: iter([message]))
    result = client.post("/api/settings/mailbox/poll", headers=scope)
    assert result.status_code == 200, result.text
    assert result.json()["created"] == 1
    item = next(row for row in client.get("/api/items", headers=scope).json() if row["number"] == "WO-99")
    assert item["title"] == "Defektes Ventil WO-99"
    assert item["priority"] == "Hoch"
    assert item["assignee"] == "Beirat"
    imported = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
    assert imported["status"] == "created"
    assert imported["work_item_number"] == "WO-99"


def test_mailbox_import_saves_supported_attachments_on_matched_work_item(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    item = client.post("/api/items", headers=scope, json={
        "title": "Leckage prüfen", "category": "Allgemein", "number": "WO-55",
    })
    assert item.status_code == 201
    settings = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "mailbox": "eingang@example.com", "folder": "Inbox",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": False, "default_category": "Allgemein",
        "default_priority": "Mittel", "default_assignee": "",
    })
    assert settings.status_code == 200, settings.text
    content = b"%PDF-1.7 test attachment"
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
    monkeypatch.setattr(mail_import, "_graph_messages", lambda *_: iter([{
        "id": "graph-message-55", "internetMessageId": "<message-55@example.com>",
        "subject": "Leckage WO-55", "from": {"emailAddress": {"address": "technik@example.com"}},
        "receivedDateTime": datetime.now(timezone.utc).isoformat(), "hasAttachments": True,
        "body": {"contentType": "text", "content": "Bitte prüfen."},
    }]))
    monkeypatch.setattr(mail_import, "_graph_attachments", lambda *_: iter([
        {"@odata.type": "#microsoft.graph.fileAttachment", "name": "Leckage.pdf",
         "contentType": "application/pdf", "size": len(content), "contentBytes": base64.b64encode(content).decode()},
        {"@odata.type": "#microsoft.graph.fileAttachment", "name": "unzulässig.exe",
         "contentType": "application/octet-stream", "size": 1, "contentBytes": "eA=="},
    ]))

    result = client.post("/api/settings/mailbox/poll", headers=scope)
    assert result.status_code == 200, result.text
    imported = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
    assert imported["attachments"] == ["Leckage.pdf"]
    assert "Dateityp nicht unterstützt" in imported["detail"]
    with main.SessionLocal() as db:
        document = db.query(main.Document).filter_by(original_filename="Leckage.pdf").one()
        linked_item = db.get(main.WorkItem, item.json()["id"])
        assert document.id in linked_item.document_ids
        assert document.work_item_ids == [linked_item.id]
        assert (main.UPLOAD_DIR / document.filename).read_bytes() == content


@pytest.mark.parametrize("protocol,limit_mib", [("graph", 26), ("imap", 1)])
def test_mailbox_import_accepts_document_limit_and_skips_larger_attachments(multiweg, monkeypatch, protocol, limit_mib):
    client, admin, scopes, _, _, _ = multiweg
    scope = scopes[0]
    original = client.get("/api/settings/document-upload", headers=admin).json()
    assert client.put("/api/settings/document-upload", headers=admin, json={"max_document_mib": limit_mib}).status_code == 200
    try:
        number = f"WO-{uuid4().int % 100000000}"
        item = client.post("/api/items", headers=scope, json={
            "title": "Großer Anhang", "category": "Allgemein", "number": number,
        })
        assert item.status_code == 201
        settings = client.put("/api/settings/mailbox", headers=scope, json={
            "enabled": True, "protocol": protocol, "mailbox": "eingang@example.com", "folder": "Inbox",
            "host": "mail.example.com", "username": "user", "password": "secret",
            "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
            "auto_create_unknown": False, "default_category": "Allgemein",
            "default_priority": "Mittel", "default_assignee": "",
        })
        assert settings.status_code == 200, settings.text
        content = b"x" * (limit_mib * 1024 * 1024)
        if protocol == "imap":
            mime = EmailMessage()
            mime["Subject"] = number
            mime["Message-ID"] = "<large-imap@example.com>"
            mime.set_content("Bitte prüfen.")
            mime.add_attachment(content, maintype="application", subtype="pdf", filename="grenze.pdf")
            parsed = messaging._parse_mail_message(mime.as_bytes(), "imap:56")
            monkeypatch.setattr(mail_import, "_imap_messages", lambda *_: iter([parsed]))
        else:
            monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
            monkeypatch.setattr(mail_import, "_graph_messages", lambda *_: iter([{
                "id": "graph-56", "internetMessageId": "<large-graph@example.com>",
                "subject": number, "hasAttachments": True,
            }]))
            monkeypatch.setattr(mail_import, "_graph_attachments", lambda *_: iter([
                {"@odata.type": "#microsoft.graph.fileAttachment", "name": "zu-gross.pdf",
                 "size": len(content) + 1, "contentBytes": "eA=="},
                {"@odata.type": "#microsoft.graph.fileAttachment", "name": "grenze.pdf",
                 "size": len(content), "contentBytes": base64.b64encode(content).decode()},
                {"@odata.type": "#microsoft.graph.fileAttachment", "name": "zusatz.pdf",
                 "size": 1, "contentBytes": "eA=="},
            ]))
        result = client.post("/api/settings/mailbox/poll", headers=scope)
        assert result.status_code == 200, result.text
        assert result.json()["linked"] == 1
        imported = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
        assert imported["attachments"] == ["grenze.pdf"]
        if protocol == "graph":
            assert "zu-gross.pdf (Größenlimit überschritten)" in imported["detail"]
            assert "zusatz.pdf (Größenlimit überschritten)" in imported["detail"]
        with main.SessionLocal() as db:
            document = db.query(main.Document).filter_by(
                community_id=int(scope["X-Community-ID"]), original_filename="grenze.pdf",
            ).one()
            assert document.work_item_ids == [item.json()["id"]]
            assert (main.UPLOAD_DIR / document.filename).read_bytes() == content
    finally:
        assert client.put("/api/settings/document-upload", headers=admin, json=original).status_code == 200


def test_mail_message_limit_covers_base64_mime_and_rejects_larger_messages(monkeypatch):
    from app.document_limits import MAX_DOCUMENT_BYTES

    encoded = 4 * ((MAX_DOCUMENT_BYTES + 2) // 3)
    assert messaging.MAX_MAIL_BYTES >= encoded + 2 * ((encoded + 75) // 76) + 1024 * 1024
    monkeypatch.setattr(mail_fetch, "MAX_MAIL_BYTES", 100)
    assert messaging._parse_mail_message(b"Subject: Test\r\n\r\n", "imap:1")["subject"] == "Test"
    assert messaging._parse_mail_message(b"x" * 100, "imap:1")
    with pytest.raises(messaging.MailError, match="Importlimit"):
        messaging._parse_mail_message(b"x" * 101, "imap:2")


@pytest.mark.parametrize("protocol", ["imap", "pop3"])
def test_mailbox_rejects_oversized_message_before_download(monkeypatch, protocol):
    class FakeConnection:
        def login(self, *_):
            return "OK", []

        def select(self, *_, **__):
            return "OK", []

        def uid(self, command, *args):
            if command == "search":
                return "OK", [b"1"]
            if "RFC822.SIZE" in args[-1]:
                return "OK", [b"1 (RFC822.SIZE 101)"]
            pytest.fail("Oversized message must not be downloaded")

        def user(self, *_):
            pass

        def pass_(self, *_):
            pass

        def list(self):
            return b"+OK", [b"1 101"], 1

        def uidl(self):
            return b"+OK", [b"1 uid"], 1

        def retr(self, *_):
            pytest.fail("Oversized message must not be downloaded")

        def logout(self):
            pass

        def quit(self):
            pass

    monkeypatch.setattr(mail_fetch, "MAX_MAIL_BYTES", 100)
    monkeypatch.setattr(mail_fetch, f"_{protocol}_connect", lambda *_: FakeConnection())
    config = messaging.InboxSettingsInput(protocol=protocol, host="mail.example.com", username="user")
    fetch = messaging._imap_messages if protocol == "imap" else messaging._pop3_messages
    with pytest.raises(messaging.MailError, match="Importlimit"):
        list(fetch(config, "secret", datetime.now(timezone.utc)))


@pytest.mark.parametrize("legacy", [False, True])
def test_manually_assigned_mail_import_fetches_and_links_attachments(multiweg, monkeypatch, legacy):
    client, _, scopes, communities, board, _ = multiweg
    scope = scopes[0]
    item = client.post("/api/items", headers=scope, json={
        "title": "Eingang prüfen", "category": "Allgemein", "number": "WO-156" if legacy else "WO-56", "description": "Eigene Beschreibung.",
    })
    assert item.status_code == 201
    settings = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "mailbox": "eingang@example.com", "folder": "Inbox",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": False, "default_category": "Allgemein",
        "default_priority": "Mittel", "default_assignee": "",
    })
    assert settings.status_code == 200, settings.text
    content = b"Anhang zum manuell zuzuordnenden Vorgang"
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
    monkeypatch.setattr(mail_import, "_graph_messages", lambda *_: iter([{
        "id": "graph-message-review", "internetMessageId": "<message-review@example.com>",
        "subject": "Rückfrage ohne Nummer", "from": {"emailAddress": {"address": "technik@example.com"}},
        "receivedDateTime": datetime.now(timezone.utc).isoformat(), "hasAttachments": True,
        "body": {"contentType": "text", "content": "Bitte zuordnen."},
    }]))
    monkeypatch.setattr(mail_import, "_graph_attachments", lambda *_: iter([{
        "@odata.type": "#microsoft.graph.fileAttachment", "name": "Rueckfrage.pdf",
        "contentType": "application/pdf", "size": len(content), "contentBytes": base64.b64encode(content).decode(),
    }]))

    assert client.post("/api/settings/mailbox/poll", headers=scope).json()["review"] == 1
    imported_mail = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
    assert imported_mail["attachments"] == []
    assigned = client.put(f"/api/settings/mail-imports/{imported_mail['id']}", headers=scope,
                          json={"work_item_id": item.json()["id"]})
    assert assigned.status_code == 200, assigned.text
    updated = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
    assert updated["attachments"] == ["Rueckfrage.pdf"]
    with main.SessionLocal() as db:
        document = db.query(main.Document).filter_by(community_id=communities[0], original_filename="Rueckfrage.pdf").one()
        assert document.work_item_ids == [item.json()["id"]]
        assert (main.UPLOAD_DIR / document.filename).read_bytes() == content
        document_id = document.id
        entry = db.get(main.MailImport, imported_mail["id"])
        assert entry.attachment_document_ids == [document_id]
        if legacy:
            entry.attachment_document_ids = []
        other = main.MailImport(
            community_id=entry.community_id, mailbox=entry.mailbox, message_key=f"other-{uuid4().hex}",
            subject="Andere E-Mail", sender="other@example.com", body="Unabhängige Nachricht.",
            work_item_id=item.json()["id"], status="linked", graph_id="stored-other-mail",
        )
        db.add(other)
        previous = db.get(main.WorkItem, item.json()["id"])
        other_note = messaging._mail_note(other.subject, other.sender, None, other.body)
        previous.description += other_note
        db.commit()
        other_id = other.id

    target = client.post("/api/items", headers=scope, json={
        "title": "Richtiger Vorgang", "category": "Allgemein", "number": "WO-157" if legacy else "WO-57", "description": "Zielbeschreibung.",
    }).json()
    unrelated = client.post("/api/items", headers=scope, json={
        "title": "Zusätzliche Dokumentverknüpfung", "category": "Allgemein",
    }).json()
    with main.SessionLocal() as db:
        document = db.get(main.Document, document_id)
        document.work_item_ids = [item.json()["id"], unrelated["id"]]
        linked_unrelated = db.get(main.WorkItem, unrelated["id"])
        linked_unrelated.documents.append(document)
        db.commit()
    url = f"/api/settings/mail-imports/{imported_mail['id']}"
    listed = client.get(f"/api/items/{item.json()['id']}/mail-imports", headers=scope)
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} >= {imported_mail["id"]}
    assert client.get(f"/api/items/{item.json()['id']}/mail-imports", headers=scopes[1]).status_code == 404
    assert client.delete(url, headers=board).status_code == 403
    assert client.delete(url, headers=scopes[1]).status_code == 404
    foreign = client.post("/api/items", headers=scopes[1], json={"title": "Andere WEG", "category": "Allgemein"}).json()
    assert client.put(url, headers=scope, json={"work_item_id": foreign["id"]}).status_code == 404

    def offline(*_):
        raise messaging.MailError("Postfach ist nicht erreichbar.")
    monkeypatch.setattr(mail_import, "_graph_token", offline)
    assert client.put(url, headers=scope, json={"work_item_id": item.json()["id"]}).status_code == 200
    records = client.get("/api/items", headers=scope).json()
    assert next(row for row in records if row["id"] == item.json()["id"])["description"].count("Bitte zuordnen.") == 1
    with monkeypatch.context() as patch:
        def failed_commit(*_):
            raise RuntimeError("Commit fehlgeschlagen.")
        patch.setattr(main.Session, "commit", failed_commit)
        with pytest.raises(RuntimeError, match="Commit fehlgeschlagen"):
            client.put(url, headers=scope, json={"work_item_id": target["id"]})
    with main.SessionLocal() as db:
        assert db.get(main.MailImport, imported_mail["id"]).work_item_id == item.json()["id"]
        assert document_id in db.get(main.WorkItem, item.json()["id"]).document_ids
        assert db.get(main.WorkItem, target["id"]).description == "Zielbeschreibung."
        assert document_id not in db.get(main.WorkItem, target["id"]).document_ids
    moved = client.put(url, headers=scope, json={"work_item_id": target["id"]})
    assert moved.status_code == 200, moved.text
    with main.SessionLocal() as db:
        previous = db.get(main.WorkItem, item.json()["id"])
        current = db.get(main.WorkItem, target["id"])
        document = db.get(main.Document, document_id)
        assert previous.description == "Eigene Beschreibung." + other_note
        assert "Bitte zuordnen." in current.description and current.description.startswith("Zielbeschreibung.")
        assert document_id not in previous.document_ids and document_id in current.document_ids
        assert set(document.work_item_ids) == {target["id"], unrelated["id"]}
        assert db.get(main.MailImport, imported_mail["id"]).attachment_document_ids == [document_id]
    removed = client.delete(url, headers=scope)
    assert removed.status_code == 204, removed.text
    assert client.delete(url, headers=scope).status_code == 204
    with main.SessionLocal() as db:
        entry = db.get(main.MailImport, imported_mail["id"])
        document = db.get(main.Document, document_id)
        assert entry.work_item_id is None and entry.status == "review" and entry.body == "Bitte zuordnen."
        assert entry.attachment_document_ids == [document_id]
        assert document.work_item_ids == [unrelated["id"]]
        assert document_id not in db.get(main.WorkItem, target["id"]).document_ids
        assert db.get(main.WorkItem, target["id"]).description == "Zielbeschreibung."
        assert (main.UPLOAD_DIR / document.filename).read_bytes() == content
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: "test-token")
    assert client.post("/api/settings/mailbox/poll", headers=scope).json()["imported"] == 0
    monkeypatch.setattr(mail_import, "_graph_token", offline)
    reassigned = client.put(url, headers=scope, json={"work_item_id": item.json()["id"]})
    assert reassigned.status_code == 200, reassigned.text
    with main.SessionLocal() as db:
        assert db.get(main.WorkItem, item.json()["id"]).description.count("Bitte zuordnen.") == 1
        assert set(db.get(main.Document, document_id).work_item_ids) == {item.json()["id"], unrelated["id"]}
        assert db.query(main.Document).filter_by(community_id=communities[0], original_filename="Rueckfrage.pdf").count() == 1
    other_url = f"/api/settings/mail-imports/{other_id}"
    assert client.put(other_url, headers=scope, json={"work_item_id": target["id"]}).status_code == 200
    assert client.delete(other_url, headers=scope).status_code == 204
    assert client.put(other_url, headers=scope, json={"work_item_id": item.json()["id"]}).status_code == 200


def test_mail_assignment_preserves_modified_text_and_ambiguous_legacy_attachments(multiweg):
    client, _, scopes, communities, _, _ = multiweg
    scope = scopes[0]
    old = client.post("/api/items", headers=scope, json={"title": "Alt", "category": "Allgemein"}).json()
    target = client.post("/api/items", headers=scope, json={"title": "Neu", "category": "Allgemein"}).json()
    with main.SessionLocal() as db:
        entry = main.MailImport(
            community_id=communities[0], mailbox="test@example.com", message_key=f"legacy-{uuid4().hex}",
            subject="Anfrage", sender="test@example.com", body="Originaler Text.",
            work_item_id=old["id"], status="linked", attachments=[],
        )
        db.add(entry)
        db.flush()
        import_id = entry.id
        db.get(main.WorkItem, old["id"]).description = messaging._mail_note(
            entry.subject, entry.sender, None, "Nachträglich bearbeiteter Text.")
        db.commit()
    url = f"/api/settings/mail-imports/{import_id}"
    assert client.delete(url, headers=scope).status_code == 409
    with main.SessionLocal() as db:
        entry = db.get(main.MailImport, import_id)
        assert entry.work_item_id == old["id"]
        assert "Nachträglich bearbeiteter Text." in db.get(main.WorkItem, old["id"]).description
        db.get(main.WorkItem, old["id"]).description = messaging._mail_note(entry.subject, entry.sender, None, entry.body)
        entry.attachments = ["Anfrage.pdf"]
        for _ in range(2):
            document = main.Document(
                community_id=communities[0], name="Anfrage.pdf", original_filename="Anfrage.pdf",
                filename=f"{uuid4().hex}.pdf", uploaded_by="E-Mail-Import", notes="E-Mail-Anhang: Anfrage",
                work_item_ids=[old["id"]],
            )
            db.add(document)
            db.get(main.WorkItem, old["id"]).documents.append(document)
        db.commit()
    response = client.put(url, headers=scope, json={"work_item_id": target["id"]})
    assert response.status_code == 409
    assert "nicht eindeutig" in response.json()["detail"]
    with main.SessionLocal() as db:
        assert db.get(main.MailImport, import_id).work_item_id == old["id"]
        assert len(db.get(main.WorkItem, old["id"]).document_ids) == 2
        assert db.get(main.WorkItem, target["id"]).document_ids == []


@pytest.mark.parametrize(("protocol", "port"), [("imap", 993), ("pop3", 995)])
def test_imap_and_pop3_imports_use_encrypted_credentials_and_link_messages(multiweg, monkeypatch, protocol, port):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    number = "WO-73" if protocol == "imap" else "WO-75"
    item = client.post("/api/items", headers=scope, json={
        "title": f"{protocol.upper()}-Vorgang", "category": "Allgemein", "number": number,
    })
    assert item.status_code == 201
    password = "mailbox-secret-test"
    saved = client.put("/api/settings/mailbox", headers=scope, json={
        "enabled": True, "protocol": protocol, "mailbox": "eingang@example.com",
        "host": "mail.example.com", "port": port, "security": "ssl",
        "username": "eingang@example.com", "password": password, "folder": "INBOX",
        "subject_pattern": r"\b(?P<number>WO-\d+)\b", "poll_interval_minutes": 5,
        "auto_create_unknown": False, "default_category": "Allgemein",
        "default_priority": "Mittel", "default_assignee": "",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["inbox"]["password_configured"] is True
    assert saved.json()["inbox"]["password"] == ""
    community_id = int(scope["X-Community-ID"])
    with main.SessionLocal() as db:
        community = db.get(main.CommunityRecord, community_id)
        assert password not in json.dumps(community.data)
        assert community.data["mailbox_password_encrypted"] != password

    content = b"mail attachment"
    message = {
        "id": f"{protocol}:uid-73", "internetMessageId": "<uid-73@example.com>",
        "subject": f"Rückfrage {number} ({protocol})",
        "from": {"emailAddress": {"name": "Technik", "address": "technik@example.com"}},
        "sender": {"emailAddress": {"name": "Technik", "address": "technik@example.com"}},
        "receivedDateTime": datetime.now(timezone.utc).isoformat(),
        "body": {"contentType": "text", "content": "Bitte prüfen."},
        "hasAttachments": True,
        "_attachments": [{
            "@odata.type": "#microsoft.graph.fileAttachment", "name": f"{protocol}.pdf",
            "contentType": "application/pdf", "size": len(content),
            "contentBytes": base64.b64encode(content).decode(),
        }],
    }

    def fetch(config, stored_password, _since):
        assert config.protocol == protocol
        assert (config.host, config.port, config.security, config.username) == (
            "mail.example.com", port, "ssl", "eingang@example.com",
        )
        assert stored_password == password
        return iter([message])

    fetcher = messaging._imap_messages if protocol == "imap" else messaging._pop3_messages
    monkeypatch.setattr(mail_import, fetcher.__name__, fetch)
    monkeypatch.setattr(mail_import, "_graph_token", lambda *_: pytest.fail("Graph must not be used"))
    result = client.post("/api/settings/mailbox/poll", headers=scope)
    assert result.status_code == 200, result.text
    assert result.json()["linked"] == 1
    imported = client.get("/api/settings/messaging", headers=scope).json()["mail_imports"][0]
    assert imported["attachments"] == [f"{protocol}.pdf"]
    with main.SessionLocal() as db:
        document = db.query(main.Document).filter_by(original_filename=f"{protocol}.pdf").one()
        assert document.work_item_ids == [item.json()["id"]]
        assert (main.UPLOAD_DIR / document.filename).read_bytes() == content
        imported_mail = db.query(main.MailImport).filter_by(community_id=community_id).one()
        assert imported_mail.source_protocol == protocol


def test_mail_message_parser_extracts_body_and_mime_attachment():
    message = EmailMessage()
    message["From"] = "Example Sender <sender@example.com>"
    message["Sender"] = "forwarder@example.com"
    message["Reply-To"] = "Familie Höfele <hoefele@web.de>"
    message["Subject"] = "FW: Vorgang WO-74"
    message["Message-ID"] = "<mime-message@example.com>"
    message["Date"] = "Fri, 27 Nov 2026 10:00:00 +0000"
    message.set_content("Bitte prüfen.")
    message.add_attachment(b"%PDF-test", maintype="application", subtype="pdf", filename="bericht.pdf")

    parsed = messaging._parse_mail_message(message.as_bytes(), "imap:1234")

    assert parsed["internetMessageId"] == "<mime-message@example.com>"
    assert parsed["subject"] == "FW: Vorgang WO-74"
    assert parsed["from"]["emailAddress"]["address"] == "sender@example.com"
    assert parsed["sender"]["emailAddress"]["address"] == "forwarder@example.com"
    assert parsed["replyTo"] == [{"emailAddress": {
        "name": "Familie Höfele", "address": "hoefele@web.de",
    }}]
    assert parsed["receivedDateTime"] == "2026-11-27T10:00:00+00:00"
    assert messaging._plain_body(parsed["body"]) == "Bitte prüfen."
    assert base64.b64decode(parsed["_attachments"][0]["contentBytes"]) == b"%PDF-test"


def test_imap_fetch_is_read_only_and_uses_body_peek(monkeypatch):
    message = EmailMessage()
    message["From"] = "sender@example.com"
    message["Subject"] = "WO-76"
    message["Message-ID"] = "<imap-76@example.com>"
    message.set_content("IMAP-Inhalt")
    raw = message.as_bytes()

    class FakeImap:
        def __init__(self):
            self.fetches = []
            self.logged_out = False

        def login(self, username, password):
            assert (username, password) == ("user", "secret")
            return "OK", []

        def select(self, folder, readonly=False):
            assert folder == "INBOX" and readonly is True
            return "OK", [b"1"]

        def uid(self, command, *args):
            self.fetches.append((command, args))
            if command == "search":
                return "OK", [b"76"]
            if "RFC822.SIZE" in args[-1]:
                return "OK", [b"76 (RFC822.SIZE 1024)"]
            return "OK", [(b"76 (UID 76 BODY[])", raw), b")"]

        def logout(self):
            self.logged_out = True
            return "BYE", []

    connection = FakeImap()
    monkeypatch.setattr(mail_fetch, "_imap_connect", lambda *_: connection)
    config = messaging.InboxSettingsInput(
        protocol="imap", host="mail.example.com", username="user", folder="INBOX",
    )
    imported = list(messaging._imap_messages(config, "secret", datetime.now(timezone.utc)))
    assert imported[0]["id"] == "imap:76"
    assert imported[0]["subject"] == "WO-76"
    assert any("BODY.PEEK[]" in args[-1] for command, args in connection.fetches if command == "fetch")
    assert connection.logged_out is True


def test_pop3_fetch_uses_uidl_and_never_deletes_messages(monkeypatch):
    message = EmailMessage()
    message["From"] = "sender@example.com"
    message["Subject"] = "WO-77"
    message["Message-ID"] = "<pop-77@example.com>"
    message.set_content("POP3-Inhalt")
    raw = message.as_bytes()

    class FakePop3:
        def __init__(self):
            self.quit_called = False

        def user(self, username):
            assert username == "user"

        def pass_(self, password):
            assert password == "secret"

        def list(self):
            return b"+OK", [f"1 {len(raw)}".encode()], len(raw)

        def uidl(self):
            return b"+OK", [b"1 stable-uid"], 1

        def retr(self, number):
            assert number == 1
            return b"+OK", raw.split(b"\r\n"), len(raw)

        def dele(self, _number):
            pytest.fail("POP3 import must not delete messages")

        def quit(self):
            self.quit_called = True
            return b"+OK"

    connection = FakePop3()
    monkeypatch.setattr(mail_fetch, "_pop3_connect", lambda *_: connection)
    config = messaging.InboxSettingsInput(
        protocol="pop3", host="mail.example.com", username="user",
    )
    imported = list(messaging._pop3_messages(config, "secret", datetime.now(timezone.utc)))
    assert imported[0]["id"] == "pop3:stable-uid"
    assert imported[0]["internetMessageId"] == "<pop-77@example.com>"
    assert connection.quit_called is True


def test_smtp_authenticates_only_after_starttls_and_surfaces_refusal(monkeypatch):
    import pytest
    monkeypatch.setattr(mail_config, "provider_status", lambda _: {
        "configured": True, "provider": "smtp", "sender": "sender@example.com",
    })
    for key, value in {"SMTP_HOST": "mail.example.com", "SMTP_USER": "sender", "SMTP_PASSWORD": "test",
                       "SMTP_PORT": "587", "SMTP_TLS": "starttls"}.items():
        monkeypatch.setenv(key, value)
    calls = []
    class SMTP:
        def __init__(self, host, port, **kwargs):
            assert host == "mail.example.com" and port == 587
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def starttls(self, **kwargs): calls.append("tls")
        def login(self, *_):
            assert calls == ["tls"]
            calls.append("login")
        def send_message(self, message):
            assert calls == ["tls", "login"]
            assert message["To"] == "recipient@example.com"
            return {"recipient@example.com": (550, b"rejected")}
    monkeypatch.setattr(mail_config.smtplib, "SMTP", SMTP)
    with pytest.raises(messaging.MailError, match="abgewiesen"):
        messaging.send_mail(main, "recipient@example.com", "Test", "Nachricht")


def test_smtp_settings_are_encrypted_and_ssl_is_supported(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    response = client.put("/api/settings/mail-config", headers=scopes[0], json={
        "provider": "smtp", "sender": "sender@example.com", "smtp_host": "mail.example.com",
        "smtp_port": 465, "smtp_security": "ssl", "smtp_username": "sender",
        "smtp_password": "private-smtp-password", "graph_tenant_id": "",
        "graph_client_id": "", "graph_client_secret": "",
    })
    assert response.status_code == 200
    assert response.json()["smtp_configured"] is True
    assert "private-smtp-password" not in response.text
    with main.SessionLocal() as db:
        stored = db.get(main.AppSetting, "mail_config").value
        assert "private-smtp-password" not in stored

    calls = []
    class SMTPSSL:
        def __init__(self, host, port, **kwargs):
            assert (host, port) == ("mail.example.com", 465)
            calls.append("connect")
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def login(self, username, password):
            assert (username, password) == ("sender", "private-smtp-password")
            calls.append("login")
        def send_message(self, message):
            assert message["To"] == "recipient@example.com"
            calls.append("send")
            return {}
    monkeypatch.setattr(mail_config.smtplib, "SMTP_SSL", SMTPSSL)
    messaging.send_mail(main, "recipient@example.com", "Test", "Nachricht")
    assert calls == ["connect", "login", "send"]


def test_user_edit_deactivate_reactivate_and_delete(multiweg):
    client, admin, _, _, _, _ = multiweg
    email = f"editable-{uuid4().hex}@example.com"
    created = client.post("/api/users", headers=admin, json={
        "name": "Vorher", "email": email, "password": "Initial-User-Password-1", "role": "viewer",
    })
    assert created.status_code == 201
    user_id = created.json()["id"]
    old_token = client.post("/api/auth/login", json={
        "email": email, "password": "Initial-User-Password-1",
    }).json()["access_token"]
    new_email = f"renamed-{uuid4().hex}@example.com"
    updated = client.patch(f"/api/users/{user_id}", headers=admin, json={
        "name": "Nachher", "email": new_email, "role": "board",
        "password": "Changed-User-Password-2",
    })
    assert updated.status_code == 200
    assert (updated.json()["name"], updated.json()["role"]) == ("Nachher", "board")
    assert client.post("/api/auth/login", json={
        "email": email, "password": "Initial-User-Password-1",
    }).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
    token = client.post("/api/auth/login", json={
        "email": new_email, "password": "Changed-User-Password-2",
    }).json()["access_token"]
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"active": False}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"active": True}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.delete(f"/api/users/{user_id}", headers=admin).status_code == 204
    assert all(row["id"] != user_id for row in client.get("/api/users", headers=admin).json())


def test_graph_requests_scoped_token_and_sends_mail(monkeypatch):
    monkeypatch.setattr(mail_config, "provider_status", lambda _: {
        "configured": True, "provider": "graph", "sender": "sender@example.com",
    })
    monkeypatch.setattr(mail_config, "_mail_config", lambda *_, **__: {
        "provider": "graph", "sender": "sender@example.com",
        "graph_tenant_id": "00000000-0000-0000-0000-000000000001",
        "graph_client_id": "client", "graph_client_secret": "secret",
    })
    for key, value in {"GRAPH_TENANT_ID": "00000000-0000-0000-0000-000000000001",
                       "GRAPH_CLIENT_ID": "client", "GRAPH_CLIENT_SECRET": "secret"}.items():
        monkeypatch.setenv(key, value)
    calls = []
    class Response(BytesIO):
        status = 202
    def urlopen(request, **kwargs):
        calls.append(request)
        if len(calls) == 1:
            assert request.full_url.startswith("https://login.microsoftonline.com/")
            assert b"client_credentials" in request.data and b".default" in request.data
            return Response(b'{"access_token":"test-access"}')
        assert request.full_url == "https://graph.microsoft.com/v1.0/users/sender%40example.com/sendMail"
        assert request.get_header("Authorization") == "Bearer test-access"
        assert json.loads(request.data)["message"]["toRecipients"][0]["emailAddress"]["address"] == "recipient@example.com"
        return Response()
    monkeypatch.setattr(mail_config, "urlopen", urlopen)
    messaging.send_mail(main, "recipient@example.com", "Test", "Nachricht")
    assert len(calls) == 2
