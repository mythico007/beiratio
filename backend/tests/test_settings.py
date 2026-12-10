from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
import json
import zipfile
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import main, onedrive
from app.main import app


@pytest.fixture
def settings_session():
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={
            "email": "admin@example.com", "password": "Admin-Test-Password-1",
        })
        admin = {"Authorization": f"Bearer {response.json()['access_token']}"}
        community_id = client.get("/api/communities", headers=admin).json()[0]["id"]
        admin["X-Community-ID"] = str(community_id)
        headers = {"admin": admin}
        for role in ("board", "viewer"):
            email = f"{role}-{uuid4().hex}@example.com"
            assert client.post("/api/users", headers=admin, json={
                "name": role, "email": email, "role": role, "password": "Settings-Test-Password-1",
                "community_ids": [community_id],
            }).status_code == 201
            login = client.post("/api/auth/login", json={"email": email, "password": "Settings-Test-Password-1"})
            headers[role] = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Community-ID": str(community_id)}
        original = client.get("/api/settings", headers=admin).json()
        try:
            yield client, headers, original
        finally:
            assert client.put("/api/settings/item-statuses", headers=admin, json={"item_statuses": original["item_statuses"], "item_status_colors": original["item_status_colors"], "item_filters": original["item_filters"]}).status_code == 200
            assert client.put("/api/settings/item-categories", headers=admin, json={"item_categories": original["item_categories"]}).status_code == 200
            assert client.put("/api/settings/categories", headers=admin, json={"categories": original["categories"]}).status_code == 200
            assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original["permissions"]}).status_code == 200
            assert client.put("/api/settings/trades", headers=admin, json={"trades": original["trades"]}).status_code == 200
            assert client.put("/api/settings/community", headers=admin, json={key: value for key, value in original["community"].items() if key != "id"}).status_code == 200


def test_item_categories_are_shared_validated_and_preserve_existing_assignments(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/item-categories"
    assert client.put(url, headers=headers["viewer"], json={"item_categories": ["Test"]}).status_code == 403
    created = client.post("/api/items", headers=headers["board"], json={"title": "Altbestand", "category": "Frühere Kategorie"})
    assert created.status_code == 201
    response = client.put(url, headers=headers["board"], json={"item_categories": [" Instandhaltung ", "Versicherung"]})
    assert response.status_code == 200
    settings = client.get("/api/settings", headers=headers["viewer"]).json()
    assert settings["item_categories"] == ["Instandhaltung", "Versicherung"]
    assert settings["categories"] == original["categories"]
    for values in ([], [" "], ["Test", "test"], ["x" * 101], ["Test"] * 101):
        assert client.put(url, headers=headers["admin"], json={"item_categories": values}).status_code == 422
    records = client.get("/api/items", headers=headers["board"]).json()
    assert next(item for item in records if item["id"] == created.json()["id"])["category"] == "Frühere Kategorie"
    audit = client.get("/api/audit", headers=headers["admin"]).json()
    assert any(entry["entity"] == "settings" and '"item_categories"' in entry["details"] for entry in audit)


def test_community_selector_display_is_admin_configurable(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/community-selector-display"
    original_display = original["community_selector_display"]
    try:
        for role in ("board", "viewer"):
            assert client.put(url, headers=headers[role], json={
                "community_selector_display": "both",
            }).status_code == 403
        for display in ("short", "long", "both"):
            response = client.put(url, headers=headers["admin"], json={
                "community_selector_display": display,
            })
            assert response.status_code == 200
            assert response.json()["community_selector_display"] == display
            assert client.get("/api/settings", headers=headers["viewer"]).json()[
                "community_selector_display"
            ] == display
        assert client.put(url, headers=headers["admin"], json={
            "community_selector_display": "short_name",
        }).status_code == 422
    finally:
        assert client.put(url, headers=headers["admin"], json={
            "community_selector_display": original_display,
        }).status_code == 200


def test_community_deactivation_export_and_deletion_flow(settings_session):
    client, headers, _ = settings_session
    name = f"Löschtest-{uuid4().hex[:8]}"
    created = client.post("/api/communities", headers=headers["admin"], json={"name": name})
    assert created.status_code == 201
    community_id = created.json()["id"]
    community_headers = {**headers["admin"], "X-Community-ID": str(community_id)}
    work_item = client.post("/api/items", headers=community_headers, json={
        "title": "Exportierter Vorgang", "category": "Allgemein",
    })
    assert work_item.status_code == 201
    from app import main

    document_filename = f"{uuid4().hex}.pdf"
    photo_filename = f"{uuid4().hex}.jpg"
    (main.UPLOAD_DIR / document_filename).write_bytes(b"weg-delete-document")
    (main.UPLOAD_DIR / photo_filename).write_bytes(b"weg-delete-meter-photo")
    with main.SessionLocal() as db:
        document = main.Document(
            community_id=community_id, name="Löschtest-Dokument", filename=document_filename,
            original_filename="Löschtest.pdf", content_type="application/pdf", uploaded_by="test@example.com",
        )
        db.add(document)
        db.flush()
        item = db.get(main.WorkItem, work_item.json()["id"])
        item.documents.append(document)

        contact = main.AddressContact(
            community_id=community_id, kind="owners", uid=f"delete-{uuid4().hex}", vcard="BEGIN:VCARD\nEND:VCARD",
        )
        db.add(contact)
        db.flush()
        unit = main.CommunityUnit(community_id=community_id, number="DEL-1", owner_contact_id=contact.id)
        db.add(unit)
        db.flush()
        contact.unit_id = unit.id
        contact_id = contact.id

        first_meter = main.Meter(
            community_id=community_id, name="Löschtest-Zähler alt", meter_number=f"DEL-{uuid4().hex}",
            meter_type="Wasser",
        )
        db.add(first_meter)
        db.flush()
        replacement_meter = main.Meter(
            community_id=community_id, name="Löschtest-Zähler neu", meter_number=f"DEL-{uuid4().hex}",
            meter_type="Wasser", replaces_meter_id=first_meter.id,
        )
        db.add(replacement_meter)
        db.flush()
        reading = main.MeterReading(
            community_id=community_id, meter_id=replacement_meter.id, reading_date=date(2025, 1, 1),
            value=Decimal("10"), created_by="test@example.com",
            photos=[main.MeterReadingPhoto(
                filename=photo_filename, original_filename="stand.jpg", content_type="image/jpeg",
            )],
        )
        db.add(reading)

        mail_import = main.MailImport(
            community_id=community_id, mailbox="eingang@example.com",
            message_key=f"<delete-{uuid4().hex}@example.com>",
            subject="Zu löschender Import", work_item_id=item.id,
            body="Dieser Import gehört zur gelöschten WEG.",
        )
        db.add(mail_import)

        shared_contractor = main.Contractor(
            name=f"Geteilter Betrieb {uuid4().hex[:8]}", trade="Sonstiges", trades=["Sonstiges"],
            memberships=[
                main.ContractorCommunity(community_id=community_id),
                main.ContractorCommunity(community_id=int(headers["admin"]["X-Community-ID"])),
            ],
        )
        db.add(shared_contractor)
        db.commit()
        shared_contractor_id = shared_contractor.id
        document_id = document.id
        unit_id = unit.id
        meter_ids = [first_meter.id, replacement_meter.id]
        reading_id = reading.id
        mail_import_id = mail_import.id

    viewer_email = f"inactive-{uuid4().hex}@example.com"
    assert client.post("/api/users", headers=headers["admin"], json={
        "name": "Inaktiver WEG-Nutzer", "email": viewer_email, "role": "viewer",
        "password": "Settings-Test-Password-1", "community_ids": [community_id],
    }).status_code == 201
    login = client.post("/api/auth/login", json={
        "email": viewer_email, "password": "Settings-Test-Password-1",
    })
    viewer_headers = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Community-ID": str(community_id),
    }

    assert client.get("/api/settings/data-export?for_deletion=true", headers=community_headers).status_code == 409
    assert client.request("DELETE", f"/api/communities/{community_id}", headers=headers["admin"], json={
        "confirmation_name": name, "export_token": "0" * 43,
    }).status_code == 409
    deactivated = client.put(f"/api/communities/{community_id}/status", headers=headers["admin"], json={"active": False})
    assert deactivated.status_code == 200
    assert deactivated.json()["active"] is False
    assert community_id in {entry["id"] for entry in client.get("/api/communities", headers=headers["admin"]).json()}
    assert community_id not in {entry["id"] for entry in client.get("/api/communities", headers=viewer_headers).json()}
    assert client.get("/api/items", headers=viewer_headers).status_code == 403
    assert client.put(f"/api/communities/{community_id}/status", headers=headers["viewer"], json={"active": True}).status_code == 403

    exported = client.get("/api/settings/data-export?for_deletion=true", headers=community_headers)
    assert exported.status_code == 200
    token = exported.headers["X-Community-Delete-Export"]
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert any(item["data"]["title"] == "Exportierter Vorgang" for item in manifest["records"]["items"])
    assert any(item["data"]["name"] == "Löschtest-Dokument" for item in manifest["records"]["documents"])
    assert len(manifest["meter_photos"]) == 1

    assert client.post("/api/items", headers=community_headers, json={
        "title": "Nach Export geändert", "category": "Allgemein",
    }).status_code == 201
    stale = client.request("DELETE", f"/api/communities/{community_id}", headers=headers["admin"], json={
        "confirmation_name": name, "export_token": token,
    })
    assert stale.status_code == 409

    fresh_export = client.get("/api/settings/data-export?for_deletion=true", headers=community_headers)
    assert fresh_export.status_code == 200
    token = fresh_export.headers["X-Community-Delete-Export"]
    wrong_name = client.request("DELETE", f"/api/communities/{community_id}", headers=headers["admin"], json={
        "confirmation_name": name.lower(), "export_token": token,
    })
    assert wrong_name.status_code == 400
    deleted = client.request("DELETE", f"/api/communities/{community_id}", headers=headers["admin"], json={
        "confirmation_name": name, "export_token": token,
    })
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "cleanup_warnings": []}
    assert community_id not in {entry["id"] for entry in client.get("/api/communities", headers=headers["admin"]).json()}
    assert not (main.UPLOAD_DIR / document_filename).exists()
    assert not (main.UPLOAD_DIR / photo_filename).exists()
    assert client.get("/api/history/verify", headers=headers["admin"]).json()["chain_valid"] is True
    with main.SessionLocal() as db:
        assert db.get(main.Document, document_id) is None
        assert db.get(main.CommunityUnit, unit_id) is None
        assert db.get(main.AddressContact, contact_id) is None
        assert db.get(main.MeterReading, reading_id) is None
        assert db.get(main.MailImport, mail_import_id) is None
        assert all(db.get(main.Meter, meter_id) is None for meter_id in meter_ids)
        shared = db.get(main.Contractor, shared_contractor_id)
        assert shared is not None
        assert shared.community_ids == [int(headers["admin"]["X-Community-ID"])]


