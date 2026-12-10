from datetime import date
from uuid import uuid4
import os
import subprocess
import sys

from sqlalchemy.exc import IntegrityError
import pytest

from app import main
from test_multiweg import multiweg
from test_data_transfer import import_zip


def item(client, headers, **values):
    return client.post("/api/items", headers=headers, json={"title": "Wartung", "category": "Wartung", **values})


def test_optional_number_date_and_global_uniqueness(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    number = uuid4().hex
    created = item(client, first, number=f"  {number}  ", creation_date="2026-03-01")
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["number"] == number
    assert record["creation_date"] == "2026-03-01"
    assert item(client, second, number=number).status_code == 409
    for value in (None, "", "   "):
        response = item(client, first, number=value)
        assert response.status_code == 201, response.text
        assert response.json()["number"] is None
        assert response.json()["creation_date"] == date.today().isoformat()
    duplicate = item(client, first).json()
    assert client.patch(f"/api/items/{duplicate['id']}", headers=first, json={
        "title": "Duplikat", "category": "Test", "number": number,
    }).status_code == 409
    assert item(client, first, creation_date="2026-02-30").status_code == 422
    with main.SessionLocal() as db:
        db.add(main.WorkItem(community_id=int(first["X-Community-ID"]), title="Race", category="Test", number=number))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_company_fields_note_link_history_and_import(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    company = client.post("/api/contractors", headers=first, json={
        "name": "Fachbetrieb", "trades": ["Heizung"], "community_ids": [communities[0]],
    }).json()
    number = uuid4().hex
    body = {"title": "Heizungswartung", "category": "Wartung", "number": number,
            "contractor_id": company["id"], "contractor_contact_name": "Herr Test",
            "contractor_contact_phone": "+49 123", "creation_date": "2026-01-02", "description": "Termin abstimmen"}
    created = item(client, first, **body)
    assert created.status_code == 201, created.text
    record_id = created.json()["id"]
    assert created.json()["contractor_contact_name"] == "Herr Test"
    assert item(client, second, contractor_id=company["id"]).status_code == 400
    note = {"event_date": "2026-11-04", "title": body["title"], "notes": body["description"], "work_item_number": number}
    assert client.post("/api/events", headers=second, json=note).status_code == 400
    linked = client.post("/api/events", headers=first, json=note)
    assert linked.status_code == 201, linked.text
    assert linked.json()["work_item_number"] == number
    assert client.patch(f"/api/items/{record_id}", headers=first, json={**body, "number": number + "x"}).status_code == 409
    assert client.delete(f"/api/items/{record_id}", headers=first).status_code == 409
    revisions = client.get(f"/api/history/items/{record_id}", headers=first).json()["revisions"]
    original = revisions[0]
    changed = client.patch(f"/api/items/{record_id}", headers=first, json={**body, "contractor_contact_phone": "456"})
    assert changed.status_code == 200
    latest = client.get(f"/api/history/items/{record_id}", headers=first).json()["revisions"][0]
    restored = client.post(f"/api/history/items/{record_id}/{original['id']}/restore",
                           headers=first, json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    assert next(row for row in client.get("/api/items", headers=first).json() if row["id"] == record_id)["contractor_contact_phone"] == "+49 123"
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200
    assert import_zip(client, first, archive.content).status_code == 409
    note_id = linked.json()["id"]
    assert client.patch(f"/api/events/{note_id}", headers=first, json={**note, "work_item_number": ""}).status_code == 200
    assert client.delete(f"/api/items/{record_id}", headers=first).status_code == 204
    imported = import_zip(client, first, archive.content)
    assert imported.status_code == 201, imported.text
    imported_scope = {**first, "X-Community-ID": str(imported.json()["id"])}
    imported_item = client.get("/api/items", headers=imported_scope).json()[0]
    assert imported_item["creation_date"] == "2026-01-02"
    assert imported_item["number"] == number
    assert imported_item["contractor_id"] != company["id"]
    assert client.get("/api/events", headers=imported_scope).json()[0]["work_item_number"] == number


def test_company_contact_updates_keep_primary_fields_and_ids_consistent(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    response = client.post("/api/contractors", headers=headers, json={
        "name": "Kontaktbetrieb", "trades": ["Heizung"], "important": True, "contacts": [
            {"name": "Erster Kontakt", "phone": "+49 111", "email": "erster@example.com"},
            {"name": "Zweiter Kontakt", "phone": "+49 222", "email": "zweiter@example.com"},
            {"name": "Kontakt ohne Telefon"},
        ],
    })
    assert response.status_code == 201, response.text
    company = response.json()
    contacts = company["contacts"]
    contact_ids = [contact["id"] for contact in contacts]
    linked_response = item(client, headers, contractor_id=company["id"], contractor_contact_id=contact_ids[1])
    assert linked_response.status_code == 201, linked_response.text
    linked = linked_response.json()
    contacts[0].update(name="Erster geändert", phone="+49 333", email="neu@example.com")
    contacts[1].update(name="Zweiter geändert", phone="+49 444")
    body = {"name": company["name"], "trades": company["trades"], "important": True, "contacts": contacts}
    for legacy_fields in ({}, {
        "contact_person": "Veralteter Cache", "mobile": "+49 999", "contact_email": "alt@example.com",
    }):
        changed = client.patch(f"/api/contractors/{company['id']}", headers=headers, json={**body, **legacy_fields})
        assert changed.status_code == 200, changed.text
        listed = next(entry for entry in client.get("/api/contractors", headers=headers).json()
                      if entry["id"] == company["id"])
        dashboard = next(entry for entry in client.get("/api/dashboard", headers=headers).json()["important_contractors"]
                         if entry["id"] == company["id"])
        for record in (changed.json(), listed, dashboard):
            assert record["contact_person"] == "Erster geändert"
            assert record["mobile"] == "+49 333"
            assert record["contact_email"] == "neu@example.com"
            assert [contact["id"] for contact in record["contacts"]] == contact_ids
            assert record["contacts"][1]["phone"] == "+49 444"
            assert record["contacts"][2]["name"] == "Kontakt ohne Telefon"
    saved_item = next(entry for entry in client.get("/api/items", headers=headers).json() if entry["id"] == linked["id"])
    assert saved_item["contractor_contact_id"] == contact_ids[1]


def test_company_updates_preserve_unmatched_legacy_contact(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    body = {"name": "Gemischter Altbestand", "trades": ["Heizung"]}
    response = client.post("/api/contractors", headers=headers, json={
        **body, "contacts": [{"name": "Bestehender Kontakt", "phone": "+49 111"}],
    })
    assert response.status_code == 201, response.text
    company = response.json()
    contact_id = company["contacts"][0]["id"]
    with main.SessionLocal() as db:
        record = db.get(main.Contractor, company["id"])
        record.contact_person = "Zusätzlicher Altkontakt"
        record.mobile = "+49 999"
        record.contact_email = "alt@example.com"
        db.commit()
    for _ in range(2):
        response = client.patch(f"/api/contractors/{company['id']}", headers=headers, json=body)
        assert response.status_code == 200, response.text
        contacts = response.json()["contacts"]
        assert len(contacts) == 2
        assert contacts[0]["id"] == contact_id
        assert contacts[1]["name"] == "Zusätzlicher Altkontakt"
        assert contacts[1]["phone"] == "+49 999"
        assert contacts[1]["email"] == "alt@example.com"
        assert response.json()["mobile"] == "+49 111"


@pytest.mark.parametrize("legacy_fields", [
    {"contact_person": "Altbestand", "mobile": "+49 111", "contact_email": "alt@example.com"},
    {"mobile": "+49 111"},
    {"contact_email": "alt@example.com"},
])
def test_legacy_company_contacts_remain_editable_and_can_be_cleared(multiweg, legacy_fields):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    body = {"name": "Altbetrieb", "trades": ["Heizung"]}
    response = client.post("/api/contractors", headers=headers, json={**body, **legacy_fields})
    assert response.status_code == 201, response.text
    company = response.json()
    contact_id = company["contacts"][0]["id"]
    name = legacy_fields.get("contact_person", "Ansprechpartner")
    for fields in ({"mobile": "+49 222"}, {}):
        response = client.patch(f"/api/contractors/{company['id']}", headers=headers, json={**body, **fields})
        assert response.status_code == 200, response.text
        record = response.json()
        assert record["contacts"] == [{
            "id": contact_id, "name": name, "phone": "+49 222", "email": legacy_fields.get("contact_email", ""),
        }]
        assert record["contact_person"] == name
        assert record["mobile"] == "+49 222"
        assert record["contact_email"] == legacy_fields.get("contact_email", "")
    response = client.patch(f"/api/contractors/{company['id']}", headers=headers, json={
        **body, **legacy_fields, "contacts": [],
    })
    assert response.status_code == 200, response.text
    assert response.json()["contacts"] == []
    assert not any(response.json()[field] for field in ("contact_person", "mobile", "contact_email"))


def test_company_contact_registry_and_all_associated_records(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    company = client.post("/api/contractors", headers=headers, json={
        "name": "Kontaktbetrieb", "trades": ["Heizung"], "contacts": [
            {"name": "Frau Beispiel", "phone": "+49 111", "email": "frau@example.com"},
            {"name": "Herr Beispiel", "phone": "+49 222", "email": "herr@example.com"},
        ],
    })
    assert company.status_code == 201, company.text
    contacts = company.json()["contacts"]
    assert len(contacts) == 2
    contact_id = contacts[1]["id"]
    other = client.post("/api/contractors", headers=headers, json={
        "name": "Anderer Betrieb", "trades": ["Heizung"], "contacts": [{"name": "Falscher Kontakt"}],
    }).json()
    wrong_contact_id = other["contacts"][0]["id"]

    associated = [
        ("/api/items", {"title": "Vorgang", "category": "Wartung"}),
        ("/api/offers", {"subject": "Angebot"}),
        ("/api/warranties", {"title": "Gewährleistung"}),
        ("/api/inspections", {"object_name": "Heizung", "inspection_type": "Wartung", "due_date": "2027-01-01"}),
        ("/api/events", {"event_date": "2026-11-06", "title": "Ereignis", "notes": "Notiz"}),
    ]
    for endpoint, body in associated:
        response = client.post(endpoint, headers=headers, json={
            **body, "contractor_id": company.json()["id"], "contractor_contact_id": contact_id,
        })
        assert response.status_code == 201, response.text
        assert response.json()["contractor_contact_id"] == contact_id

    assert client.post("/api/items", headers=headers, json={
        "title": "Falsche Zuordnung", "category": "Wartung",
        "contractor_id": company.json()["id"], "contractor_contact_id": wrong_contact_id,
    }).status_code == 400
    changed = {key: value for key, value in company.json().items() if key not in {"id", "editable"}}
    changed["contacts"] = [contacts[0]]
    assert client.patch(f"/api/contractors/{company.json()['id']}", headers=headers, json=changed).status_code == 409

    project = client.post("/api/projects", headers=headers, json={
        "title": "Projekt", "implementing_contractor_id": company.json()["id"],
        "implementing_contact_id": contact_id,
        "tasks": [{"id": "task", "title": "Aufgabe", "contractor_id": company.json()["id"],
                   "contractor_contact_id": contact_id}],
    })
    assert project.status_code == 201, project.text
    assert project.json()["implementing_contact_id"] == contact_id
    assert project.json()["tasks"][0]["contractor_contact_id"] == contact_id
    archive = client.get("/api/settings/data-export", headers=headers)
    assert archive.status_code == 200, archive.text
    imported = import_zip(client, headers, archive.content)
    assert imported.status_code == 201, imported.text
    imported_headers = {**headers, "X-Community-ID": str(imported.json()["id"])}
    imported_company = next(entry for entry in client.get("/api/contractors", headers=imported_headers).json()
                           if entry["name"] == "Kontaktbetrieb")
    imported_contact_ids = {contact["id"] for contact in imported_company["contacts"]}
    assert contact_id not in imported_contact_ids
    imported_project = next(entry for entry in client.get("/api/projects", headers=imported_headers).json()
                            if entry["title"] == "Projekt")
    assert imported_project["implementing_contact_id"] in imported_contact_ids
    assert imported_project["tasks"][0]["contractor_contact_id"] in imported_contact_ids


def test_existing_database_migration_is_idempotent(tmp_path):
    proofs = tmp_path / "proofs"
    proofs.mkdir()
    environment = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'legacy.db'}",
                   "UPLOAD_DIR": str(tmp_path / "uploads"), "AUDIT_CHECKPOINT_DIR": str(proofs)}
    result = subprocess.run([sys.executable, "-c", """
from app import main as m
from sqlalchemy import text
m.seed_database()
with m.SessionLocal() as db:
    community = db.scalar(m.select(m.CommunityRecord).order_by(m.CommunityRecord.id))
    legacy_meter = m.Meter(name="Legacy", meter_number="", meter_type="Strom", building="",
        installation_location="Heizungskeller", unit="kWh", community_id=community.id)
    db.add(legacy_meter)
    db.flush()
    db.add(m.MeterReading(meter_id=legacy_meter.id, community_id=community.id,
        reading_date=m.date(2026, 1, 1), value=10, created_by="legacy"))
    db.add(m.MeterReading(meter_id=legacy_meter.id, community_id=community.id,
        reading_date=m.date(2026, 10, 25), reading_time=m.time(2, 30), value=11, created_by="legacy"))
    db.commit()
with m.engine.begin() as connection:
    expected = connection.execute(text("SELECT id, created_at FROM work_items ORDER BY id")).all()
    connection.execute(text("DROP INDEX uq_work_item_number"))
    for column in ("number", "creation_date", "contractor_id", "contractor_contact_name", "contractor_contact_phone"):
        connection.execute(text(f"ALTER TABLE work_items DROP COLUMN {column}"))
    connection.execute(text("ALTER TABLE event_notes DROP COLUMN work_item_number"))
raw = m.engine.raw_connection()
try:
    cursor = raw.cursor()
    cursor.execute("PRAGMA foreign_keys=OFF")
    cursor.execute("BEGIN")
    cursor.execute('''CREATE TABLE meters_legacy (
        id INTEGER NOT NULL PRIMARY KEY, name VARCHAR(180) NOT NULL, meter_number VARCHAR(120) NOT NULL,
        meter_type VARCHAR(80) NOT NULL, building VARCHAR(120) NOT NULL, location VARCHAR(240) NOT NULL,
        unit VARCHAR(20) NOT NULL, is_active BOOLEAN NOT NULL, replaces_meter_id INTEGER,
        replacement_date DATE, replaced_at DATE, created_at DATETIME NOT NULL, community_id INTEGER NOT NULL,
        CONSTRAINT uq_meter_community_number UNIQUE (community_id, meter_number),
        CONSTRAINT uq_meter_replacement_previous UNIQUE (replaces_meter_id),
        FOREIGN KEY(replaces_meter_id) REFERENCES meters (id) ON DELETE RESTRICT,
        FOREIGN KEY(community_id) REFERENCES communities (id))''')
    cursor.execute('''INSERT INTO meters_legacy SELECT id, name, meter_number, meter_type, building,
        location, unit, is_active, replaces_meter_id, replacement_date, replaced_at, created_at, community_id FROM meters''')
    cursor.execute("DROP TABLE meters")
    cursor.execute("ALTER TABLE meters_legacy RENAME TO meters")
    cursor.execute("CREATE INDEX ix_meters_community_id ON meters (community_id)")
    cursor.execute('''CREATE TABLE meter_readings_legacy (
        id INTEGER NOT NULL PRIMARY KEY, meter_id INTEGER NOT NULL, community_id INTEGER NOT NULL,
        reading_date DATE NOT NULL, reading_time TIME NOT NULL, value NUMERIC(16, 3) NOT NULL, created_by VARCHAR(255) NOT NULL,
        is_replacement_reading BOOLEAN NOT NULL, created_at DATETIME NOT NULL,
        CONSTRAINT uq_meter_reading_timestamp UNIQUE (meter_id, reading_date, reading_time),
        FOREIGN KEY(meter_id) REFERENCES meters (id) ON DELETE CASCADE,
        FOREIGN KEY(community_id) REFERENCES communities (id))''')
    cursor.execute('''INSERT INTO meter_readings_legacy SELECT id, meter_id, community_id, reading_date,
        reading_time, value, created_by, is_replacement_reading, created_at FROM meter_readings''')
    cursor.execute("DROP TABLE meter_readings")
    cursor.execute("ALTER TABLE meter_readings_legacy RENAME TO meter_readings")
    cursor.execute("CREATE INDEX ix_meter_readings_meter_id ON meter_readings (meter_id)")
    raw.commit()
except Exception:
    raw.rollback()
    raise
finally:
    raw.cursor().execute("PRAGMA foreign_keys=ON")
    raw.close()
m.seed_database()
m.seed_database()
with m.SessionLocal() as db:
    for record_id, created_at in expected:
        record = db.get(m.WorkItem, record_id)
        assert record.creation_date.isoformat() == str(created_at)[:10]
        assert record.number is None
        assert record.contractor_contact_phone == ""
    legacy_meter = db.scalar(m.select(m.Meter))
    assert legacy_meter.meter_number is None
    old_reading = db.scalar(m.select(m.MeterReading).where(m.MeterReading.reading_date == m.date(2026, 1, 1)))
    assert old_reading.reading_time == m.time.min
    ambiguous = db.scalar(m.select(m.MeterReading).where(m.MeterReading.reading_date == m.date(2026, 10, 25)))
    assert ambiguous.reading_fold == 1
    db.add(m.MeterReading(meter_id=legacy_meter.id, community_id=legacy_meter.community_id,
        reading_date=m.date(2026, 1, 1), reading_time=m.time(10, 0), value=11, created_by="new"))
    db.add(m.Meter(name="Another sensor", meter_number=None, meter_type="Temperatur", building="",
        installation_location="Heizungskeller", unit="°C", community_id=legacy_meter.community_id))
    db.commit()
m.engine.dispose()
"""], env=environment, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_resolution_links_multiple_items_scope_and_history(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    numbers = [uuid4().hex, uuid4().hex]
    records = [item(client, first, number=number).json() for number in numbers]
    body = {"number": "B-1", "title": "Wartungen beschließen", "work_item_numbers": numbers}
    assert client.post("/api/resolutions", headers=second, json=body).status_code == 400
    assert client.post("/api/resolutions", headers=first, json={**body, "work_item_numbers": [numbers[0]] * 2}).status_code == 422
    created = client.post("/api/resolutions", headers=first, json=body)
    assert created.status_code == 201, created.text
    resolution_id = created.json()["id"]
    assert created.json()["work_item_numbers"] == numbers
    assert client.delete(f"/api/items/{records[0]['id']}", headers=first).status_code == 409
    assert client.patch(f"/api/items/{records[0]['id']}", headers=first, json={
        "title": "Wartung", "category": "Wartung", "number": "changed",
    }).status_code == 409
    original = client.get(f"/api/history/resolutions/{resolution_id}", headers=first).json()["revisions"][0]
    assert client.patch(f"/api/resolutions/{resolution_id}", headers=first, json={**body, "work_item_numbers": []}).status_code == 200
    latest = client.get(f"/api/history/resolutions/{resolution_id}", headers=first).json()["revisions"][0]
    restored = client.post(f"/api/history/resolutions/{resolution_id}/{original['id']}/restore",
                           headers=first, json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    assert next(entry for entry in client.get("/api/resolutions", headers=first).json() if entry["id"] == resolution_id)["work_item_numbers"] == numbers


def test_company_emails_and_template_item_report(multiweg):
    from io import BytesIO
    from pypdf import PdfReader
    from test_reporting import restore_rights, set_rights

    client, _, scopes, _, board, _ = multiweg
    first, second, _ = scopes
    company_body = {"name": "Fachbetrieb", "trades": ["Heizung"], "email": "firma@example.com",
                    "contact_email": "kontakt@example.com"}
    assert client.post("/api/contractors", headers=first, json={**company_body, "contact_email": "invalid"}).status_code == 422
    company = client.post("/api/contractors", headers=first, json=company_body).json()
    assert company["contact_email"] == "kontakt@example.com"
    number = uuid4().hex
    record = item(client, first, number=number, contractor_id=company["id"], creation_date="2026-03-01").json()
    note = {"event_date": "2026-11-04", "title": "Verknüpfte Notiz", "notes": "<b>Nur Text</b>", "work_item_number": number}
    assert client.post("/api/events", headers=first, json=note).status_code == 201
    assert client.post("/api/resolutions", headers=first, json={
        "number": "B-2", "title": "Verknüpfter Beschluss", "work_item_numbers": [number],
    }).status_code == 201
    endpoint = f"/api/reports/items/{record['id']}/pdf"
    assert client.get(endpoint, headers=second).status_code == 404
    response = client.get(endpoint, headers=first)
    assert response.status_code == 200, response.text
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    for value in (number, "01.03.2026", "Verknüpfte Notiz", "Verknüpfter Beschluss", "firma@example.com", "kontakt@example.com", "<b>Nur Text</b>"):
        assert value in text
    assert "attachment" in response.headers["content-disposition"]
    previous = set_rights({"events": {"view": False, "create": False, "edit": False, "delete": False},
                           "contractors": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        response = client.get(endpoint, headers={**board, "X-Community-ID": first["X-Community-ID"]})
        assert response.status_code == 200, response.text
        text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
        assert "Verknüpfte Notiz" not in text
        assert "firma@example.com" not in text
        assert "Verknüpfter Beschluss" in text
    finally:
        restore_rights(previous)


@pytest.mark.parametrize("notes", ["Aktuelle Prüfungsnotiz\nWartung abstimmen.", ""])
def test_inspection_work_item_uses_submitted_notes(multiweg, notes):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    body = {"object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2027-01-01"}
    response = client.post("/api/inspections", headers=headers, json={
        **body, "notes": "Ursprüngliche Prüfungsnotiz", "create_work_item": True,
    })
    assert response.status_code == 201, response.text
    inspection = response.json()
    original_item_id = inspection["work_item_ids"][0]
    changed = client.patch(f"/api/inspections/{inspection['id']}", headers=headers, json={
        **body, "notes": notes, "create_work_item": True,
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["notes"] == notes
    ids = changed.json()["work_item_ids"]
    assert len(ids) == 2
    assert ids[0] == original_item_id
    items = {entry["id"]: entry for entry in client.get("/api/items", headers=headers).json()}
    assert items[original_item_id]["description"] == "Ursprüngliche Prüfungsnotiz"
    assert items[ids[1]]["description"] == notes

    created = client.post("/api/inspections", headers=headers, json={
        **body, "notes": notes, "create_work_item": True,
    })
    assert created.status_code == 201, created.text
    new_item_id = created.json()["work_item_ids"][0]
    items = {entry["id"]: entry for entry in client.get("/api/items", headers=headers).json()}
    assert items[new_item_id]["description"] == notes


@pytest.mark.parametrize("area,body", [
    ("projects", {"title": "Projekt"}),
    ("warranties", {"title": "Gewährleistung"}),
    ("offers", {"subject": "Angebot", "supplier": "Firma"}),
    ("inspections", {"object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2027-01-01"}),
    ("resolutions", {"number": "B", "title": "Beschluss"}),
    ("events", {"title": "Ereignis", "event_date": "2026-11-06", "notes": "Notiz"}),
    ("agenda", {"title": "Versammlung"}),
    ("contractors", {"name": "Firma", "trades": ["Heizung"]}),
])
def test_activity_links_multiple_unnumbered_items_and_atomic_creation(multiweg, area, body):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    records = [item(client, first).json(), item(client, first).json()]
    ids = [record["id"] for record in records]
    assert client.post(f"/api/{area}", headers=second, json={**body, "work_item_ids": ids}).status_code == 400
    assert client.post(f"/api/{area}", headers=first, json={**body, "work_item_ids": [ids[0]] * 2}).status_code == 422
    before = len(client.get("/api/items", headers=first).json())
    created = client.post(f"/api/{area}", headers=first, json={**body, "work_item_ids": ids, "create_work_item": False})
    assert created.status_code == 201, created.text
    assert created.json()["work_item_ids"] == ids
    record_id = created.json()["id"]
    for item_id in ids:
        activities = client.get(f"/api/items/{item_id}/activities", headers=first)
        assert activities.status_code == 200
        assert any(row["area"] == area and row["id"] == record_id for row in activities.json())
        assert client.get(f"/api/items/{item_id}/activities", headers=second).status_code == 404
        assert client.delete(f"/api/items/{item_id}", headers=first).status_code == 409
    assert len(client.get("/api/items", headers=first).json()) == before
    retained = client.patch(f"/api/{area}/{record_id}", headers=first, json=body)
    assert retained.status_code == 200, retained.text
    assert retained.json()["work_item_ids"] == ids
    changed = client.patch(f"/api/{area}/{record_id}", headers=first, json={**body, "work_item_ids": []})
    assert changed.status_code == 200, changed.text
    assert changed.json()["work_item_ids"] == []
    auto = client.post(f"/api/{area}", headers=first, json={**body, "create_work_item": True})
    assert auto.status_code == 201, auto.text
    assert len(auto.json()["work_item_ids"]) == 1
    follow_up = next(row for row in client.get("/api/items", headers=first).json() if row["id"] == auto.json()["work_item_ids"][0])
    assert follow_up["status"] == "Offen"


def test_document_links_history_export_import_and_shared_company_scoping(multiweg):
    client, admin, scopes, communities, _, _ = multiweg
    first, second, _ = scopes
    first_item = item(client, first).json()
    second_item = item(client, second).json()
    company_body = {"name": "Geteilt", "trades": ["Heizung"], "community_ids": communities[:2]}
    company = client.post("/api/contractors", headers=first, json={
        **company_body, "work_item_ids": [first_item["id"]],
    }).json()
    changed = client.patch(f"/api/contractors/{company['id']}", headers=second, json={
        **company_body, "work_item_ids": [second_item["id"]],
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["work_item_ids"] == [second_item["id"]]
    assert client.get(f"/api/contractors/{company['id']}", headers=first).json()["work_item_ids"] == [first_item["id"]]
    for invalid in ([-1], [first_item["id"]] * 2):
        rejected = client.post("/api/documents", headers=first, params={
            "name": "Ungültig.pdf", "work_item_ids": invalid, "create_work_item": True,
        }, files={"file": ("Ungültig.pdf", b"%PDF-links", "application/pdf")})
        assert rejected.status_code == 422
    uploaded = client.post("/api/documents", headers=first, params={
        "name": "Verknüpft.pdf", "work_item_ids": [first_item["id"]],
    }, files={"file": ("Verknüpft.pdf", b"%PDF-links", "application/pdf")})
    assert uploaded.status_code == 201, uploaded.text
    doc = uploaded.json()
    assert doc["work_item_ids"] == [first_item["id"]]
    original = client.get(f"/api/history/documents/{doc['id']}", headers=first).json()["revisions"][0]
    changed = client.patch(f"/api/documents/{doc['id']}", headers=first, json={
        "name": doc["name"], "category": doc["category"], "version": "1", "work_item_ids": [],
    })
    assert changed.status_code == 200, changed.text
    latest = client.get(f"/api/history/documents/{doc['id']}", headers=first).json()["revisions"][0]
    restored = client.post(f"/api/history/documents/{doc['id']}/{original['id']}/restore", headers=first,
                           json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    newest = next(row for row in client.get("/api/documents", headers=first).json() if row["id"] == restored.json()["id"])
    assert newest["work_item_ids"] == [first_item["id"]]
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200, archive.text
    imported = import_zip(client, admin, archive.content)
    assert imported.status_code == 201, imported.text
    target = {**admin, "X-Community-ID": str(imported.json()["id"])}
    imported_item = client.get("/api/items", headers=target).json()[0]
    assert imported_item["id"] != first_item["id"]
    for area in ("contractors", "documents"):
        assert all(row["work_item_ids"] == [imported_item["id"]] for row in client.get(f"/api/{area}", headers=target).json())


def test_activity_link_permissions_rollback_and_hidden_activities(multiweg):
    from test_reporting import restore_rights, set_rights

    client, _, scopes, _, board, _ = multiweg
    first = scopes[0]
    board_scope = {**board, "X-Community-ID": first["X-Community-ID"]}
    record = item(client, first).json()
    previous = set_rights({"items": {"create": False}, "warranties": {"view": False}})
    try:
        before = client.get("/api/projects", headers=first).json()
        assert client.post("/api/projects", headers=board_scope, json={
            "title": "Nicht anlegen", "create_work_item": True,
        }).status_code == 403
        assert client.get("/api/projects", headers=first).json() == before
        assert client.post("/api/projects", headers=board_scope, json={
            "title": "Bestehender Vorgang", "work_item_ids": [record["id"]],
        }).status_code == 201
        assert client.post("/api/warranties", headers=first, json={
            "title": "Verborgene Aktivität", "work_item_ids": [record["id"]],
        }).status_code == 201
        response = client.get(f"/api/items/{record['id']}/activities", headers=board_scope)
        assert response.status_code == 200
        assert {row["area"] for row in response.json()} == {"projects"}
    finally:
        restore_rights(previous)


def test_item_report_includes_id_linked_activities_without_number(multiweg):
    from io import BytesIO
    from pypdf import PdfReader

    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    record = item(client, first).json()
    assert client.post("/api/events", headers=first, json={
        "title": "ID-verknüpfte Notiz", "notes": "Notizinhalt", "event_date": "2026-11-06",
        "work_item_ids": [record["id"]],
    }).status_code == 201
    assert client.post("/api/projects", headers=first, json={
        "title": "ID-verknüpftes Projekt", "work_item_ids": [record["id"]],
    }).status_code == 201
    response = client.get(f"/api/reports/items/{record['id']}/pdf", headers=first)
    assert response.status_code == 200, response.text
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    assert "ID-verknüpfte Notiz" in text
    assert "ID-verknüpftes Projekt" in text


@pytest.mark.parametrize("area,body", [
    ("projects", {"title": "Verknüpftes Projekt"}),
    ("warranties", {"title": "Verknüpfte Gewährleistung"}),
    ("offers", {"subject": "Verknüpftes Angebot", "supplier": "Testfirma"}),
    ("inspections", {"object_name": "Anlage", "inspection_type": "Wartung", "due_date": "2027-01-01"}),
    ("resolutions", {"title": "Verknüpfter Beschluss", "number": "B-1"}),
    ("events", {"title": "Verknüpfte Notiz", "notes": "Notiz", "event_date": "2026-11-08"}),
    ("agenda", {"title": "Verknüpfter TOP"}),
    ("contractors", {"name": "Verknüpfte Firma", "trades": ["Heizung"]}),
])
def test_record_links_are_bidirectional_and_editable_from_the_item(multiweg, area, body):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    record = item(client, headers, title="Vorgang für Rückverweise", number=uuid4().hex, status="Erledigt").json()
    activity = client.post(f"/api/{area}", headers=headers, json={
        **body, "work_item_ids": [record["id"]], "create_work_item": False,
    })
    assert activity.status_code == 201, activity.text
    activity_id = activity.json()["id"]
    for source_area, source_id, target_area, target_id in (
        ("items", record["id"], area, activity_id), (area, activity_id, "items", record["id"]),
    ):
        response = client.get(f"/api/record-links/{source_area}/{source_id}", headers=headers)
        assert response.status_code == 200, response.text
        assert any(entry["area"] == target_area and entry["id"] == target_id and entry["can_change"]
                   for entry in response.json())
        if target_area == "items":
            backlink = next(entry for entry in response.json() if entry["area"] == "items" and entry["id"] == target_id)
            assert backlink["number"] == record["number"]
            assert backlink["title"] == record["title"]
        assert client.get(f"/api/record-links/{source_area}/{source_id}", headers=scopes[1]).status_code == 404
    changed = client.patch(f"/api/items/{record['id']}", headers=headers, json={
        "title": "Gemeinsam geändert", "category": "Wartung", "status": "Erledigt",
        "link_changes": [{"area": area, "id": activity_id, "linked": False}],
    })
    assert changed.status_code == 200, changed.text
    assert client.get(f"/api/record-links/{area}/{activity_id}", headers=headers).json() == []
    relinked = client.patch(f"/api/items/{record['id']}", headers=headers, json={
        "title": "Gemeinsam geändert", "category": "Wartung", "status": "Erledigt",
        "link_changes": [{"area": area, "id": activity_id, "linked": True}],
    })
    assert relinked.status_code == 200, relinked.text
    rows = client.get(f"/api/record-links/{area}/{activity_id}", headers=headers).json()
    assert any(entry["area"] == "items" and entry["id"] == record["id"] for entry in rows)
    assert client.delete(f"/api/record-links/{area}/{activity_id}/items/{record['id']}", headers=headers).status_code == 204
    assert any(entry["id"] == record["id"] for entry in client.get("/api/items", headers=headers).json())
    assert any(entry["id"] == activity_id for entry in client.get(f"/api/{area}", headers=headers).json())


@pytest.mark.parametrize("area,body", [
    ("items", {"title": "Vorgang", "category": "Wartung"}),
    ("projects", {"title": "Projekt"}),
    ("offers", {"subject": "Angebot", "supplier": "Testfirma", "create_work_item": False}),
    ("resolutions", {"title": "Beschluss", "number": "B-2"}),
    ("inspections", {"object_name": "Anlage", "inspection_type": "Wartung", "due_date": "2027-01-01"}),
    ("warranties", {"title": "Gewährleistung"}),
])
def test_document_references_are_complete_and_can_be_changed_in_document_editor(multiweg, area, body):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    document = client.post("/api/documents", headers=headers, params={"name": "Nachweis.pdf"},
                           files={"file": ("Nachweis.pdf", b"%PDF-links", "application/pdf")}).json()
    latest = client.post("/api/documents", headers=headers, params={
        "name": "Nachweis.pdf", "category": document["category"], "version": "2",
    }, files={"file": ("Nachweis-v2.pdf", b"%PDF-links-v2", "application/pdf")})
    assert latest.status_code == 201, latest.text
    created = client.post(f"/api/{area}", headers=headers, json={**body, "document_ids": [document["id"]]})
    assert created.status_code == 201, created.text
    activity = created.json()
    links = client.get(f"/api/record-links/documents/{document['id']}", headers=headers).json()
    assert any(entry["area"] == area and entry["id"] == activity["id"] for entry in links)
    linked_document = next(entry for entry in client.get(f"/api/record-links/{area}/{activity['id']}", headers=headers).json()
                           if entry["area"] == "documents" and entry["id"] == document["id"])
    assert linked_document["version"] == document["version"]
    assert linked_document["version_count"] == 2
    assert linked_document["is_latest"] is False
    assert linked_document["latest_version"] == "2"
    for linked in (False, True):
        changed = client.patch(f"/api/documents/{document['id']}", headers=headers, json={
            "name": document["name"], "category": document["category"], "version": document["version"],
            "link_changes": [{"area": area, "id": activity["id"], "linked": linked}],
        })
        assert changed.status_code == 200, changed.text
        rows = client.get(f"/api/record-links/{area}/{activity['id']}", headers=headers).json()
        assert any(entry["area"] == "documents" and entry["id"] == document["id"] for entry in rows) == linked


def test_record_link_options_are_searchable_and_paged_but_always_include_linked(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    marker = uuid4().hex[:8]
    work = item(client, headers, title=f"Quelle {marker}").json()
    offers = [client.post("/api/offers", headers=headers, json={
        "subject": f"Angebot {marker} {index}", "supplier": "Firma", "work_item_ids": [work["id"]] if index == 0 else [],
    }).json() for index in range(5)]
    base = f"/api/record-links/items/{work['id']}"
    everything = client.get(base, headers=headers, params={"options": "true", "area_filter": "offers"})
    assert everything.status_code == 200
    assert everything.headers["X-Total-Count"] == "4"
    page = client.get(base, headers=headers, params={"options": "true", "area_filter": "offers", "q": marker, "limit": 2})
    rows = page.json()
    assert page.headers["X-Total-Count"] == "4"
    assert [row["linked"] for row in rows].count(True) == 1 and len(rows) == 3
    second = client.get(base, headers=headers, params={"options": "true", "area_filter": "offers", "q": marker, "limit": 2, "offset": 2}).json()
    assert {row["id"] for row in rows if not row["linked"]}.isdisjoint({row["id"] for row in second if not row["linked"]})
    assert len([row for row in second if not row["linked"]]) == 2
    narrowed = client.get(base, headers=headers, params={"options": "true", "area_filter": "offers", "q": f"{marker} 3"}).json()
    assert [row["id"] for row in narrowed if not row["linked"]] == [offers[3]["id"]]
    assert any(row["linked"] for row in narrowed), "Linked entries must stay visible regardless of the search."
    assert all(row["area"] != "offers" for row in client.get(base, headers=headers, params={"options": "true", "skip_areas": "offers"}).json())
    assert client.get(base, headers=headers, params={"options": "true", "limit": 0}).status_code == 422


def test_unlink_removes_duplicate_and_legacy_edges_but_preserves_other_links(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    number = uuid4().hex
    first = item(client, headers, number=number).json()
    second = item(client, headers).json()
    document = client.post("/api/documents", headers=headers, params={
        "name": "Doppelt.pdf", "work_item_ids": [first["id"], second["id"]],
    }, files={"file": ("Doppelt.pdf", b"%PDF-links", "application/pdf")}).json()
    assert client.patch(f"/api/items/{first['id']}", headers=headers, json={
        "title": first["title"], "category": first["category"], "number": number, "document_ids": [document["id"]],
    }).status_code == 200
    links = client.get(f"/api/record-links/items/{first['id']}", headers=headers).json()
    assert len([entry for entry in links if entry["area"] == "documents"]) == 1
    assert client.delete(f"/api/record-links/items/{first['id']}/documents/{document['id']}", headers=headers).status_code == 204
    saved = next(row for row in client.get("/api/documents", headers=headers).json() if row["id"] == document["id"])
    assert saved["work_item_ids"] == [second["id"]]
    legacy = client.post("/api/resolutions", headers=headers, json={
        "title": "Alte Nummernverknüpfung", "number": "B-3", "work_item_numbers": [number],
    }).json()
    assert client.delete(f"/api/record-links/items/{first['id']}/resolutions/{legacy['id']}", headers=headers).status_code == 204
    assert next(row for row in client.get("/api/resolutions", headers=headers).json() if row["id"] == legacy["id"])["work_item_numbers"] == []
    assert client.delete(f"/api/items/{first['id']}", headers=headers).status_code == 204


def test_company_reverse_links_include_assignments_and_project_tasks(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    company = client.post("/api/contractors", headers=headers, json={
        "name": "Ausführende Firma", "trades": ["Heizung"], "contacts": [{"name": "Kontakt"}],
    }).json()
    contact_id = company["contacts"][0]["id"]
    work = item(client, headers, contractor_id=company["id"], contractor_contact_id=contact_id).json()
    project = client.post("/api/projects", headers=headers, json={
        "title": "Projekt mit Firmenaufgaben", "implementing_contractor_id": company["id"],
        "implementing_contact_id": contact_id, "tasks": [
            {"id": "task-1", "title": "Mit Firma", "contractor_id": company["id"], "contractor_contact_id": contact_id},
            {"id": "task-2", "title": "Unabhängig"},
        ],
    }).json()
    links = client.get(f"/api/record-links/contractors/{company['id']}", headers=headers).json()
    assert {(entry["area"], entry["id"]) for entry in links} == {("items", work["id"]), ("projects", project["id"])}
    assert client.delete(f"/api/record-links/contractors/{company['id']}/projects/{project['id']}", headers=headers).status_code == 204
    saved = next(row for row in client.get("/api/projects", headers=headers).json() if row["id"] == project["id"])
    assert saved["implementing_contractor_id"] is None and saved["implementing_contact_id"] is None
    assert saved["tasks"][0]["contractor_id"] is None and saved["tasks"][0]["contractor_contact_id"] is None
    assert saved["tasks"][1]["title"] == "Unabhängig"
    assert any(entry["id"] == work["id"] for entry in client.get(f"/api/record-links/contractors/{company['id']}", headers=headers).json())


def test_link_changes_enforce_owner_permissions_and_rollback_the_entire_edit(multiweg):
    from test_reporting import restore_rights, set_rights

    client, _, scopes, _, board, _ = multiweg
    headers = scopes[0]
    scoped_board = {**board, "X-Community-ID": headers["X-Community-ID"]}
    record = item(client, headers, title="Unverändert").json()
    offer = client.post("/api/offers", headers=headers, json={
        "subject": "Geschütztes Angebot", "supplier": "Testfirma", "work_item_ids": [record["id"]], "create_work_item": False,
    }).json()
    previous = set_rights({"offers": {"edit": False}})
    try:
        links = client.get(f"/api/record-links/items/{record['id']}", headers=scoped_board).json()
        assert not links[0]["can_change"] and not links[0]["can_edit"]
        changed = client.patch(f"/api/items/{record['id']}", headers=scoped_board, json={
            "title": "Darf nicht gespeichert werden", "category": "Wartung",
            "link_changes": [{"area": "offers", "id": offer["id"], "linked": False}],
        })
        assert changed.status_code == 403, changed.text
        assert next(row for row in client.get("/api/items", headers=headers).json() if row["id"] == record["id"])["title"] == "Unverändert"
        assert client.delete(f"/api/record-links/items/{record['id']}/offers/{offer['id']}", headers=scoped_board).status_code == 403
    finally:
        restore_rights(previous)
    hidden = client.post("/api/offers", headers=scopes[1], json={"subject": "Andere WEG", "supplier": "Testfirma", "create_work_item": False}).json()
    changed = client.patch(f"/api/items/{record['id']}", headers=headers, json={
        "title": "Ebenso nicht gespeichert", "category": "Wartung",
        "link_changes": [{"area": "offers", "id": offer["id"], "linked": False},
                         {"area": "offers", "id": hidden["id"], "linked": True}],
    })
    assert changed.status_code == 404, changed.text
    assert any(entry["id"] == offer["id"] for entry in client.get(f"/api/record-links/items/{record['id']}", headers=headers).json())


def test_document_version_switch_updates_both_directions_without_deleting_versions(multiweg):
    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    record = item(client, headers).json()
    old = client.post("/api/documents", headers=headers, params={
        "name": "Versionsnachweis.pdf", "version": "1", "work_item_ids": [record["id"]],
    }, files={"file": ("Nachweis.pdf", b"%PDF-version-1", "application/pdf")}).json()
    new = client.post("/api/documents", headers=headers, params={
        "name": old["name"], "version": "2",
    }, files={"file": ("Nachweis.pdf", b"%PDF-version-2", "application/pdf")}).json()
    changed = client.patch(f"/api/items/{record['id']}", headers=headers, json={
        "title": record["title"], "category": record["category"], "link_changes": [
            {"area": "documents", "id": old["id"], "linked": False},
            {"area": "documents", "id": new["id"], "linked": True},
        ],
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["document_ids"] == [new["id"]]
    links = client.get(f"/api/record-links/items/{record['id']}", headers=headers).json()
    assert [entry["id"] for entry in links if entry["area"] == "documents"] == [new["id"]]
    versions = client.get("/api/documents?include_versions=true", headers=headers).json()
    assert next(row for row in versions if row["id"] == old["id"])["work_item_ids"] == []
    assert {old["id"], new["id"]}.issubset({row["id"] for row in versions})
