from io import BytesIO
import json
import zipfile

import pytest
from sqlalchemy.exc import SQLAlchemyError

from test_multiweg import multiweg


def unpack(content):
    with zipfile.ZipFile(BytesIO(content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def pack(files):
    result = BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return result.getvalue()


def import_zip(client, headers, content, name="ZZZ Importierte WEG", legacy_timezone=""):
    return client.post("/api/settings/data-import", headers=headers, data={"name": name, "legacy_meter_timezone": legacy_timezone},
                       files={"file": ("weg.zip", content, "application/zip")})


def test_temperature_rules_survive_weg_transfer(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    sensor = client.post("/api/meters", headers=scope, json={
        "name": "Fühler", "meter_number": "", "meter_type": "Temperatur",
        "installation_location": "Heizungskeller", "unit": "°C",
    })
    assert sensor.status_code == 201, sensor.text
    sensor_id = sensor.json()["id"]
    for reading_fold, value in (("0", "-4"), ("1", "-2")):
        reading = client.post(f"/api/meters/{sensor_id}/readings", headers=scope, data={
            "reading_date": "2026-10-25", "reading_time": "02:30", "reading_fold": reading_fold, "value": value,
        })
        assert reading.status_code == 201, reading.text
    response = client.post("/api/meter-alert-rules", headers=scope, json={
        "scope": "meter", "meter_id": sensor_id, "check_type": "temperature_low",
        "warn_threshold": -1, "critical_threshold": -3,
    })
    assert response.status_code == 201, response.text
    exported = client.get("/api/settings/data-export", headers=scope)
    assert exported.status_code == 200
    files = unpack(exported.content)
    manifest = json.loads(files["manifest.json"])
    assert manifest["meter_timezone"] == "Europe/Berlin"
    manifest["meter_timezone"] = "Europe/London"
    files["manifest.json"] = json.dumps(manifest).encode()
    before = len(client.get("/api/communities", headers=scope).json())
    assert import_zip(client, scope, pack(files), "Unpassende Zeitzone").status_code == 409
    assert len(client.get("/api/communities", headers=scope).json()) == before
    manifest["version"] = 2
    manifest.pop("meter_timezone")
    files["manifest.json"] = json.dumps(manifest).encode()
    assert import_zip(client, scope, pack(files), "Unbestätigt").status_code == 409
    assert import_zip(client, scope, pack(files), "Falsche Angabe", "Europe/London").status_code == 409
    legacy = import_zip(client, scope, pack(files), "Bestätigt", "Europe/Berlin")
    assert legacy.status_code == 201, legacy.text
    imported = import_zip(client, scope, exported.content)
    assert imported.status_code == 201, imported.text
    target = {**scope, "X-Community-ID": str(imported.json()["id"])}
    rules = client.get("/api/meter-alert-rules", headers=target).json()
    assert len(rules) == 1
    assert rules[0]["check_type"] == "temperature_low"
    assert rules[0]["warn_threshold"] == -1
    assert rules[0]["critical_threshold"] == -3
    restored = client.get("/api/meters", headers=target).json()
    restored_sensor = next(entry for entry in restored if entry["name"] == "Fühler")
    readings = client.get(f"/api/meters/{restored_sensor['id']}/readings", headers=target).json()
    assert [(entry["reading_time"], entry["reading_fold"], entry["value"]) for entry in readings] == [
        ("02:30:00", 1, -2), ("02:30:00", 0, -4)]


def test_rollover_and_temperature_threshold_survive_weg_transfer(multiweg):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    meter = client.post("/api/meters", headers=scope, json={
        "name": "Überlauf", "meter_number": "ROLLOVER", "meter_type": "Strom",
        "installation_location": "Heizungskeller", "unit": "kWh",
    }).json()
    url = f"/api/meters/{meter['id']}/readings"
    assert client.post(url, headers=scope, data={"reading_date": "2026-01-01", "value": "99990"}).status_code == 201
    assert client.post(url, headers=scope, data={
        "reading_date": "2026-01-02", "value": "5", "rollover_modulus": "100000",
    }).status_code == 201
    sensor = client.post("/api/meters", headers=scope, json={
        "name": "Fühler", "meter_number": "", "meter_type": "Temperatur",
        "installation_location": "Heizungskeller", "unit": "°C", "temperature_stale_hours": 72,
    })
    assert sensor.status_code == 201
    exported = client.get("/api/settings/data-export", headers=scope)
    files = unpack(exported.content)
    manifest = json.loads(files["manifest.json"])
    rollover_row = next(row for row in manifest["records"]["meter_readings"] if row["data"]["rollover_modulus"] is not None)
    rollover_row["data"]["rollover_modulus"] = "500"
    files["manifest.json"] = json.dumps(manifest).encode()
    before = len(client.get("/api/communities", headers=scope).json())
    assert import_zip(client, scope, pack(files), "Ungültiger Überlauf").status_code == 400
    assert len(client.get("/api/communities", headers=scope).json()) == before
    imported = import_zip(client, scope, exported.content)
    assert imported.status_code == 201, imported.text
    target = {**scope, "X-Community-ID": str(imported.json()["id"])}
    meters = client.get("/api/meters", headers=target).json()
    assert next(item for item in meters if item["name"] == "Fühler")["temperature_stale_hours"] == 72
    restored_meter = next(item for item in meters if item["name"] == "Überlauf")
    readings = client.get(f"/api/meters/{restored_meter['id']}/readings", headers=target).json()
    assert readings[0]["rollover_modulus"] == 100000
    assert readings[0]["difference"] == 15


def test_roundtrip_preserves_files_links_projects_and_scoping(multiweg):
    client, admin, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    source = client.get("/api/settings", headers=first).json()
    details = {key: value for key, value in source["community"].items() if key != "id"}
    details.update(management_name="Verwaltung Beispiel", waste_calendar_url="https://example.com/abfall.ics")
    details["waste_calendar"]["occurrences"] = 4
    details["waste_calendar"]["next_year_url"] = "https://example.com/{year}.ics"
    details["waste_calendar"]["next_year_start_days"] = 123
    assert client.put("/api/settings/community", headers=first, json=details).status_code == 200
    document = client.post("/api/documents", headers=first,
                          params={"name": "Original.pdf", "category": "Allgemein", "document_date": "2026-10-01"},
                          files={"file": ("Original.pdf", b"%PDF-exchange", "application/pdf")}).json()
    contractor = client.post("/api/contractors", headers=first, json={
        "name": "Geteilte Firma", "trades": ["Heizung", "Wasser"], "phone": "123", "mobile": "456",
        "community_ids": communities[:2], "website": "https://example.com", "important": True,
    }).json()
    for area, body in (
        ("items", {"title": "Auftrag", "category": "Test", "assignee": "Historischer Name"}),
        ("resolutions", {"number": "A-1", "title": "Beschluss", "text": "Freigegeben"}),
        ("offers", {"subject": "Angebot", "contractor_id": contractor["id"], "amount": 12345,
                    "offer_date": "2026-10-01", "binding_until": "2026-11-01"}),
        ("inspections", {"object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2027-01-01"}),
    ):
        assert client.post(f"/api/{area}", headers=first, json={**body, "document_ids": [document["id"]]}).status_code == 201
    assert client.post("/api/projects", headers=first, json={
        "title": "Sanierung", "start_date": "2026-01-01", "end_date": "2027-01-01",
        "tasks": [{"id": "task-1", "title": "Planung", "assignee": "Historischer Name", "due_date": "2026-11-01"}],
    }).status_code == 201
    unit = client.post("/api/units", headers=first, json={
        "number": "A-01", "ownership_share": "16,3/1000", "location": "Haus A, EG links",
        "rented": True, "square_meters": 78.25, "cellar": "K-01", "notes": "Einheitenstruktur",
    })
    assert unit.status_code == 201, unit.text
    community = client.get("/api/settings", headers=first).json()["community"]
    details = {key: value for key, value in community.items() if key != "id"}
    details["buildings"] = [{"name": "Haus A", "unit_ids": [unit.json()["id"]], "special_values": [
        {"name": "Wartungsdatum", "type": "date", "value": "2027-03-01", "unit": ""},
    ]}]
    details["meter_types"].append({"name": "Photovoltaik", "units": ["kWh", "MWh"]})
    configured = client.put("/api/settings/community", headers=first, json=details)
    assert configured.status_code == 200, configured.text
    meter = client.post("/api/meters", headers=first, json={
        "name": "Allgemeinstrom", "meter_number": "ARCHIVE-001", "meter_type": "Strom",
        "building": "Haus A", "installation_location": "Heizungskeller", "unit": "kWh",
    }).json()
    reading = client.post(
        f"/api/meters/{meter['id']}/readings", headers=first,
        data={"reading_date": "2026-10-01", "value": "77.5"},
        files={"images": ("meter.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )
    assert reading.status_code == 201, reading.text
    replacement = client.post(f"/api/meters/{meter['id']}/replace", headers=first, json={
        "new_meter_number": "ARCHIVE-002", "replacement_date": "2026-10-15",
        "old_end_value": "80", "new_start_value": "4",
    })
    assert replacement.status_code == 201, replacement.text
    new_meter = replacement.json()
    assert new_meter["meter_type"] == meter["meter_type"]
    assert new_meter["meter_number"] == "ARCHIVE-002"
    assert new_meter["replaces_meter_id"] == meter["id"]
    assert client.post(
        f"/api/meters/{new_meter['id']}/readings", headers=first,
        data={"reading_date": "2026-10-20", "value": "9"},
    ).status_code == 201
    overview = client.get("/api/meters/overview", headers=first, params={
        "date_from": "2026-10-01", "date_to": "2026-10-20",
    }).json()
    assert overview["meters"][0]["difference"] == 7.5
    assert overview["meters"][0]["reading_intervals"] == 2
    for rule in ({"scope": "meter", "meter_id": new_meter["id"], "check_type": "daily", "period_days": 14,
                  "warn_threshold": 2.5, "critical_threshold": 5, "notify_email": True},
                 {"scope": "type", "meter_type": "Strom", "check_type": "overdue", "warn_threshold": 30}):
        assert client.post("/api/meter-alert-rules", headers=first, json=rule).status_code == 201
    assert client.post("/api/items", headers=second, json={"title": "Nicht exportieren", "category": "Privat"}).status_code == 201
    response = client.get("/api/settings/data-export", headers=first)
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    files = unpack(response.content)
    manifest = json.loads(files["manifest.json"])
    assert len(manifest["records"]["items"]) == 2
    assert len(manifest["records"]["meters"]) == 2
    assert len(manifest["records"]["meter_readings"]) == 4
    assert len(manifest["meter_photos"]) == 1
    assert "password" not in files["manifest.json"].decode()
    assert "community_ids" not in files["manifest.json"].decode()
    assert manifest["community"]["waste_calendar"]["occurrences"] == 4
    assert manifest["community"]["waste_calendar"]["next_year_url"] == "https://example.com/{year}.ics"
    assert manifest["community"]["waste_calendar"]["next_year_start_days"] == 123
    initial_communities = client.get("/api/communities", headers=admin).json()
    imported = import_zip(client, admin, response.content)
    assert imported.status_code == 201, imported.text
    destination = imported.json()
    assert destination["name"] == "ZZZ Importierte WEG"
    assert destination["management_name"] == "Verwaltung Beispiel"
    assert destination["waste_calendar"]["occurrences"] == 4
    assert destination["waste_calendar"]["next_year_url"] == "https://example.com/{year}.ics"
    assert destination["waste_calendar"]["next_year_start_days"] == 123
    new_scope = {**admin, "X-Community-ID": str(destination["id"])}
    restored_unit = client.get("/api/units", headers=new_scope).json()[0]
    assert float(restored_unit["ownership_share"]) == 16.3
    assert float(restored_unit["ownership_share_denominator"]) == 1000
    assert restored_unit["location"] == "Haus A, EG links"
    assert restored_unit["rented"] is True
    restored_community = client.get("/api/settings", headers=new_scope).json()["community"]
    assert restored_community["buildings"] == [{
        "name": "Haus A", "unit_ids": [restored_unit["id"]], "special_values": [
            {"name": "Wartungsdatum", "type": "date", "value": "2027-03-01", "unit": ""},
        ],
    }]
    assert {"name": "Photovoltaik", "units": ["kWh", "MWh"]} in restored_community["meter_types"]
    assert "Heizungskeller" in restored_community["installation_locations"]
    restored_meters = client.get("/api/meters", headers=new_scope).json()
    restored_meter = next(row for row in restored_meters if row["meter_number"] == "ARCHIVE-001")
    assert restored_meter["meter_number"] == "ARCHIVE-001"
    assert restored_meter["building"] == "Haus A"
    assert restored_meter["installation_location"] == "Heizungskeller"
    restored_new_meter = next(row for row in restored_meters if row["meter_number"] == "ARCHIVE-002")
    assert restored_new_meter["replaces_meter_id"] == restored_meter["id"]
    restored_reading = next(
        row for row in client.get(f"/api/meters/{restored_meter['id']}/readings", headers=new_scope).json()
        if row["reading_date"] == "2026-10-01"
    )
    assert restored_reading["value"] == 77.5
    restored_photo = client.get(
        f"/api/meters/readings/photos/{restored_reading['photos'][0]['id']}", headers=new_scope,
    )
    assert restored_photo.status_code == 200
    assert restored_photo.content == b"\x89PNG\r\n\x1a\n"
    restored_overview = client.get("/api/meters/overview", headers=new_scope, params={
        "date_from": "2026-10-01", "date_to": "2026-10-20",
    }).json()
    assert restored_overview["meters"][0]["difference"] == 7.5
    restored_rules = client.get("/api/meter-alert-rules", headers=new_scope).json()
    assert len(restored_rules) == 2
    meter_rule = next(rule for rule in restored_rules if rule["scope"] == "meter")
    assert meter_rule["meter_id"] == restored_new_meter["id"] and meter_rule["notify_email"] is True
    assert meter_rule["warn_threshold"] == 2.5 and meter_rule["period_days"] == 14
    assert next(rule for rule in restored_rules if rule["scope"] == "type")["meter_type"] == "Strom"
    assert len(client.get("/api/meter-alert-rules", headers=first).json()) == 2
    new_document = client.get("/api/documents", headers=new_scope).json()[0]
    assert new_document["id"] != document["id"]
    assert new_document["original_filename"] == "Original.pdf"
    assert new_document["document_date"] == "2026-10-01"
    assert client.get(f"/api/documents/{new_document['id']}/download", headers=new_scope).content == b"%PDF-exchange"
    imported_items = client.get("/api/items", headers=new_scope).json()
    assert next(item for item in imported_items if item["title"] == "Auftrag")["document_ids"] == [new_document["id"]]
    assert any(item["title"] == "Angebot prüfen: Angebot" for item in imported_items)
    for area in ("resolutions", "offers", "inspections"):
        assert client.get(f"/api/{area}", headers=new_scope).json()[0]["document_ids"] == [new_document["id"]]
    new_contractor = client.get("/api/contractors", headers=new_scope).json()[0]
    assert new_contractor["id"] != contractor["id"]
    assert new_contractor["community_ids"] == [destination["id"]]
    assert new_contractor["trades"] == ["Heizung", "Wasser"]
    assert client.get("/api/offers", headers=new_scope).json()[0]["contractor_id"] == new_contractor["id"]
    assert client.get("/api/offers", headers=new_scope).json()[0]["offer_date"] == "2026-10-01"
    assert client.get("/api/offers", headers=new_scope).json()[0]["binding_until"] == "2026-11-01"
    assert client.get("/api/projects", headers=new_scope).json()[0]["tasks"][0]["due_date"] == "2026-11-01"
    assert client.get("/api/settings", headers=new_scope).json()["categories"] == source["categories"]
    assert len(client.get("/api/items", headers=first).json()) == 2
    assert len(client.get("/api/items", headers=second).json()) == 1
    assert destination["id"] not in [row["id"] for row in client.get("/api/communities", headers=board).json()]
    assert len(client.get("/api/communities", headers=admin).json()) == len(initial_communities) + 1
    assert client.get("/api/audit", headers=new_scope).json()[0]["action"] == "import"
    assert any(row["action"] == "export" for row in client.get("/api/audit", headers=first).json())
    assert import_zip(client, admin, response.content).status_code == 201


@pytest.mark.parametrize("change", ["version", "missing-file", "hash", "traversal", "foreign-link", "unknown-field", "duplicate-id", "invalid-content-type"])
def test_invalid_archives_leave_no_records_or_files(multiweg, change):
    from app import main

    client, admin, scopes, _, _, _ = multiweg
    first = scopes[0]
    doc = client.post("/api/documents", headers=first, params={"name": "Test.pdf"},
                      files={"file": ("Test.pdf", b"%PDF-test", "application/pdf")}).json()
    assert client.post("/api/items", headers=first, json={
        "title": "Test", "category": "Test", "document_ids": [doc["id"]],
    }).status_code == 201
    files = unpack(client.get("/api/settings/data-export", headers=first).content)
    data = json.loads(files["manifest.json"])
    if change == "version":
        data["version"] = 999
    elif change == "missing-file":
        files.pop(next(name for name in files if name != "manifest.json"))
    elif change == "hash":
        data["files"][0]["sha256"] = "0" * 64
    elif change == "traversal":
        files["../outside.pdf"] = b"unsafe"
    elif change == "foreign-link":
        data["records"]["items"][0]["data"]["document_ids"] = [999999]
    elif change == "unknown-field":
        data["records"]["items"][0]["data"]["community_id"] = 1
    elif change == "duplicate-id":
        data["records"]["documents"].append(data["records"]["documents"][0])
    elif change == "invalid-content-type":
        data["files"][0]["content_type"] = "application/pdf\r\nX-Injected: invalid"
    files["manifest.json"] = json.dumps(data).encode()
    before = client.get("/api/communities", headers=admin).json()
    paths = set(main.UPLOAD_DIR.iterdir())
    result = import_zip(client, admin, pack(files))
    assert result.status_code == 400, result.text
    assert client.get("/api/communities", headers=admin).json() == before
    assert set(main.UPLOAD_DIR.iterdir()) == paths


def test_transfer_is_admin_only_and_handles_empty_archives_and_size(multiweg, monkeypatch):
    from app import data_transfer

    client, admin, scopes, _, board, _ = multiweg
    first = scopes[0]
    assert client.get("/api/settings/data-export", headers=board).status_code == 403
    assert import_zip(client, board, b"not a zip").status_code == 403
    assert client.get("/api/settings/data-export").status_code == 401
    assert import_zip(client, admin, b"not a zip").status_code == 400
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200
    assert import_zip(client, admin, archive.content, " ").status_code == 400
    assert import_zip(client, admin, archive.content, "ZZZ Leere WEG").status_code == 201
    monkeypatch.setattr(data_transfer, "MAX_ARCHIVE_BYTES", 10)
    assert import_zip(client, admin, archive.content).status_code == 413


def test_failed_commit_rolls_back_import_and_removes_new_files(multiweg, monkeypatch):
    from app import main

    client, admin, scopes, _, _, _ = multiweg
    first = scopes[0]
    assert client.post("/api/documents", headers=first, params={"name": "Test.pdf"},
                       files={"file": ("Test.pdf", b"%PDF-test", "application/pdf")}).status_code == 201
    archive = client.get("/api/settings/data-export", headers=first).content
    before = client.get("/api/communities", headers=admin).json()
    files = set(main.UPLOAD_DIR.iterdir())

    def failed_commit(*_):
        raise SQLAlchemyError("test commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(main.Session, "commit", failed_commit)
        assert import_zip(client, admin, archive).status_code == 500
    assert client.get("/api/communities", headers=admin).json() == before
    assert set(main.UPLOAD_DIR.iterdir()) == files


def test_export_explicitly_rejects_missing_document_file(multiweg):
    from app import main

    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    uploaded = client.post("/api/documents", headers=first, params={"name": "Fehlend.pdf"},
                           files={"file": ("Fehlend.pdf", b"%PDF-test", "application/pdf")}).json()
    with main.SessionLocal() as db:
        path = main.UPLOAD_DIR / db.get(main.Document, uploaded["id"]).filename
    path.unlink()
    result = client.get("/api/settings/data-export", headers=first)
    assert result.status_code == 409
    assert "Fehlend.pdf" in result.json()["detail"]


def test_archive_roundtrip_retains_old_and_deleted_document_versions(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    first = scopes[0]
    document = client.post("/api/documents", headers=first, params={"name": "Versionen.pdf"},
                          files={"file": ("Original.pdf", b"%PDF-original", "application/pdf")}).json()
    assert client.post(f"/api/documents/{document['id']}/versions", headers=first, params={"version": "2"},
                       files={"file": ("Neu.pdf", b"%PDF-updated", "application/pdf")}).status_code == 201
    deleted = client.post("/api/documents", headers=first, params={"name": "Geloescht.pdf"},
                          files={"file": ("Geloescht.pdf", b"%PDF-deleted", "application/pdf")}).json()
    assert client.delete(f"/api/documents/{deleted['id']}", headers=first).status_code == 204
    exported = client.get("/api/settings/data-export", headers=first)
    files = unpack(exported.content)
    manifest = json.loads(files["manifest.json"])
    assert manifest["version"] == 3
    assert len(manifest["history"]["versions"]) >= 3
    imported = import_zip(client, admin, exported.content, "ZZZ Historienimport")
    assert imported.status_code == 201, imported.text
    scope = {**admin, "X-Community-ID": str(imported.json()["id"])}
    entries = client.get("/api/history/documents", headers=scope).json()["revisions"]
    archived = next(row for row in entries if row["id"] < 0 and row["state"]["name"] == "Geloescht.pdf")
    assert archived["source_provenance"]["verified_original_signature"] is False
    assert client.get(f"/api/documents/{archived['record_id']}/versions/{archived['id']}/download",
                      headers=scope).content == b"%PDF-deleted"
    latest = client.get(f"/api/history/documents/{archived['record_id']}", headers=scope).json()["revisions"][0]["id"]
    restored = client.post(f"/api/history/documents/{archived['record_id']}/{archived['id']}/restore",
                           headers=scope, json={"expected_revision_id": latest})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/documents/{restored.json()['id']}/download", headers=scope).content == b"%PDF-deleted"
    assert client.get("/api/history/verify", headers=scope).json()["chain_valid"]

    damaged = next(name for name in files if name.startswith("history/"))
    files[damaged] = b"changed"
    assert import_zip(client, admin, pack(files), "Darf nicht entstehen").status_code == 400


def test_legacy_version_one_archive_without_history_is_accepted(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    files = unpack(client.get("/api/settings/data-export", headers=scopes[0]).content)
    manifest = json.loads(files["manifest.json"])
    manifest["version"] = 1
    manifest.pop("meter_timezone", None)
    manifest.pop("history")
    manifest["records"].pop("meter_alert_rules", None)
    files = {name: value for name, value in files.items() if not name.startswith("history/")}
    files["manifest.json"] = json.dumps(manifest).encode()
    assert import_zip(client, admin, pack(files), "ZZZ Altformat").status_code == 201