def test_item_statuses_are_shared_validated_and_preserve_existing_assignments(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/item-statuses"
    assert client.put(url, headers=headers["viewer"], json={"item_statuses": ["Test"]}).status_code == 403
    created = client.post("/api/items", headers=headers["board"], json={
        "title": "Statusbestand", "category": "Instandhaltung", "status": "Wartet auf Rückmeldung",
    })
    assert created.status_code == 201
    response = client.put(url, headers=headers["board"], json={
        "item_statuses": ["In Arbeit", "Offen", "Erledigt"],
    })
    assert response.status_code == 200
    settings = client.get("/api/settings", headers=headers["viewer"]).json()
    assert settings["item_statuses"] == ["In Arbeit", "Offen", "Erledigt"]
    assert settings["item_categories"] == original["item_categories"]
    default_status_item = client.post("/api/items", headers=headers["board"], json={
        "title": "Neuer Standardstatus", "category": "Instandhaltung",
    })
    assert default_status_item.status_code == 201
    assert default_status_item.json()["status"] == "In Arbeit"
    records = client.get("/api/items", headers=headers["board"]).json()
    assert next(item for item in records if item["id"] == created.json()["id"])["status"] == "Wartet auf Rückmeldung"
    for values in ([], [" "], ["Test", "test"], ["x" * 101], ["Test"] * 101):
        assert client.put(url, headers=headers["admin"], json={"item_statuses": values}).status_code == 422
    audit = client.get("/api/audit", headers=headers["admin"]).json()
    assert any(entry["entity"] == "settings" and '"item_statuses"' in entry["details"] for entry in audit)


def test_item_status_colors_are_persisted_and_validated(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/item-statuses"
    colors = {"Offen": {"background": "#123456", "text": "#abcdef"},
              "Früherer Status": {"background": "#FFFFFF", "text": "#000000"}}
    payload = {"item_statuses": ["Offen", "Erledigt"], "item_status_colors": colors}
    assert client.put(url, headers=headers["viewer"], json=payload).status_code == 403
    assert client.put(url, headers=headers["board"], json=payload).json()["item_status_colors"] == colors
    assert client.get("/api/settings", headers=headers["viewer"]).json()["item_status_colors"] == colors
    assert client.put(url, headers=headers["admin"], json={"item_statuses": ["Erledigt"]}).status_code == 200
    assert client.get("/api/settings", headers=headers["admin"]).json()["item_status_colors"] == colors
    for bad_color in ("red", "#fff", "#12345g", "#123456; color:red"):
        invalid = {"item_statuses": ["Offen"], "item_status_colors": {"Offen": {"background": bad_color, "text": "#000000"}}}
        assert client.put(url, headers=headers["admin"], json=invalid).status_code == 422
    settings = client.get("/api/settings", headers=headers["admin"]).json()
    assert settings["item_statuses"] == ["Erledigt"]
    assert settings["item_status_colors"] == colors
    assert client.put(url, headers=headers["board"], json={"item_statuses": original["item_statuses"], "item_status_colors": {}}).status_code == 200
    assert client.get("/api/settings", headers=headers["viewer"]).json()["item_status_colors"] == {}


def test_item_status_filter_settings_validate_and_preserve_legacy_statuses(settings_session):
    client, headers, _ = settings_session
    url = "/api/settings/item-statuses"
    payload = {"item_statuses": ["Offen", "Erledigt"], "item_filters": [
        {"name": "  Prüfung & Rückfrage  ", "statuses": [" Offen ", "Altstatus"]},
    ]}
    assert client.put(url, headers=headers["viewer"], json=payload).status_code == 403
    response = client.put(url, headers=headers["board"], json=payload)
    assert response.status_code == 200
    filters = [{"name": "Prüfung & Rückfrage", "statuses": ["Offen", "Altstatus"]}]
    assert response.json()["item_filters"] == filters
    assert client.get("/api/settings", headers=headers["viewer"]).json()["item_filters"] == filters

    assert client.put(url, headers=headers["admin"], json={"item_statuses": ["Erledigt"]}).status_code == 200
    assert client.get("/api/settings", headers=headers["admin"]).json()["item_filters"] == filters
    invalid_groups = [
        [{"name": "", "statuses": ["Offen"]}],
        [{"name": "x" * 101, "statuses": ["Offen"]}],
        [{"name": "Test", "statuses": []}],
        [{"name": "Test", "statuses": ["Offen", "offen"]}],
        [{"name": "Test", "statuses": [" "]}],
        [{"name": "Test", "statuses": ["x" * 101]}],
        [{"name": "Test", "statuses": ["Offen"]}, {"name": " test ", "statuses": ["Offen"]}],
        [{"name": "Alle Vorgänge", "statuses": ["Offen"]}],
        [{"name": "Test", "statuses": ["Offen"], "unexpected": True}],
    ]
    for groups in invalid_groups:
        assert client.put(url, headers=headers["admin"], json={"item_statuses": ["Neu"], "item_filters": groups}).status_code == 422
    settings = client.get("/api/settings", headers=headers["admin"]).json()
    assert settings["item_statuses"] == ["Erledigt"]
    assert settings["item_filters"] == filters
    assert client.put(url, headers=headers["admin"], json={"item_statuses": ["Erledigt"], "item_filters": []}).json()["item_filters"] == []


def test_custom_item_filters_respect_status_and_community_scope(settings_session):
    client, headers, _ = settings_session
    admin = headers["admin"]
    other = client.post("/api/communities", headers=admin, json={"name": f"Filter-WEG {uuid4().hex}"})
    assert other.status_code == 201
    other_headers = {**admin, "X-Community-ID": str(other.json()["id"])}
    group = {"name": "Prüfung & Rückfrage / A+B", "statuses": ["Offen", "Altstatus"]}
    assert client.put("/api/settings/item-statuses", headers=admin, json={
        "item_statuses": ["Offen", "Erledigt"], "item_filters": [group],
    }).status_code == 200
    assert client.get("/api/settings", headers=other_headers).json()["item_filters"] == [group]
    ids = []
    for scope, status in [(admin, "offen"), (admin, "Altstatus"), (admin, "Erledigt"), (other_headers, "Offen")]:
        response = client.post("/api/items", headers=scope, json={"title": "Statusfilter", "status": status, "category": "Test"})
        assert response.status_code == 201
        ids.append(response.json()["id"])
    params = {"filter": "custom", "group": group["name"]}
    results = client.get("/api/items", headers=admin, params=params)
    assert results.status_code == 200
    assert set(ids) & {item["id"] for item in results.json()} == set(ids[:2])
    results_other = client.get("/api/items", headers=other_headers, params=params)
    assert set(ids) & {item["id"] for item in results_other.json()} == {ids[3]}
    assert client.get("/api/items", headers=admin, params={"filter": "custom"}).status_code == 400
    assert client.get("/api/items", headers=admin, params={"filter": "custom", "group": "Unbekannt"}).status_code == 400


def test_meeting_status_colors_are_persisted_and_validated(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/meeting-statuses"
    colors = {"Offen": {"background": "#123456", "text": "#abcdef"},
              "Früherer Status": {"background": "#FFFFFF", "text": "#000000"}}
    try:
        payload = {"meeting_statuses": ["Offen", "Erledigt"], "meeting_status_colors": colors}
        assert client.put(url, headers=headers["viewer"], json=payload).status_code == 403
        response = client.put(url, headers=headers["board"], json=payload)
        assert response.status_code == 200
        assert response.json()["meeting_status_colors"] == colors
        assert client.get("/api/settings", headers=headers["viewer"]).json()["meeting_status_colors"] == colors
        assert client.put(url, headers=headers["admin"], json={"meeting_statuses": ["Erledigt"]}).json()["meeting_status_colors"] == colors
        for bad_color in ("red", "#fff", "#12345g", "#123456; color:red"):
            invalid = {"meeting_statuses": ["Offen"], "meeting_status_colors": {"Offen": {"background": bad_color, "text": "#000000"}}}
            assert client.put(url, headers=headers["admin"], json=invalid).status_code == 422
        assert client.get("/api/settings", headers=headers["admin"]).json()["meeting_status_colors"] == colors
    finally:
        restored = client.put(url, headers=headers["admin"], json={
            "meeting_statuses": original["meeting_statuses"],
            "meeting_status_colors": original["meeting_status_colors"],
        })
        assert restored.status_code == 200


def test_meeting_status_settings_require_management_role(settings_session):
    client, headers, original = settings_session
    url = "/api/settings/meeting-statuses"
    try:
        assert client.put(url, headers=headers["viewer"], json={"meeting_statuses": ["Test"]}).status_code == 403
        assert client.get("/api/settings", headers=headers["viewer"]).json()["meeting_statuses"] == original["meeting_statuses"]
    finally:
        assert client.put(url, headers=headers["admin"], json={"meeting_statuses": original["meeting_statuses"]}).status_code == 200


def test_community_totals_are_persisted_and_validated(settings_session):
    client, headers, original = settings_session
    details = {key: value for key, value in original["community"].items() if key != "id"}
    details.update(total_ownership_share=10000, total_usable_area=2750.25, total_land_area=6000.5)
    response = client.put("/api/settings/community", headers=headers["admin"], json=details)
    assert response.status_code == 200, response.text
    persisted = client.get("/api/settings", headers=headers["viewer"]).json()["community"]
    for key in ("total_ownership_share", "total_usable_area", "total_land_area"):
        assert persisted[key] == details[key]
        assert client.put("/api/settings/community", headers=headers["admin"], json={**details, key: -1}).status_code == 422
    assert client.put("/api/settings/community", headers=headers["viewer"], json=details).status_code == 403


def test_community_settings_replace_null_values_with_defaults(settings_session):
    client, headers, _ = settings_session
    community_id = int(headers["admin"]["X-Community-ID"])
    with main.SessionLocal() as db:
        community = db.get(main.CommunityRecord, community_id)
        community.data = {**community.data, "buildings": None, "meter_types": None, "installation_locations": None}
        db.commit()

    response = client.get("/api/settings", headers=headers["admin"])
    assert response.status_code == 200
    community = response.json()["community"]
    defaults = main.CommunityInput(name=community["name"]).model_dump()
    for key in ("buildings", "meter_types", "installation_locations"):
        assert community[key] == defaults[key]


def test_custom_branding_logo_is_admin_managed_and_served_as_favicon(settings_session):
    client, headers, _ = settings_session
    content = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    )
    assert client.get("/api/branding").json() == {"logo_url": None}
    for role in ("board", "viewer"):
        assert client.put("/api/settings/branding/logo", headers=headers[role],
                          files={"file": ("logo.png", content, "image/png")}).status_code == 403
    uploaded = client.put("/api/settings/branding/logo", headers=headers["admin"],
                          files={"file": ("logo.png", content, "image/png")})
    assert uploaded.status_code == 200
    logo_url = uploaded.json()["logo_url"]
    assert logo_url.startswith("/api/branding/logo?v=")
    logo = client.get(logo_url)
    assert logo.status_code == 200
    assert logo.headers["content-type"] == "image/png"
    assert logo.content == content
    assert client.put("/api/settings/branding/logo", headers=headers["admin"],
                      files={"file": ("logo.svg", b"<svg/>", "image/svg+xml")}).status_code == 400
    assert client.delete("/api/settings/branding/logo", headers=headers["viewer"]).status_code == 403
    assert client.delete("/api/settings/branding/logo", headers=headers["admin"]).status_code == 204
    assert client.get("/api/branding").json() == {"logo_url": None}


def test_categories_are_shared_validated_and_managed_by_board(settings_session):
    client, headers, _ = settings_session
    assert client.put("/api/settings/categories", headers=headers["viewer"], json={"categories": ["Test"]}).status_code == 403
    result = client.put("/api/settings/categories", headers=headers["board"], json={"categories": [" Allgemein ", "Versicherungen"]})
    assert result.status_code == 200
    assert client.get("/api/settings", headers=headers["viewer"]).json()["categories"] == ["Allgemein", "Versicherungen"]
    for categories in ([], [" "], ["Test", "test"], ["x" * 101]):
        assert client.put("/api/settings/categories", headers=headers["admin"], json={"categories": categories}).status_code == 422
    for category, status in (("Versicherungen", 201), ("Nicht konfiguriert", 400)):
        response = client.post("/api/documents", params={"name": "Police.pdf", "category": category},
                               headers=headers["board"], files={"file": ("Police.pdf", b"%PDF-test", "application/pdf")})
        assert response.status_code == status
    audit = client.get("/api/audit", headers=headers["admin"]).json()
    assert any(entry["entity"] == "settings" and '"categories"' in entry["details"] for entry in audit)


AREA_BODIES = [
    ("items", {"title": "Testvorgang", "category": "Test"}),
    ("resolutions", {"number": "Test-1", "title": "Testbeschluss"}),
    ("offers", {"supplier": "Testfirma", "subject": "Testangebot"}),
    ("inspections", {"object_name": "Haus A", "inspection_type": "Wartung", "due_date": "2026-12-01"}),
    ("documents", {"name": "Test.pdf", "category": "Allgemein", "version": "1.0", "document_date": "2026-10-25"}),
    ("contractors", {"name": "Testfirma", "trade": "Heizung", "important": True}),
]


@pytest.mark.parametrize("area,body", AREA_BODIES)
def test_permissions_control_view_create_edit_and_dashboard(settings_session, area, body):
    client, headers, settings = settings_session
    permissions = deepcopy(settings["permissions"])
    permissions["viewer"][area] = {"view": True, "create": True, "edit": True}

    def save():
        response = client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": permissions})
        assert response.status_code == 200

    def create():
        if area == "documents":
            return client.post("/api/documents", params=body, headers=headers["viewer"],
                               files={"file": ("Test.pdf", b"%PDF-test", "application/pdf")})
        return client.post(f"/api/{area}", headers=headers["viewer"], json=body)

    assert create().status_code == 403
    save()
    created = create()
    assert created.status_code == 201
    record_id = created.json()["id"]
    updated_body = {**body, ("name" if area == "documents" else next(iter(body))): "Geändert"}
    assert client.patch(f"/api/{area}/{record_id}", headers=headers["viewer"], json=updated_body).status_code == 200
    permissions["viewer"][area]["create"] = False
    save()
    assert create().status_code == 403
    assert client.patch(f"/api/{area}/{record_id}", headers=headers["viewer"], json=body).status_code == 200
    permissions["viewer"][area]["edit"] = False
    save()
    assert client.patch(f"/api/{area}/{record_id}", headers=headers["viewer"], json=body).status_code == 403
    assert client.get(f"/api/{area}", headers=headers["viewer"]).status_code == 200
    permissions["viewer"][area]["view"] = False
    save()
    assert client.get(f"/api/{area}", headers=headers["viewer"]).status_code == 403
    assert client.get(f"/api/{area}", headers=headers["admin"]).status_code == 200
    dashboard = client.get("/api/dashboard", headers=headers["viewer"]).json()
    if area == "items":
        assert dashboard["recent_items"] == []
        assert dashboard["open_items"] == dashboard["overdue_items"] == 0
    elif area == "inspections":
        assert dashboard["upcoming_inspections"] == 0
    elif area == "documents":
        assert dashboard["documents"] == 0
        assert client.get(f"/api/documents/{record_id}/download", headers=headers["viewer"]).status_code == 403
        assert client.get(f"/api/documents/{record_id}/preview", headers=headers["viewer"]).status_code == 403
    elif area == "contractors":
        assert dashboard["important_contractors"] == []
        assert "contractors" not in dashboard["counts"]
        assert client.get(f"/api/contractors/{record_id}", headers=headers["viewer"]).status_code == 403


def test_only_admin_can_manage_permissions_and_cannot_remove_admin_access(settings_session):
    client, headers, settings = settings_session
    for role in ("board", "viewer"):
        assert client.put("/api/settings/permissions", headers=headers[role], json={"permissions": settings["permissions"]}).status_code == 403
    invalid = deepcopy(settings["permissions"])
    invalid["admin"]["items"]["view"] = False
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": invalid}).status_code == 422
    invalid = deepcopy(settings["permissions"])
    invalid["viewer"]["items"] = {"view": False, "create": True, "edit": False}
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": invalid}).status_code == 422
    del invalid["viewer"]["items"]
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": invalid}).status_code == 422


def test_delete_can_be_delegated_separately_and_requires_view(settings_session):
    client, headers, settings = settings_session
    created = client.post("/api/items", headers=headers["admin"], json={"title": "Loeschrecht", "category": "Test"})
    url = f"/api/items/{created.json()['id']}"
    assert client.delete(url, headers=headers["board"]).status_code == 403
    permissions = deepcopy(settings["permissions"])
    permissions["board"]["items"] = {"view": True, "create": False, "edit": False, "delete": True}
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": permissions}).status_code == 200
    assert client.delete(url, headers=headers["board"]).status_code == 204
    permissions["board"]["items"]["view"] = False
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": permissions}).status_code == 422


def test_board_audit_does_not_expose_hidden_areas(settings_session):
    client, headers, settings = settings_session
    created = client.post("/api/items", headers=headers["admin"], json={"title": "Vertraulicher Vorgang", "category": "Test"})
    assert created.status_code == 201
    permissions = deepcopy(settings["permissions"])
    permissions["board"]["items"] = {"view": False, "create": False, "edit": False}
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": permissions}).status_code == 200
    audit = client.get("/api/audit", headers=headers["board"])
    assert audit.status_code == 200
    assert all(entry["entity"] != "work_item" for entry in audit.json())
    assert any(entry["entity"] == "work_item" for entry in client.get("/api/audit", headers=headers["admin"]).json())
    assert client.put("/api/settings/categories", headers=headers["board"], json={"categories": settings["categories"]}).status_code == 200


@pytest.mark.parametrize("extension,media_type,preview_status", [
    ("pdf", "application/pdf", 200), ("png", "image/png", 200), ("jpg", "image/jpeg", 200),
    ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 415),
    ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 415),
])
def test_preview_types_and_original_filename(settings_session, extension, media_type, preview_status):
    client, headers, _ = settings_session
    filename = f"Prüfung unverändert.{extension}"
    uploaded = client.post("/api/documents", params={"name": filename}, headers=headers["admin"],
                           files={"file": (filename, b"test-content", "application/octet-stream")})
    assert uploaded.status_code == 201
    assert uploaded.json()["original_filename"] == filename
    document_id = uploaded.json()["id"]
    preview = client.get(f"/api/documents/{document_id}/preview", headers=headers["viewer"])
    assert preview.status_code == preview_status
    if preview_status == 200:
        assert preview.headers["content-disposition"] == "inline"
        assert preview.headers["content-type"] == media_type
        assert preview.content == b"test-content"
    download = client.get(f"/api/documents/{document_id}/download", headers=headers["viewer"])
    assert filename in unquote(download.headers["content-disposition"])
    assert client.get(f"/api/documents/{document_id}/preview").status_code == 401


