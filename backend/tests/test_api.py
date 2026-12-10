import json
import os
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import main
from app.main import app


def login(client: TestClient, email: str, password: str) -> str:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def test_admin_can_create_work_item_and_audit_change():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        response = client.post(
            "/api/items",
            headers=headers,
            json={"title": "Fenster prüfen", "category": "Instandhaltung"},
        )

        assert response.status_code == 201
        assert response.json()["title"] == "Fenster prüfen"
        assert response.json()["updated_at"]
        with main.SessionLocal() as db:
            record = db.get(main.WorkItem, response.json()["id"])
            record.updated_at = datetime(2000, 1, 1)
            db.commit()
        updated = client.patch(
            f"/api/items/{response.json()['id']}",
            headers=headers,
            json={"title": "Fenster beauftragen", "category": "Instandhaltung", "status": "In Bearbeitung"},
        )
        assert updated.status_code == 200
        assert datetime.fromisoformat(updated.json()["updated_at"]).year > 2000
        dashboard_item = next(item for item in client.get("/api/dashboard", headers=headers).json()["recent_items"]
                              if item["id"] == response.json()["id"])
        assert dashboard_item["updated_at"] == updated.json()["updated_at"]
        audit = client.get("/api/audit", headers=headers)
        assert audit.status_code == 200
        update_entry = next(entry for entry in audit.json() if entry["action"] == "update" and entry["entity"] == "work_item")
        assert json.loads(update_entry["details"])["before"]["title"] == "Fenster prüfen"


def test_viewer_can_read_but_cannot_create_items():
    with TestClient(app) as client:
        admin_token = login(client, "admin@example.com", "Admin-Test-Password-1")
        weak_password = client.post(
            "/api/users",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"name": "Schwach", "email": "weak@example.com", "role": "viewer", "password": "short"},
        )
        assert weak_password.status_code == 422
        created = client.post(
            "/api/users",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"name": "Leser", "email": "viewer@example.com", "role": "viewer", "password": "Viewer-Test-Password-1"},
        )
        assert created.status_code == 201

        viewer_token = login(client, "viewer@example.com", "Viewer-Test-Password-1")
        headers = {"Authorization": f"Bearer {viewer_token}"}
        assert client.get("/api/items", headers=headers).status_code == 200
        assert client.get("/api/meters", headers=headers).status_code == 200
        denied = client.post(
            "/api/items",
            headers=headers,
            json={"title": "Nicht erlaubt", "category": "Test"},
        )
        assert denied.status_code == 403
        assert client.post("/api/meters", headers=headers, json={
            "name": "Nicht erlaubt", "meter_number": "DENIED", "meter_type": "Strom",
        }).status_code == 403


def test_admin_can_upload_and_download_supported_document():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        uploaded = client.post(
            "/api/documents?name=Regelwerk&category=Allgemein&version=1.0&notes=Bitte%20im%20Original%20pr%C3%BCfen.",
            headers=headers,
            files={"file": ("regelwerk.pdf", b"%PDF-test-content", "application/pdf")},
        )

        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["document_date"] is None
        assert uploaded.json()["notes"] == "Bitte im Original prüfen."
        assert uploaded.json()["size_bytes"] == len(b"%PDF-test-content")
        document_id = uploaded.json()["id"]
        listed = client.get("/api/documents", headers=headers)
        assert listed.status_code == 200
        assert next(row for row in listed.json() if row["id"] == document_id)["size_bytes"] == len(b"%PDF-test-content")
        updated = client.patch(
            f"/api/documents/{document_id}",
            headers=headers,
            json={"name": "Regelwerk", "category": "Allgemein", "version": "1.0",
                  "document_date": None, "notes": "Freigegeben."},
        )
        assert updated.status_code == 200
        assert updated.json()["notes"] == "Freigegeben."
        downloaded = client.get(f"/api/documents/{document_id}/download", headers=headers)
        assert downloaded.status_code == 200
        assert downloaded.content == b"%PDF-test-content"

        rejected = client.post(
            "/api/documents?name=Programm&category=Allgemein&version=1.0",
            headers=headers,
            files={"file": ("programm.exe", b"not allowed", "application/octet-stream")},
        )
        assert rejected.status_code == 400