def test_community_and_trade_settings(settings_session):
    client, headers, settings = settings_session
    community = {"name": "WEG Testgarten", "street": "Gartenstraße 12", "postal_code": "80331", "city": "München", "country": "Deutschland"}
    assert client.put("/api/settings/community", headers=headers["board"], json=community).status_code == 403
    assert client.put("/api/settings/community", headers=headers["admin"], json={**community, "name": " "}).status_code == 422
    assert client.put("/api/settings/community", headers=headers["admin"], json=community).status_code == 200
    saved_community = client.get("/api/settings", headers=headers["viewer"]).json()["community"]
    assert {key: saved_community[key] for key in community} == community
    assert client.put("/api/settings/trades", headers=headers["viewer"], json={"trades": ["Aufzug"]}).status_code == 403
    assert client.put("/api/settings/trades", headers=headers["board"], json={"trades": [" Aufzug ", "Dach"]}).json() == {"trades": ["Aufzug", "Dach"]}
    for trades in ([], [" "], ["Dach", "dach"], ["x" * 101]):
        assert client.put("/api/settings/trades", headers=headers["admin"], json={"trades": trades}).status_code == 422
    assert client.get("/api/settings", headers=headers["viewer"]).json()["trades"] == ["Aufzug", "Dach"]
    assert client.post("/api/contractors", headers=headers["board"], json={"name": "Ungültig", "trade": "Heizung"}).status_code == 400


def test_contractor_addresses_important_contacts_and_offer_link(settings_session):
    client, headers, settings = settings_session
    body = {"name": "Haustechnik Beispiel", "trade": "Heizung", "services": "Fernwärme und Wartung",
            "phone": "+49 30 123456", "email": "service@example.com", "contact_person": "Frau Beispiel",
            "street": "Heizweg 7", "postal_code": "10115", "city": "Berlin", "important": True, "notes": "Notdienst"}
    response = client.post("/api/contractors", headers=headers["board"], json=body)
    assert response.status_code == 201
    contractor_id = response.json()["id"]
    assert {key: response.json()[key] for key in body} == body
    fetched = client.get(f"/api/contractors/{contractor_id}", headers=headers["viewer"])
    assert fetched.status_code == 200
    assert fetched.json()["street"] == body["street"]
    contacts = client.get("/api/dashboard", headers=headers["viewer"]).json()["important_contractors"]
    assert next(contact for contact in contacts if contact["id"] == contractor_id)["phone"] == body["phone"]
    offer = client.post("/api/offers", headers=headers["board"], json={"contractor_id": contractor_id, "subject": "Wartungsvertrag"})
    assert offer.status_code == 201
    assert offer.json()["supplier"] == body["name"]
    assert offer.json()["contractor_id"] == contractor_id
    offer_id = offer.json()["id"]
    assert client.post("/api/offers", headers=headers["board"], json={"contractor_id": 999999, "subject": "Fehler"}).status_code == 400
    assert client.post("/api/offers", headers=headers["board"], json={"subject": "Ohne Firma"}).status_code == 400
    # Removed choices remain valid for existing addresses, but cannot be selected for new ones.
    assert client.put("/api/settings/trades", headers=headers["board"], json={"trades": ["Dach"]}).status_code == 200
    updated = {**body, "name": "Neue Firmenbezeichnung", "important": False}
    assert client.patch(f"/api/contractors/{contractor_id}", headers=headers["board"], json=updated).status_code == 200
    offers = client.get("/api/offers", headers=headers["viewer"]).json()
    assert next(row for row in offers if row["id"] == offer_id)["supplier"] == updated["name"]
    contacts = client.get("/api/dashboard", headers=headers["viewer"]).json()["important_contractors"]
    assert contractor_id not in [contact["id"] for contact in contacts]
    assert client.post("/api/contractors", headers=headers["board"], json=body).status_code == 400
    permissions = deepcopy(settings["permissions"])
    permissions["board"]["contractors"] = {"view": False, "create": False, "edit": False}
    assert client.put("/api/settings/permissions", headers=headers["admin"], json={"permissions": permissions}).status_code == 200
    assert client.post("/api/offers", headers=headers["board"], json={"contractor_id": contractor_id, "subject": "Verboten"}).status_code == 403
    unlinked = client.patch(f"/api/offers/{offer_id}", headers=headers["board"], json={"contractor_id": None, "supplier": "Andere Firma", "subject": "Neues Angebot"})
    assert unlinked.status_code == 200
    assert unlinked.json()["contractor_id"] is None