def test_meter_readings_keep_history_difference_and_photos():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        community_id = client.get("/api/communities", headers=headers).json()[0]["id"]
        headers["X-Community-ID"] = str(community_id)
        created = client.post("/api/meters", headers=headers, json={
            "name": "Allgemeinstrom", "meter_number": "S-2026-01",
            "meter_type": "Strom", "location": "Heizungskeller", "unit": "kWh",
        })
        assert created.status_code == 201, created.text
        assert created.json()["installation_location"] == "Heizungskeller"
        assert created.json()["building"] == ""
        meter_id = created.json()["id"]

        first = client.post(
            f"/api/meters/{meter_id}/readings",
            headers=headers,
            data={"reading_date": "2026-02-01", "value": "125.25"},
            files={"images": ("zaehler.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )
        assert first.status_code == 201, first.text
        photo_id = first.json()["photos"][0]["id"]
        photo = client.get(f"/api/meters/readings/photos/{photo_id}", headers=headers)
        assert photo.status_code == 200
        assert photo.content == b"\x89PNG\r\n\x1a\n"
        other_community = client.post("/api/communities", headers=headers, json={"name": f"Meter Scope {uuid4().hex}"})
        assert other_community.status_code == 201
        other_headers = {**headers, "X-Community-ID": str(other_community.json()["id"])}
        assert client.get("/api/meters", headers=other_headers).json() == []
        assert client.get(f"/api/meters/readings/photos/{photo_id}", headers=other_headers).status_code == 404
        second = client.post(
            f"/api/meters/{meter_id}/readings",
            headers=headers,
            data={"reading_date": "2026-03-01", "value": "130"},
        )
        assert second.status_code == 201, second.text
        assert second.json()["previous_value"] == 125.25
        assert second.json()["difference"] == 4.75
        corrected_number = client.patch(f"/api/meters/{meter_id}", headers=headers, json={
            "name": "Allgemeinstrom", "meter_number": "S-2026-01-korrigiert",
            "meter_type": "Strom", "building": "", "installation_location": "Heizungskeller", "unit": "kWh",
        })
        assert corrected_number.status_code == 200, corrected_number.text
        assert corrected_number.json()["meter_number"] == "S-2026-01-korrigiert"
        listed_meter = next(row for row in client.get("/api/meters", headers=headers).json() if row["id"] == meter_id)
        assert listed_meter["latest_reading"] == 130
        assert listed_meter["latest_reading_date"] == "2026-03-01"
        duplicate = client.post(
            f"/api/meters/{meter_id}/readings",
            headers=headers,
            data={"reading_date": "2026-03-01", "value": "131"},
        )
        assert duplicate.status_code == 409
        assert "zu diesem Zeitpunkt bereits ein Messwert" in duplicate.json()["detail"]
        assert client.delete(f"/api/meters/{meter_id}", headers=headers).status_code == 409

        history = client.get(f"/api/meters/{meter_id}/readings", headers=headers)
        assert history.status_code == 200
        assert [row["reading_date"] for row in history.json()] == ["2026-03-01", "2026-02-01"]
        assert client.delete(f"/api/meters/readings/{first.json()['id']}", headers=headers).status_code == 204
        assert client.get(f"/api/meters/readings/photos/{photo_id}", headers=headers).status_code == 404


def test_temperature_sensor_allows_empty_number_and_multiple_readings_per_day():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        community_id = client.get("/api/communities", headers=headers).json()[0]["id"]
        headers["X-Community-ID"] = str(community_id)
        created = client.post("/api/meters", headers=headers, json={
            "name": "Vorlauffühler", "meter_number": "", "meter_type": "Temperatur",
            "installation_location": "Heizungskeller", "unit": "°C",
        })
        assert created.status_code == 201, created.text
        assert created.json()["meter_number"] is None
        meter_id = created.json()["id"]
        first = client.post(f"/api/meters/{meter_id}/readings", headers=headers, data={
            "reading_date": "2026-03-01", "reading_time": "08:15", "value": "-2.5",
        })
        assert first.status_code == 201, first.text
        assert first.json()["reading_time"] == "08:15:00"
        assert first.json()["value"] == -2.5
        duplicate = client.post(f"/api/meters/{meter_id}/readings", headers=headers, data={
            "reading_date": "2026-03-01", "reading_time": "08:15", "value": "49",
        })
        assert duplicate.status_code == 409
        second = client.post(f"/api/meters/{meter_id}/readings", headers=headers, data={
            "reading_date": "2026-03-01", "reading_time": "09:00", "value": "49",
        })
        assert second.status_code == 201, second.text
        rows = client.get(f"/api/meters/{meter_id}/readings", headers=headers).json()
        assert [row["reading_time"] for row in rows] == ["09:00:00", "08:15:00"]

def test_meter_replacement_and_period_overview_add_both_meter_differences():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        community_id = client.get("/api/communities", headers=headers).json()[0]["id"]
        headers["X-Community-ID"] = str(community_id)
        old_number = f"W-ALT-{uuid4().hex[:8]}"
        new_number = f"W-NEU-{uuid4().hex[:8]}"
        old_meter = client.post("/api/meters", headers=headers, json={
            "name": "Wasserzähler", "meter_number": old_number, "meter_type": "Wasser",
            "installation_location": "Heizungskeller", "unit": "m³",
        })
        assert old_meter.status_code == 201, old_meter.text
        old_id = old_meter.json()["id"]
        first = client.post(f"/api/meters/{old_id}/readings", headers=headers, data={
            "reading_date": "2026-03-30", "value": "120",
        })
        assert first.status_code == 201
        last_before_replacement = client.post(f"/api/meters/{old_id}/readings", headers=headers, data={
            "reading_date": "2026-04-01", "value": "125",
        })
        assert last_before_replacement.status_code == 201

        assert client.post(f"/api/meters/{old_id}/replace", headers=headers, json={
            "new_meter_number": new_number, "replacement_date": "2026-04-01",
            "old_end_value": "119", "new_start_value": "5",
        }).status_code == 409
        assert client.post(f"/api/meters/{old_id}/replace", headers=headers, json={
            "new_meter_number": new_number, "replacement_date": "2026-03-29",
            "old_end_value": "130", "new_start_value": "5",
        }).status_code == 422

        replacement = client.post(f"/api/meters/{old_id}/replace", headers=headers, json={
            "new_meter_number": new_number, "replacement_date": "2026-04-01",
            "old_end_value": "132", "new_start_value": "5",
        })
        assert replacement.status_code == 409
        assert client.get(f"/api/meters/{old_id}/readings", headers=headers).json()[0]["value"] == 125
        stale = client.post(f"/api/meters/{old_id}/replace", headers=headers, json={
            "new_meter_number": new_number, "replacement_date": "2026-04-01",
            "old_end_value": "132", "new_start_value": "5", "confirm_existing_reading": True,
            "expected_reading_id": last_before_replacement.json()["id"], "expected_reading_value": "124",
        })
        assert stale.status_code == 409
        replacement = client.post(f"/api/meters/{old_id}/replace", headers=headers, json={
            "new_meter_number": new_number, "replacement_date": "2026-04-01",
            "old_end_value": "132", "new_start_value": "5", "confirm_existing_reading": True,
            "expected_reading_id": last_before_replacement.json()["id"], "expected_reading_value": "125",
        })
        assert replacement.status_code == 201, replacement.text
        new_meter = replacement.json()
        assert new_meter["meter_type"] == old_meter.json()["meter_type"]
        assert new_meter["unit"] == old_meter.json()["unit"]
        assert new_meter["is_active"] is True
        assert new_meter["replaces_meter_id"] == old_id
        replaced_old = next(row for row in client.get("/api/meters", headers=headers).json() if row["id"] == old_id)
        assert replaced_old["is_active"] is False
        assert replaced_old["replaced_at"] == "2026-04-01"
        old_readings_response = client.get(f"/api/meters/{old_id}/readings", headers=headers)
        assert old_readings_response.status_code == 200, old_readings_response.text
        old_readings = old_readings_response.json()
        end_reading = next(row for row in old_readings if row["is_replacement_reading"])
        assert end_reading["value"] == 132
        assert end_reading["difference"] == 12
        new_reading = client.post(f"/api/meters/{new_meter['id']}/readings", headers=headers, data={
            "reading_date": "2026-04-10", "value": "9",
        })
        assert new_reading.status_code == 201
        assert new_reading.json()["difference"] == 4
        assert client.post(f"/api/meters/{old_id}/readings", headers=headers, data={
            "reading_date": "2026-04-11", "value": "140",
        }).status_code == 409
        assert client.delete(f"/api/meters/readings/{end_reading['id']}", headers=headers).status_code == 409
        assert client.patch(f"/api/meters/readings/{end_reading['id']}", headers=headers, json={
            "reading_date": "2026-04-01", "reading_time": "00:00", "value": "133",
            "expected_date": "2026-04-01", "expected_time": "00:00", "expected_value": "132",
        }).status_code == 409

        overview = client.get("/api/meters/overview", headers=headers, params={
            "date_from": "2026-03-30", "date_to": "2026-04-10",
        })
        assert overview.status_code == 200
        summary = next(row for row in overview.json()["meters"] if row["meter_number"] == new_number)
        assert summary["difference"] == 16
        assert summary["reading_intervals"] == 2


def test_meter_replacement_time_and_edit_preserve_other_readings_and_photos():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        meter = client.post("/api/meters", headers=headers, json={
            "name": "Wasser", "meter_number": f"UHR-{uuid4().hex[:8]}", "meter_type": "Wasser",
            "installation_location": "Heizungskeller", "unit": "m³",
        }).json()
        meter_id = meter["id"]
        first = client.post(f"/api/meters/{meter_id}/readings", headers=headers,
            data={"reading_date": "2026-05-01", "reading_time": "08:00", "value": "100"},
            files={"images": ("meter.png", b"\x89PNG\r\n\x1a\n", "image/png")}).json()
        second = client.post(f"/api/meters/{meter_id}/readings", headers=headers,
            data={"reading_date": "2026-05-01", "reading_time": "10:00", "value": "110"}).json()
        replacement_body = {"new_meter_number": f"NEU-{uuid4().hex[:8]}", "replacement_date": "2026-05-01",
                            "replacement_time": "09:00", "old_end_value": "112", "new_start_value": "0"}
        assert client.post(f"/api/meters/{meter_id}/replace", headers=headers, json=replacement_body).status_code == 422
        replacement_body["replacement_time"] = "11:00"
        replacement = client.post(f"/api/meters/{meter_id}/replace", headers=headers, json=replacement_body)
        assert replacement.status_code == 201, replacement.text
        old_history = client.get(f"/api/meters/{meter_id}/readings", headers=headers).json()
        new_history = client.get(f"/api/meters/{replacement.json()['id']}/readings", headers=headers).json()
        assert [row["reading_time"] for row in old_history] == ["11:00:00", "10:00:00", "08:00:00"]
        assert new_history[0]["reading_time"] == "11:00:00"
        assert client.post(f"/api/meters/{replacement.json()['id']}/readings", headers=headers, data={
            "reading_date": "2026-05-01", "reading_time": "10:59", "value": "1",
        }).status_code == 422
        update = {"reading_date": "2026-05-01", "reading_time": "09:00", "value": "105",
                  "expected_date": "2026-05-01", "expected_time": "08:00", "expected_value": "100"}
        saved = client.patch(f"/api/meters/readings/{first['id']}", headers=headers, json=update)
        assert saved.status_code == 200, saved.text
        assert saved.json()["photos"][0]["id"] == first["photos"][0]["id"]
        assert client.get(f"/api/meters/readings/photos/{first['photos'][0]['id']}", headers=headers).status_code == 200
        assert client.patch(f"/api/meters/readings/{first['id']}", headers=headers, json=update).status_code == 409
        updated_expected = {**update, "expected_time": "09:00", "expected_value": "105"}
        assert client.patch(f"/api/meters/readings/{first['id']}", headers=headers,
                            json={**updated_expected, "reading_time": "10:00"}).status_code == 409
        assert client.patch(f"/api/meters/readings/{first['id']}", headers=headers,
                            json={**updated_expected, "reading_time": "12:00"}).status_code == 422
        assert client.get(f"/api/meters/{meter_id}/readings", headers=headers).json()[1]["id"] == second["id"]
        details = client.get(f"/api/meters/{meter_id}/replacement", headers=headers)
        assert details.status_code == 200
        boundary = details.json()
        correction = {"replacement_date": "2026-05-01", "replacement_time": "11:30",
                      "old_end_value": "115", "new_start_value": "1",
                      "expected_end": boundary["end"], "expected_start": boundary["start"]}
        invalid = client.patch(f"/api/meters/{meter_id}/replacement", headers=headers,
                               json={**correction, "replacement_time": "09:30"})
        assert invalid.status_code == 422
        corrected = client.patch(f"/api/meters/{meter_id}/replacement", headers=headers, json=correction)
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["end"]["reading_time"] == corrected.json()["start"]["reading_time"] == "11:30:00"
        assert corrected.json()["end"]["value"] == 115
        assert corrected.json()["start"]["value"] == 1
        assert client.patch(f"/api/meters/{meter_id}/replacement", headers=headers, json=correction).status_code == 409
        assert client.get(f"/api/meters/readings/photos/{first['photos'][0]['id']}", headers=headers).status_code == 200


def test_falling_meter_readings_need_confirmation_but_temperatures_do_not():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        meter = client.post("/api/meters", headers=headers, json={
            "name": "Strom", "meter_number": f"PLAUSI-{uuid4().hex[:8]}", "meter_type": "Strom",
            "installation_location": "Heizungskeller", "unit": "kWh",
        }).json()
        url = f"/api/meters/{meter['id']}/readings"
        assert client.post(url, headers=headers, data={"reading_date": "2026-01-01", "value": "100"}).status_code == 201
        assert client.post(url, headers=headers, data={"reading_date": "2026-01-03", "value": "120"}).status_code == 201
        falling = {"reading_date": "2026-01-02", "value": "130"}
        assert client.post(url, headers=headers, data=falling).status_code == 409
        saved = client.post(url, headers=headers, data={**falling, "confirm_decrease": "true"})
        assert saved.status_code == 201, saved.text
        change = {"reading_date": "2026-01-02", "reading_time": "00:00", "value": "90",
                  "expected_date": "2026-01-02", "expected_time": "00:00", "expected_value": "130"}
        assert client.patch(f"/api/meters/readings/{saved.json()['id']}", headers=headers, json=change).status_code == 409
        assert client.patch(f"/api/meters/readings/{saved.json()['id']}", headers=headers,
                            json={**change, "confirm_decrease": True}).status_code == 200
        sensor = client.post("/api/meters", headers=headers, json={
            "name": "Temperatur", "meter_number": "", "meter_type": "Temperatur",
            "installation_location": "Heizungskeller", "unit": "°C",
        }).json()
        sensor_url = f"/api/meters/{sensor['id']}/readings"
        assert client.post(sensor_url, headers=headers, data={"reading_date": "2026-01-01", "value": "10"}).status_code == 201
        assert client.post(sensor_url, headers=headers, data={"reading_date": "2026-01-02", "value": "-5"}).status_code == 201


def test_dst_readings_require_explicit_occurrence_and_reject_nonexistent_times():
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        sensor = client.post("/api/meters", headers=headers, json={
            "name": "Zeitfühler", "meter_number": "", "meter_type": "Temperatur",
            "installation_location": "Heizungskeller", "unit": "°C",
        }).json()
        url = f"/api/meters/{sensor['id']}/readings"
        reading = {"reading_date": "2026-10-25", "reading_time": "02:30", "value": "10"}
        assert client.post(url, headers=headers, data=reading).status_code == 422
        first = client.post(url, headers=headers, data={**reading, "reading_fold": "0"})
        second = client.post(url, headers=headers, data={**reading, "reading_fold": "1", "value": "9"})
        assert first.status_code == second.status_code == 201
        rows = client.get(url, headers=headers).json()
        assert [row["reading_fold"] for row in rows] == [1, 0]
        assert [row["reading_offset"] for row in rows] == ["+0100", "+0200"]
        assert client.post(url, headers=headers, data={**reading, "reading_fold": "1"}).status_code == 409
        assert client.post(url, headers=headers, data={
            "reading_date": "2026-03-29", "reading_time": "02:30", "value": "10",
        }).status_code == 422
        meter = client.post("/api/meters", headers=headers, json={
            "name": "Zeitstrom", "meter_number": f"ZEIT-{uuid4().hex[:8]}", "meter_type": "Strom",
            "installation_location": "Heizungskeller", "unit": "kWh",
        }).json()
        meter_url = f"/api/meters/{meter['id']}/readings"
        assert client.post(meter_url, headers=headers, data={
            "reading_date": "2026-10-25", "reading_time": "02:50", "reading_fold": "0", "value": "100",
        }).status_code == 201
        assert client.post(meter_url, headers=headers, data={
            "reading_date": "2026-10-25", "reading_time": "02:10", "reading_fold": "1", "value": "120",
        }).status_code == 201
        chronology = client.get(meter_url, headers=headers).json()
        assert [row["reading_time"] for row in chronology] == ["02:10:00", "02:50:00"]
        assert chronology[0]["difference"] == 20
        replaced = client.post(f"/api/meters/{meter['id']}/replace", headers=headers, json={
            "new_meter_number": f"ZEIT-NEU-{uuid4().hex[:8]}", "replacement_date": "2026-10-25",
            "replacement_time": "02:20", "replacement_fold": 1, "old_end_value": "130", "new_start_value": "0",
        })
        assert replaced.status_code == 201, replaced.text
        boundary = client.get(f"/api/meters/{meter['id']}/replacement", headers=headers).json()
        assert boundary["end"]["reading_fold"] == boundary["start"]["reading_fold"] == 1
        corrected = client.patch(f"/api/meters/{meter['id']}/replacement", headers=headers, json={
            "replacement_date": "2026-10-25", "replacement_time": "02:30", "replacement_fold": 1,
            "old_end_value": "135", "new_start_value": "0", "expected_end": boundary["end"], "expected_start": boundary["start"],
        })
        assert corrected.status_code == 200, corrected.text


def test_meter_rollover_is_preserved_and_calculated_consistently():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {login(client, 'admin@example.com', 'Admin-Test-Password-1')}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        meter = client.post("/api/meters", headers=headers, json={
            "name": "Überlauf", "meter_number": f"ROL-{uuid4().hex[:8]}", "meter_type": "Strom",
            "installation_location": "Heizungskeller", "unit": "kWh",
        }).json()
        url = f"/api/meters/{meter['id']}/readings"
        previous = client.post(url, headers=headers, data={"reading_date": "2026-01-01", "value": "99990"})
        assert previous.status_code == 201
        bad = client.post(url, headers=headers, data={"reading_date": "2026-01-02", "value": "5", "rollover_modulus": "99900"})
        assert bad.status_code == 422
        rollover = client.post(url, headers=headers, data={"reading_date": "2026-01-02", "value": "5", "rollover_modulus": "100000"})
        assert rollover.status_code == 201, rollover.text
        assert rollover.json()["difference"] == 15
        assert rollover.json()["rollover_modulus"] == 100000
        overview = client.get("/api/meters/overview", headers=headers, params={
            "date_from": "2026-01-01", "date_to": "2026-01-02",
        }).json()
        assert next(row for row in overview["meters"] if row["meter_id"] == meter["id"])["difference"] == 15
        update = {"reading_date": "2026-01-01", "reading_time": "00:00", "value": "100001",
                  "expected_date": "2026-01-01", "expected_time": "00:00", "expected_fold": 0, "expected_value": "99990",
                  "confirm_decrease": True}
        assert client.patch(f"/api/meters/readings/{previous.json()['id']}", headers=headers, json=update).status_code == 422
        assert client.delete(f"/api/meters/readings/{previous.json()['id']}", headers=headers).status_code == 422
        replaced = client.post(f"/api/meters/{meter['id']}/replace", headers=headers, json={
            "new_meter_number": f"ROL-NEU-{uuid4().hex[:8]}", "replacement_date": "2026-01-03",
            "old_end_value": "3", "new_start_value": "0", "old_rollover_modulus": "100000",
        })
        assert replaced.status_code == 201, replaced.text
        boundaries = client.get(f"/api/meters/{meter['id']}/replacement", headers=headers).json()
        assert boundaries["end"]["rollover_modulus"] == 100000
        corrected = client.patch(f"/api/meters/{meter['id']}/replacement", headers=headers, json={
            "replacement_date": "2026-01-03", "replacement_time": "00:00",
            "old_end_value": "4", "new_start_value": "0", "old_rollover_modulus": "100000",
            "expected_end": boundaries["end"], "expected_start": boundaries["start"],
        })
        assert corrected.status_code == 200, corrected.text
        final_readings = client.get(url, headers=headers).json()
        assert final_readings[0]["difference"] == 99999


def test_temperature_staleness_uses_per_sensor_threshold():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {login(client, 'admin@example.com', 'Admin-Test-Password-1')}"}
        headers["X-Community-ID"] = str(client.get("/api/communities", headers=headers).json()[0]["id"])
        values = {"name": "Frischefühler", "meter_number": "", "meter_type": "Temperatur",
                  "installation_location": "Heizungskeller", "unit": "°C", "temperature_stale_hours": 12}
        sensor = client.post("/api/meters", headers=headers, json=values).json()
        measurement = datetime.now(ZoneInfo("Europe/Berlin")) - timedelta(hours=26)
        posted = client.post(f"/api/meters/{sensor['id']}/readings", headers=headers, data={
            "reading_date": measurement.date().isoformat(), "reading_time": measurement.time().replace(tzinfo=None).isoformat(),
            "value": "21",
        })
        assert posted.status_code == 201, posted.text
        future = measurement + timedelta(days=3)
        assert client.post(f"/api/meters/{sensor['id']}/readings", headers=headers, data={
            "reading_date": future.date().isoformat(), "reading_time": future.time().replace(tzinfo=None).isoformat(),
            "value": "30",
        }).status_code == 201
        listed = next(row for row in client.get("/api/meters", headers=headers).json() if row["id"] == sensor["id"])
        assert listed["temperature_status"] == "stale"
        assert listed["latest_reading"] == 21
        assert client.get("/api/dashboard", headers=headers).json()["meter_temperature_stale"] >= 1
        stale_count = client.get("/api/meters/temperature-status", headers=headers).json()["stale_count"]
        assert stale_count >= 1
        updated = client.patch(f"/api/meters/{sensor['id']}", headers=headers, json={**values, "temperature_stale_hours": 48})
        assert updated.status_code == 200, updated.text
        assert updated.json()["temperature_status"] == "fresh"
        assert client.get("/api/meters/temperature-status", headers=headers).json()["stale_count"] == stale_count - 1


@pytest.mark.parametrize("document_date", ["2026-10-25", "2024-02-29"])
def test_document_date_is_saved_and_listed(document_date):
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        uploaded = client.post(
            "/api/documents",
            params={"name": f"Datiertes Dokument {document_date}", "document_date": document_date},
            headers=headers,
            files={"file": ("dokument.pdf", b"%PDF-test-content", "application/pdf")},
        )
        assert uploaded.status_code == 201
        assert uploaded.json()["document_date"] == document_date
        documents = client.get("/api/documents", headers=headers).json()
        saved = next(document for document in documents if document["id"] == uploaded.json()["id"])
        assert saved["document_date"] == document_date
        assert saved["created_at"]


@pytest.mark.parametrize("document_date", ["2026-02-29", "kein-datum"])
def test_upload_rejects_invalid_document_date(document_date):
    with TestClient(app) as client:
        token = login(client, "admin@example.com", "Admin-Test-Password-1")
        headers = {"Authorization": f"Bearer {token}"}
        before = client.get("/api/documents", headers=headers).json()
        response = client.post(
            "/api/documents",
            params={"name": "Ungültiges Datum", "document_date": document_date},
            headers=headers,
            files={"file": ("dokument.pdf", b"%PDF-test-content", "application/pdf")},
        )
        assert response.status_code == 422
        assert client.get("/api/documents", headers=headers).json() == before


@pytest.mark.parametrize("database", ["sqlite", "postgresql"])
def test_document_date_is_added_to_existing_database(tmp_path, monkeypatch, database):
    from datetime import datetime, timezone

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app import main

    database_url = f"sqlite:///{tmp_path / 'legacy.db'}"
    if database == "postgresql":
        database_url = os.getenv("BEIRATIO_TEST_POSTGRES_URL")
        if not database_url:
            pytest.skip("BEIRATIO_TEST_POSTGRES_URL must point to a dedicated empty test database")
    engine = create_engine(database_url)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    try:
        with engine.begin() as connection:
            datetime_type = main.Document.__table__.c.created_at.type.compile(dialect=engine.dialect)
            connection.execute(text(
                "CREATE TABLE documents (id INTEGER PRIMARY KEY, name VARCHAR(255), "
                "category VARCHAR(100), version VARCHAR(30), filename VARCHAR(80), "
                f"content_type VARCHAR(120), uploaded_by VARCHAR(255), created_at {datetime_type})"
            ))
            connection.execute(text(
                "INSERT INTO documents VALUES (1, 'Bestand', 'Allgemein', '1.0', 'bestand.pdf', "
                "'application/pdf', 'admin@example.com', '2026-01-01 12:00:00')"
            ))
        main.seed_database()
        main.seed_database()
        with main.SessionLocal() as db:
            document = db.get(main.Document, 1)
            assert document.name == "Bestand"
            assert document.document_date is None
            assert document.notes == ""
            assert document.created_at.replace(tzinfo=None).isoformat() == "2026-01-01T12:00:00"
            assert document.storage_type == "local"
            assert document.cached_at is None
            document.cached_at = datetime(2026, 10, 29, 12, tzinfo=timezone.utc)
            db.commit()
        with main.SessionLocal() as db:
            assert db.get(main.Document, 1).cached_at.replace(tzinfo=None) == datetime(2026, 10, 29, 12)
    finally:
        engine.dispose()


def test_contractor_phone_only_and_email_only_contacts_are_migrated(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import main

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-contacts.db'}")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    try:
        main.Base.metadata.create_all(bind=engine)
        with main.SessionLocal() as db:
            phone_only = main.Contractor(name="Telefonaltbestand", trade="Heizung", mobile="+49 111")
            email_only = main.Contractor(name="Mailaltbestand", trade="Heizung", contact_email="alt@example.com")
            plural = main.Contractor(name="Mehrere Kontakte", trade="Heizung", contact_person="Veralteter Cache", mobile="+49 999",
                                    contacts=[main.ContractorContact(name="Bestehender Kontakt", phone="+49 222")])
            db.add_all([phone_only, email_only, plural])
            db.commit()
            phone_id, email_id, plural_id = phone_only.id, email_only.id, plural.id
            existing_contact_id = plural.contacts[0].id
        main.seed_database()
        main.seed_database()
        with main.SessionLocal() as db:
            contacts = db.get(main.Contractor, phone_id).contacts
            assert len(contacts) == 1
            assert contacts[0].name == "Ansprechpartner"
            assert contacts[0].phone == "+49 111"
            contacts = db.get(main.Contractor, email_id).contacts
            assert len(contacts) == 1
            assert contacts[0].email == "alt@example.com"
            contacts = db.get(main.Contractor, plural_id).contacts
            assert len(contacts) == 2
            assert contacts[0].id == existing_contact_id
            assert contacts[0].phone == "+49 222"
            assert contacts[1].name == "Veralteter Cache"
            assert contacts[1].phone == "+49 999"
    finally:
        engine.dispose()


@pytest.mark.parametrize("database", ["sqlite", "postgresql"])
def test_contractor_inactive_flag_is_added_to_existing_database(tmp_path, monkeypatch, database):
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import sessionmaker

    from app import main

    database_url = f"sqlite:///{tmp_path / 'legacy-inactive.db'}"
    if database == "postgresql":
        database_url = os.getenv("BEIRATIO_TEST_POSTGRES_URL")
        if not database_url:
            pytest.skip("BEIRATIO_TEST_POSTGRES_URL must point to a dedicated empty test database")
    engine = create_engine(database_url)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    try:
        main.Base.metadata.create_all(bind=engine)
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE contractors DROP COLUMN inactive"))
            connection.execute(text(
                "INSERT INTO contractors (id, name, trade, trades, services, contact_person, phone, mobile, "
                "website, email, contact_email, street, postal_code, city, important, notes, created_at, updated_at, work_item_ids) "
                "VALUES (1, 'Altfirma', 'Heizung', '[\"Heizung\"]', '', '', '', '', '', '', '', '', '', '', "
                "false, '', '2026-01-01 12:00:00', '2026-01-01 12:00:00', '[]')"
            ))
        assert "inactive" not in {column["name"] for column in inspect(engine).get_columns("contractors")}
        main.seed_database()
        main.seed_database()
        assert "inactive" in {column["name"] for column in inspect(engine).get_columns("contractors")}
        with main.SessionLocal() as db:
            contractor = db.get(main.Contractor, 1)
            assert contractor.inactive is False
            contractor.inactive = True
            db.commit()
        with main.SessionLocal() as db:
            assert db.get(main.Contractor, 1).inactive is True
    finally:
        engine.dispose()


@pytest.mark.parametrize("database", ["sqlite", "postgresql"])
def test_contractor_updated_at_is_added_to_existing_database(tmp_path, monkeypatch, database):
    from datetime import datetime

    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import sessionmaker

    from app import main

    database_url = f"sqlite:///{tmp_path / 'legacy-contractors.db'}"
    if database == "postgresql":
        database_url = os.getenv("BEIRATIO_TEST_POSTGRES_URL")
        if not database_url:
            pytest.skip("BEIRATIO_TEST_POSTGRES_URL must point to a dedicated empty test database")
    engine = create_engine(database_url)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine))
    try:
        main.Base.metadata.create_all(bind=engine)
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE contractors DROP COLUMN updated_at"))
            connection.execute(text(
                "INSERT INTO contractors (id, name, trade, trades, services, contact_person, phone, mobile, "
                "website, email, contact_email, street, postal_code, city, important, notes, created_at, work_item_ids) "
                "VALUES (1, 'Bestandsfirma', 'Heizung', '[\"Heizung\"]', '', '', '', '', '', '', '', '', '', '', "
                "false, '', '2026-01-01 12:00:00', '[]')"
            ))
        main.seed_database()
        main.seed_database()
        assert "updated_at" in {column["name"] for column in inspect(engine).get_columns("contractors")}
        with main.SessionLocal() as db:
            contractor = db.get(main.Contractor, 1)
            assert contractor.name == "Bestandsfirma"
            assert contractor.updated_at.replace(tzinfo=None) == datetime(2026, 1, 1, 12)
            contractor.name = "Aktualisierte Firma"
            db.commit()
        with main.SessionLocal() as db:
            assert db.get(main.Contractor, 1).updated_at.replace(tzinfo=None) > datetime(2026, 1, 1, 12)
    finally:
        engine.dispose()