def test_dashboard_filters_and_total_counts_match_lists(settings_session):
    client, headers, _ = settings_session
    admin = headers["admin"]
    today = datetime.now(timezone.utc).date()
    yesterday, tomorrow = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()
    item_ids = []
    for status, due in [("Offen", yesterday), ("In Bearbeitung", tomorrow), ("Erledigt", yesterday), ("Offen", "")]:
        response = client.post("/api/items", headers=admin, json={"title": "Filtertest", "category": "Test", "status": status, "due_date": due})
        assert response.status_code == 201
        item_ids.append(response.json()["id"])
    inspection_ids = []
    for status, due in [("Geplant", today.isoformat()), ("Geplant", tomorrow), ("Erledigt", tomorrow), ("Geplant", yesterday)]:
        response = client.post("/api/inspections", headers=admin, json={"object_name": "Testhaus", "inspection_type": "Filtertest", "status": status, "due_date": due})
        assert response.status_code == 201
        inspection_ids.append(response.json()["id"])
    open_items = client.get("/api/items?filter=open", headers=admin).json()
    overdue = client.get("/api/items?filter=overdue", headers=admin).json()
    upcoming = client.get("/api/inspections?filter=upcoming", headers=admin).json()
    assert set(item_ids) & {row["id"] for row in open_items} == {item_ids[0], item_ids[1], item_ids[3]}
    assert set(item_ids) & {row["id"] for row in overdue} == {item_ids[0]}
    assert set(inspection_ids) & {row["id"] for row in upcoming} == set(inspection_ids[:2])
    dashboard = client.get("/api/dashboard", headers=admin).json()
    assert dashboard["open_items"] == len(open_items)
    assert dashboard["overdue_items"] == len(overdue)
    assert dashboard["upcoming_inspections"] == len(upcoming)
    for area, count in dashboard["counts"].items():
        assert count == len(client.get(f"/api/{area}", headers=admin).json())
    assert dashboard["counts"]["items"] > dashboard["open_items"]
    assert client.get("/api/items?filter=unknown", headers=admin).status_code == 422


def test_existing_offers_and_permissions_are_migrated(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from app import main

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-offers.db'}")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    permissions = main.default_permissions()
    for areas in permissions.values():
        del areas["contractors"]
        del areas["projects"]
        for rights in areas.values():
            del rights["delete"]
    permissions["viewer"]["items"]["view"] = False
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE offers (id INTEGER PRIMARY KEY, supplier VARCHAR(180), subject VARCHAR(240), "
                "amount INTEGER, status VARCHAR(40), details TEXT, created_at DATETIME)"
            ))
            connection.execute(text("INSERT INTO offers VALUES (1, 'Bestandsfirma', 'Dach', 100, 'Prüfung', '', '2026-01-01 12:00:00')"))
        main.AppSetting.__table__.create(engine)
        with engine.begin() as connection:
            connection.execute(main.AppSetting.__table__.insert().values(key="permissions", value=json.dumps(permissions)))
            connection.execute(main.AppSetting.__table__.insert().values(key="community", value=json.dumps({
                "name": "WEG aus Bestand", "street": "Bestandsstraße 12", "city": "Berlin",
            })))
        main.seed_database()
        main.seed_database()
        with main.SessionLocal() as db:
            offer = db.get(main.Offer, 1)
            assert offer.supplier == "Bestandsfirma"
            assert offer.contractor_id is None
            assert offer.document_ids == []
            first_community = db.scalar(main.select(main.CommunityRecord))
            assert offer.community_id == first_community.id
            assert first_community.name == "WEG aus Bestand"
            assert first_community.data["street"] == "Bestandsstraße 12"
            migrated = json.loads(db.get(main.AppSetting, "permissions").value)
            assert not migrated["viewer"]["items"]["view"]
            assert migrated["board"]["contractors"] == {"view": True, "create": True, "edit": True, "delete": False}
            assert migrated["admin"]["offers"]["delete"] is True
            assert migrated["board"]["offers"]["delete"] is False
            assert migrated["board"]["projects"] == {"view": True, "create": True, "edit": True, "delete": False}
    finally:
        engine.dispose()


def test_contractor_multiple_trades_phones_and_website(settings_session):
    client, headers, _ = settings_session
    body = {
        "name": "Mehrgewerke GmbH", "trades": ["Heizung", "Wasser"], "phone": "+49 30 123",
        "mobile": "+49 170 456", "contact_person": "Frau Muster", "website": "https://example.com/kontakt",
        "important": True, "notes": "Bitte vor dem Besuch anrufen.",
    }
    response = client.post("/api/contractors", headers=headers["board"], json=body)
    assert response.status_code == 201
    contractor_id = response.json()["id"]
    saved = client.get(f"/api/contractors/{contractor_id}", headers=headers["viewer"]).json()
    for key, value in body.items():
        assert saved[key] == value
    dashboard = client.get("/api/dashboard", headers=headers["viewer"]).json()
    contact = next(contact for contact in dashboard["important_contractors"] if contact["id"] == contractor_id)
    assert contact["contact_person"] == body["contact_person"]
    assert contact["mobile"] == body["mobile"]
    assert contact["trades"] == body["trades"]
    assert client.put("/api/settings/trades", headers=headers["board"], json={"trades": ["Wasser", "Dachdecker"]}).status_code == 200
    updated_body = {**body, "trades": ["Heizung", "Dachdecker"], "mobile": "+49 171 789"}
    updated = client.patch(f"/api/contractors/{contractor_id}", headers=headers["board"], json=updated_body)
    assert updated.status_code == 200
    assert updated.json()["trades"] == ["Heizung", "Dachdecker"]
    assert updated.json()["mobile"] == "+49 171 789"
    assert client.post("/api/contractors", headers=headers["board"], json=body).status_code == 400


@pytest.mark.parametrize("changes", [
    {"trades": []}, {"trades": ["Heizung", "heizung"]}, {"trades": [" "]},
    {"website": "javascript:alert(1)"}, {"website": "ftp://example.com"},
])
def test_contractor_rejects_invalid_trades_and_website(settings_session, changes):
    client, headers, _ = settings_session
    response = client.post("/api/contractors", headers=headers["board"],
                           json={"name": "Testfirma", "trades": ["Heizung"], **changes})
    assert response.status_code == 422


def test_existing_contractor_contact_data_is_migrated(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from app import main

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-contractors.db'}")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE contractors (id INTEGER PRIMARY KEY, name VARCHAR(180), trade VARCHAR(100), "
                "services VARCHAR(240), contact_person VARCHAR(120), phone VARCHAR(80), email VARCHAR(255), "
                "street VARCHAR(180), postal_code VARCHAR(20), city VARCHAR(120), important BOOLEAN, notes TEXT, created_at DATETIME)"
            ))
            connection.execute(text(
                "INSERT INTO contractors VALUES (1, 'Bestandsfirma', 'Heizung', 'Wartung', 'Herr Muster', "
                "'030 123456', '', '', '', '', 1, 'Notdienst', '2026-01-01 12:00:00')"
            ))
        main.seed_database()
        main.seed_database()
        with main.SessionLocal() as db:
            contractor = db.get(main.Contractor, 1)
            assert contractor.trades == ["Heizung"]
            assert contractor.phone == "030 123456"
            assert contractor.contact_person == "Herr Muster"
            assert contractor.notes == "Notdienst"
            assert contractor.mobile == contractor.website == ""
            assert main.ContractorOutput.model_validate(contractor).trades == ["Heizung"]
            first_community = db.scalar(main.select(main.CommunityRecord))
            assert contractor.community_ids == [first_community.id]
    finally:
        engine.dispose()


def test_onedrive_settings_are_secret_safe_and_files_cache_only_when_viewed(settings_session, monkeypatch):
    client, headers, _ = settings_session
    admin = headers["admin"]
    assert client.get("/api/settings/onedrive", headers=headers["board"]).status_code == 403
    configured = client.put("/api/settings/onedrive", headers=admin, json={
        "enabled": True, "tenant_id": "tenant.example", "client_id": "client-id",
        "client_secret": "temporary-test-secret", "cache_days": 30,
    })
    assert configured.status_code == 200, configured.text
    assert configured.json()["read_only"] is True
    assert "client_secret" not in configured.json()
    with main.SessionLocal() as db:
        stored = db.get(main.AppSetting, "onedrive").value
        assert "temporary-test-secret" not in stored

    monkeypatch.setattr(onedrive, "resolve_share", lambda *_: {
        "drive_id": "drive-test", "item_id": "item-test", "name": "Cloud-Bericht.pdf",
        "extension": ".pdf", "content_type": "application/pdf",
        "web_url": "https://tenant.sharepoint.com/sites/docs/Cloud-Bericht.pdf",
        "uploaded_by": "OneDrive", "size": len(b"%PDF-CloudTest"),
    })
    downloads = []
    monkeypatch.setattr(onedrive, "_download_item", lambda *_: (downloads.append(1) or b"%PDF-CloudTest"))
    try:
        created = client.post("/api/documents/onedrive", headers=admin, json={
            "share_url": "https://tenant.sharepoint.com/sites/docs/Cloud-Bericht.pdf?share=123",
            "category": "Allgemein",
        })
        assert created.status_code == 201, created.text
        assert created.json()["size_bytes"] == len(b"%PDF-CloudTest")
        document_id = created.json()["id"]
        cache_path = main.UPLOAD_DIR / created.json()["filename"]
        assert created.json()["storage_type"] == "onedrive"
        assert not cache_path.exists()
        exported = client.get("/api/settings/data-export", headers=admin)
        assert exported.status_code == 200, exported.text
        imported = client.post("/api/settings/data-import", headers=admin, data={"name": "OneDrive-Kopie"},
                              files={"file": ("onedrive.zip", exported.content, "application/zip")})
        assert imported.status_code == 201, imported.text
        imported_headers = {**admin, "X-Community-ID": str(imported.json()["id"])}
        imported_document = client.get("/api/documents", headers=imported_headers).json()
        cloud_copy = next(row for row in imported_document if row["storage_type"] == "onedrive")
        assert cloud_copy["onedrive_url"].startswith("https://tenant.sharepoint.com/")
        with main.SessionLocal() as db:
            assert db.get(main.Document, cloud_copy["id"]).onedrive_item_id == "item-test"
        assert client.delete(f"/api/documents/{cloud_copy['id']}", headers=imported_headers).status_code == 204
        assert client.get(f"/api/documents/{document_id}/preview", headers=admin).content == b"%PDF-CloudTest"
        assert cache_path.read_bytes() == b"%PDF-CloudTest"
        assert len(downloads) == 1

        with main.SessionLocal() as db:
            document = db.get(main.Document, document_id)
            document.cached_at = datetime.now(timezone.utc) - timedelta(days=31)
            db.commit()
        status = client.get("/api/settings/onedrive", headers=admin).json()["cache"]
        assert status["expired_files"] == 1
        cleared = client.post("/api/settings/onedrive/cache/clear", headers=admin, json={"expired_only": True})
        assert cleared.json()["removed_files"] == 1
        assert not cache_path.exists()
        assert client.get(f"/api/documents/{document_id}/preview", headers=admin).content == b"%PDF-CloudTest"
        assert len(downloads) == 2
        assert client.delete(f"/api/documents/{document_id}", headers=admin).status_code == 204
        assert not cache_path.exists()
    finally:
        client.put("/api/settings/onedrive", headers=admin, json={
            "enabled": False, "tenant_id": "", "client_id": "", "client_secret": "", "cache_days": 30,
        })


@pytest.fixture
def personal_onedrive(settings_session):
    client, headers, _ = settings_session
    with main.SessionLocal() as db:
        original = {key: db.get(main.AppSetting, key).value if db.get(main.AppSetting, key) else None
                    for key in ("onedrive", "onedrive_auth")}
    body = {"enabled": True, "auth_mode": "personal", "client_id": "family-client"}
    response = client.put("/api/settings/onedrive", headers=headers["admin"], json=body)
    assert response.status_code == 200, response.text
    try:
        yield client, headers, body
    finally:
        with main.SessionLocal() as db:
            for key, value in original.items():
                setting = db.get(main.AppSetting, key)
                if value is None:
                    if setting:
                        db.delete(setting)
                elif setting:
                    setting.value = value
                else:
                    db.add(main.AppSetting(key=key, value=value))
            db.commit()


def test_family_popup_login_refresh_path_and_disconnect(personal_onedrive, monkeypatch):
    client, headers, body = personal_onedrive
    admin = headers["admin"]
    clock = [1000.0]
    monkeypatch.setattr(onedrive, "time", SimpleNamespace(time=lambda: clock[0]))
    requests = []
    responses = [{"access_token": "private-access", "refresh_token": "private-refresh", "expires_in": 3600}]

    def oauth(config, endpoint, values):
        requests.append((endpoint, values))
        return responses.pop(0)

    monkeypatch.setattr(onedrive, "_oauth_request", oauth)
    for action in ("connect", "connect/complete", "disconnect"):
        assert client.post(f"/api/settings/onedrive/{action}", headers=headers["board"]).status_code == 403
    origin = "https://beiratio.example"
    redirect_uri = f"{origin}/onedrive-auth-callback.html"
    start = client.post("/api/settings/onedrive/connect", headers={**admin, "Origin": origin},
                        json={"redirect_uri": redirect_uri})
    assert start.status_code == 200, start.text
    query = parse_qs(start.json()["authorize_url"].split("?", 1)[1])
    assert start.json()["authorize_url"].startswith("https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize?")
    assert query["client_id"] == ["family-client"]
    assert query["redirect_uri"] == [redirect_uri]
    assert query["scope"] == [onedrive.PERSONAL_SCOPE]
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"][0]
    with main.SessionLocal() as db:
        state = onedrive._load_auth(main, db, onedrive._config(main, db))
    connected = client.post("/api/settings/onedrive/connect/complete", headers=admin, json={
        "state": query["state"][0], "code": "private-auth-code",
    })
    assert connected.status_code == 200, connected.text
    assert connected.json() == {"status": "connected"}
    assert requests[0][0] == "token"
    assert requests[0][1]["grant_type"] == "authorization_code"
    assert requests[0][1]["code"] == "private-auth-code"
    assert requests[0][1]["redirect_uri"] == redirect_uri
    assert requests[0][1]["code_verifier"] == state["code_verifier"]
    status = client.get("/api/settings/onedrive", headers=admin)
    assert status.json()["connected"] is True
    assert status.json()["secret_configured"] is False
    assert client.get("/api/settings", headers=headers["board"]).json()["onedrive_auth_mode"] == "personal"
    with main.SessionLocal() as db:
        stored = db.get(main.AppSetting, "onedrive_auth").value
        config = onedrive._config(main, db)
    for secret in ("private-auth-code", "private-access", "private-refresh", state["code_verifier"]):
        assert secret not in stored
        assert secret not in status.text
        assert secret not in client.get("/api/audit", headers=admin).text
    assert onedrive._access_token(main, config) == "private-access"
    assert len(requests) == 1
    assert client.put("/api/settings/onedrive", headers=admin, json={**body, "cache_days": 14}).json()["connected"]

    responses.append({"access_token": "renewed-access", "refresh_token": "rotated-refresh", "expires_in": 3600})
    clock[0] += 3600
    assert onedrive._access_token(main, config) == "renewed-access"
    assert requests[-1][1]["refresh_token"] == "private-refresh"
    # Microsoft may omit a replacement refresh token; retain the rotated token.
    responses.append({"access_token": "next-access", "expires_in": 3600})
    clock[0] += 3600
    assert onedrive._access_token(main, config) == "next-access"
    assert requests[-1][1]["refresh_token"] == "rotated-refresh"
    graph_paths = []
    monkeypatch.setattr(onedrive, "_graph_json", lambda m, config, path: (
        graph_paths.append(path) or {
            "id": "family-file", "parentReference": {"driveId": "family-drive"},
            "name": "Protokoll.pdf", "size": 20, "file": {"mimeType": "application/pdf"},
            "webUrl": "https://onedrive.live.com/?id=family-file",
        }
    ))
    created = client.post("/api/documents/onedrive", headers=admin, json={
        "file_path": "/WEG Haus A/Protokoll #1.pdf", "category": "Allgemein",
    })
    assert created.status_code == 201, created.text
    assert graph_paths == ["me/drive/root:/WEG%20Haus%20A/Protokoll%20%231.pdf"]
    assert created.json()["onedrive_item_id"] == "family-file"
    assert not (main.UPLOAD_DIR / created.json()["filename"]).exists()
    assert client.delete(f"/api/documents/{created.json()['id']}", headers=admin).status_code == 204
    assert client.post("/api/settings/onedrive/disconnect", headers=admin).status_code == 200
    assert not client.get("/api/settings/onedrive", headers=admin).json()["connected"]
    with pytest.raises(main.HTTPException) as failure:
        onedrive._access_token(main, config)
    assert failure.value.status_code == 409


def test_family_popup_login_rejects_bad_state_expiry_and_denial(personal_onedrive, monkeypatch):
    client, headers, _ = personal_onedrive
    clock = [1000.0]
    monkeypatch.setattr(onedrive, "time", SimpleNamespace(time=lambda: clock[0]))
    admin = headers["admin"]
    origin = "https://beiratio.example"
    start = lambda: client.post("/api/settings/onedrive/connect", headers={**admin, "Origin": origin},
                                json={"redirect_uri": f"{origin}/onedrive-auth-callback.html"})
    complete = lambda values: client.post("/api/settings/onedrive/connect/complete", headers=admin, json=values)
    assert start().status_code == 200
    with main.SessionLocal() as db:
        state = onedrive._load_auth(main, db, onedrive._config(main, db))["oauth_state"]
    assert complete({"state": "not-the-state", "code": "code"}).status_code == 409
    clock[0] += 601
    assert complete({"state": state, "code": "code"}).status_code == 409
    assert start().status_code == 200
    with main.SessionLocal() as db:
        state = onedrive._load_auth(main, db, onedrive._config(main, db))["oauth_state"]
    denied = complete({"state": state, "error": "access_denied"})
    assert denied.status_code == 200
    assert denied.json() == {"status": "declined"}
    assert complete({"state": state, "code": "replayed"}).status_code == 409


def test_family_popup_requires_same_origin_https(personal_onedrive):
    client, headers, _ = personal_onedrive
    admin = headers["admin"]
    assert client.post("/api/settings/onedrive/connect", headers={**admin, "Origin": "https://beiratio.example"},
                       json={"redirect_uri": "https://other.example/onedrive-auth-callback.html"}).status_code == 422
    assert client.post("/api/settings/onedrive/connect", headers={**admin, "Origin": "http://beiratio.example"},
                       json={"redirect_uri": "http://beiratio.example/onedrive-auth-callback.html"}).status_code == 422
    assert client.post("/api/settings/onedrive/connect", headers=admin,
                       json={"redirect_uri": "https://beiratio.example/onedrive-auth-callback.html"}).status_code == 422


def test_family_device_login_pending_slowdown_and_success(personal_onedrive, monkeypatch):
    client, headers, _ = personal_onedrive
    clock = [1000.0]
    monkeypatch.setattr(onedrive, "time", SimpleNamespace(time=lambda: clock[0]))
    calls = []
    responses = [
        {"device_code": "private-device-code", "user_code": "ABCD1234", "expires_in": 600, "interval": 5},
        {"error": "authorization_pending"},
        {"error": "slow_down"},
        {"access_token": "private-access", "refresh_token": "private-refresh", "expires_in": 3600},
    ]

    def oauth(config, endpoint, values):
        calls.append((endpoint, values))
        return responses.pop(0)

    monkeypatch.setattr(onedrive, "_oauth_request", oauth)
    assert client.post("/api/settings/onedrive/device/start", headers=headers["board"]).status_code == 403
    start = client.post("/api/settings/onedrive/device/start", headers=headers["admin"])
    assert start.status_code == 200, start.text
    flow = start.json()
    assert flow["user_code"] == "ABCD1234"
    assert "private-device-code" not in start.text
    assert calls == [("devicecode", {"scope": onedrive.PERSONAL_SCOPE})]
    poll = lambda value: client.post("/api/settings/onedrive/device/poll", headers=headers["admin"], json={"flow_id": value})
    assert client.post("/api/settings/onedrive/device/poll", headers=headers["board"], json={"flow_id": flow["flow_id"]}).status_code == 403
    assert poll("wrong").status_code == 409
    assert poll(flow["flow_id"]).json() == {"status": "pending", "interval": 5}
    assert len(calls) == 1
    clock[0] += 5
    assert poll(flow["flow_id"]).json() == {"status": "pending", "interval": 5}
    assert calls[-1] == ("token", {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": "private-device-code"})
    with main.SessionLocal() as db:
        assert "private-device-code" not in db.get(main.AppSetting, "onedrive_auth").value
    clock[0] += 5
    assert poll(flow["flow_id"]).json() == {"status": "pending", "interval": 10}
    clock[0] += 10
    assert poll(flow["flow_id"]).json() == {"status": "connected"}
    assert poll(flow["flow_id"]).status_code == 409
    assert client.get("/api/settings/onedrive", headers=headers["admin"]).json()["connected"]
    with main.SessionLocal() as db:
        state = onedrive._load_auth(main, db, onedrive._config(main, db))
        assert state["refresh_token"] == "private-refresh"
        assert "device_code" not in state


def test_family_device_login_cancel_expiry_and_denial(personal_onedrive, monkeypatch):
    client, headers, _ = personal_onedrive
    admin = headers["admin"]
    clock = [1000.0]
    monkeypatch.setattr(onedrive, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(onedrive, "_oauth_request", lambda config, endpoint, values:
                        {"device_code": "secret", "user_code": "CODE", "expires_in": 20, "interval": 5}
                        if endpoint == "devicecode" else {"error": "authorization_declined"})
    start = lambda: client.post("/api/settings/onedrive/device/start", headers=admin).json()["flow_id"]
    poll = lambda flow: client.post("/api/settings/onedrive/device/poll", headers=admin, json={"flow_id": flow})
    cancel = lambda flow: client.post("/api/settings/onedrive/device/cancel", headers=admin, json={"flow_id": flow})
    first = start()
    second = start()
    assert poll(first).status_code == 409
    assert cancel(first).status_code == 409
    assert cancel(second).json() == {"status": "cancelled"}
    assert poll(second).status_code == 409
    third = start()
    clock[0] += 20
    assert poll(third).json() == {"status": "expired"}
    fourth = start()
    clock[0] += 5
    assert poll(fourth).json() == {"status": "declined"}
    assert poll(fourth).status_code == 409


def test_family_device_login_requires_new_refresh_token(personal_onedrive, monkeypatch):
    client, headers, _ = personal_onedrive
    with main.SessionLocal() as db:
        config = onedrive._config(main, db)
        onedrive._store_tokens(main, db, config, {
            "access_token": "old-access", "refresh_token": "old-refresh", "expires_in": 3600,
        })
        db.commit()
    clock = [1000.0]
    monkeypatch.setattr(onedrive, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(onedrive, "_oauth_request", lambda config, endpoint, values:
                        {"device_code": "secret", "user_code": "CODE", "expires_in": 20, "interval": 5}
                        if endpoint == "devicecode" else {"access_token": "new-access", "expires_in": 3600})
    flow = client.post("/api/settings/onedrive/device/start", headers=headers["admin"]).json()["flow_id"]
    clock[0] += 5
    assert client.post("/api/settings/onedrive/device/poll", headers=headers["admin"], json={"flow_id": flow}).status_code == 502
    with main.SessionLocal() as db:
        state = onedrive._load_auth(main, db, onedrive._config(main, db))
        assert state["access_token"] == "old-access"
        assert state["refresh_token"] == "old-refresh"


def test_family_sources_and_refresh_failure(personal_onedrive, monkeypatch):
    client, headers, body = personal_onedrive
    for source in ({}, {"file_path": "../secret"}, {"file_path": "WEG//x.pdf"},
                   {"file_path": "WEG\\x.pdf"}, {"file_path": "/"},
                   {"file_path": "x.pdf", "share_url": "https://1drv.ms/test"},
                   {"share_url": "http://onedrive.live.com/test"},
                   {"share_url": "https://onedrive.live.com.evil.example/test"}):
        assert client.post("/api/documents/onedrive", headers=headers["admin"], json=source).status_code == 422
    assert client.post("/api/documents/onedrive", headers=headers["admin"], json={
        "share_url": "https://onedrive.live.com/?id=test",
    }).status_code == 422
    assert client.post("/api/documents/onedrive", headers=headers["admin"], json={
        "file_path": "missing.pdf",
    }).status_code == 409
    with main.SessionLocal() as db:
        config = onedrive._config(main, db)
        onedrive._store_tokens(main, db, config, {
            "access_token": "expired-access", "refresh_token": "revoked-refresh", "expires_in": 1,
        })
        db.commit()
    monkeypatch.setattr(onedrive, "_oauth_request", lambda *_: {"error": "invalid_grant"})
    with pytest.raises(main.HTTPException) as failure:
        onedrive._access_token(main, config)
    assert failure.value.status_code == 503
    assert "revoked-refresh" not in failure.value.detail
    assert client.put("/api/settings/onedrive", headers=headers["admin"], json={**body, "enabled": False}).status_code == 200
    assert not client.get("/api/settings/onedrive", headers=headers["admin"]).json()["connected"]


def test_onedrive_oauth_transport_and_legacy_application_token(monkeypatch):
    requests = []

    def urlopen(request, timeout):
        requests.append((request.full_url, parse_qs(request.data.decode()), timeout))
        return io.BytesIO(json.dumps({"access_token": "test-token"}).encode())

    monkeypatch.setattr(onedrive, "urlopen", urlopen)
    config = {**onedrive.DEFAULTS, "tenant_id": "tenant.example", "client_id": "legacy-app",
              "client_secret": onedrive._cipher(main).encrypt(b"test-secret").decode()}
    assert onedrive._access_token(main, config) == "test-token"
    assert requests[-1][0] == "https://login.microsoftonline.com/tenant.example/oauth2/v2.0/token"
    assert requests[-1][1]["grant_type"] == ["client_credentials"]
    assert requests[-1][1]["client_secret"] == ["test-secret"]
    onedrive._oauth_request({**config, "auth_mode": "personal"}, "token", {"grant_type": "refresh_token"})
    assert requests[-1][0] == "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
    assert "client_secret" not in requests[-1][1]

    def failed(*_, **__):
        raise HTTPError("https://login.microsoftonline.com", 400, "Bad Request", {},
                        io.BytesIO(b'{"error":"authorization_pending","error_description":"private"}'))

    monkeypatch.setattr(onedrive, "urlopen", failed)
    assert onedrive._oauth_request(config, "token", {}) == {"error": "authorization_pending"}
