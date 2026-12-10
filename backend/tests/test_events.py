from datetime import date
from io import BytesIO
import json
import subprocess
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from fastapi import HTTPException

from app import events, main
from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights
from test_data_transfer import import_zip, pack, unpack


def create_note(client, headers, **values):
    response = client.post("/api/events", headers=headers, json={
        "event_date": "2026-10-23", "title": "Aufzug besichtigt",
        "notes": "Öl & Wärme wurden geprüft.\nDer Beirat war anwesend.", **values,
    })
    assert response.status_code == 201, response.text
    return response.json()


def pdf(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    reader = PdfReader(BytesIO(response.content))
    return reader, "\n".join(page.extract_text() for page in reader.pages)


def test_events_crud_history_restore_and_weg_isolation(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, third = scopes
    record = create_note(client, first)
    path = f"/api/events/{record['id']}"
    assert client.get("/api/events", headers=second).json() == []
    assert client.get(path, headers=second).status_code == 404
    changes = {"event_date": "2026-11-02", "title": "Ergebnis", "notes": "Reparatur beauftragt."}
    assert client.patch(path, headers=second, json=changes).status_code == 404
    assert client.delete(path, headers=second).status_code == 404
    assert client.get("/api/dashboard", headers=first).json()["counts"]["events"] == 1
    assert client.get("/api/dashboard", headers=second).json()["counts"]["events"] == 0
    assert client.get(f"/api/history/events/{record['id']}", headers=second).json()["revisions"] == []
    original = client.get(f"/api/history/events/{record['id']}", headers=first).json()["revisions"][0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    assert client.patch(path, headers=board_scope, json=changes).status_code == 200
    assert client.delete(path, headers=board_scope).status_code == 403
    assert client.delete(path, headers=first).status_code == 204
    assert client.get(path, headers=first).status_code == 404
    latest = client.get(f"/api/history/events/{record['id']}", headers=first).json()["revisions"][0]
    restored = client.post(f"/api/history/events/{record['id']}/{original['id']}/restore", headers=first,
                           json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    assert client.get(path, headers=first).json() == record
    with main.SessionLocal() as db:
        assert db.get(main.EventNote, record["id"]).event_date == date(2026, 10, 23)
    assert any(row["entity"] == "event_note" for row in client.get("/api/audit", headers=first).json())
    assert not any(row["entity"] == "event_note" for row in client.get("/api/audit", headers=second).json())
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    assert client.post("/api/events/export", headers={**board, "X-Community-ID": third["X-Community-ID"]},
                       json=period).status_code == 403
    assert client.post("/api/events/export", json=period).status_code == 401


@pytest.mark.parametrize("changes", [
    {"event_date": "2026-02-29"}, {"event_date": None}, {"title": "   "},
    {"notes": "\n  "}, {"notes": "x" * 20001},
])
def test_event_notes_reject_invalid_dates_and_empty_or_oversized_text(multiweg, changes):
    client, _, scopes, _, _, _ = multiweg
    response = client.post("/api/events", headers=scopes[0], json={
        "event_date": "2026-10-23", "title": "Besichtigung", "notes": "Notiz", **changes,
    })
    assert response.status_code == 422
    assert client.get("/api/events", headers=scopes[0]).json() == []


def test_event_pdf_matches_template_structure_dates_boundaries_and_month_order(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    create_note(client, first, event_date="2027-01-31", title="Endgrenze")
    create_note(client, first, event_date="2026-10-01", title="Anfangsgrenze", notes="<b>Unverändert & geprüft</b>")
    create_note(client, first, event_date="2026-10-23", title="Zweites Ereignis")
    create_note(client, first, event_date="2026-09-30", title="Davor")
    create_note(client, first, event_date="2027-02-01", title="Danach")
    create_note(client, second, event_date="2026-10-01", title="Fremde WEG")
    period = {"date_from": "2026-10-01", "date_to": "2027-01-31", "author": "Erika Prüfung"}
    response = client.post("/api/events/export", headers=first, json=period)
    reader, text = pdf(response)
    assert reader.pages[0].mediabox.width == pytest.approx(595.28, abs=.5)
    assert reader.pages[0].mediabox.height == pytest.approx(841.89, abs=.5)
    community = client.get("/api/settings", headers=first).json()["community"]["name"]
    compact = " ".join(text.split())
    assert "".join(community.split()) in "".join(text.split())
    assert "2026/2027" in text
    assert "JAHRESBERICHT DER VERWALTUNGSBEIRÄTE" in compact
    assert all(label in text for label in ("Datum", "Berichtszeitraum", "Ersteller", "Erika Prüfung"))
    assert "01.10.2026" in compact and "31.01.2027" in compact
    assert text.count("OKTOBER 2026") == text.count("JANUAR 2027") == 1
    assert text.index("Anfangsgrenze") < text.index("Zweites Ereignis") < text.index("Endgrenze")
    assert "<b>Unverändert & geprüft</b>" in text
    assert not any(value in text for value in ("Davor", "Danach", "Fremde WEG"))
    cover = reader.pages[0].extract_text()
    assert "Jahresbericht der Verwaltungsbeiräte" in cover
    assert "Erika Prüfung" in cover and "Anfangsgrenze" not in cover
    assert "Anfangsgrenze" in reader.pages[1].extract_text()
    assert reader.metadata.title == "Jahresbericht der Verwaltungsbeiräte - 2026/2027"
    assert response.headers["cache-control"] == "no-store"
    assert "2026-10-01-2027-01-31.pdf" in response.headers["content-disposition"]
    _, single_day = pdf(client.post("/api/events/export", headers=first,
                                   json={"date_from": "2026-10-01", "date_to": "2026-10-01"}))
    assert "Anfangsgrenze" in single_day and "Zweites Ereignis" not in single_day
    assert "WEG Administrator" in single_day
    assert client.post("/api/events/export", headers=first, json={
        "date_from": "2027-01-01", "date_to": "2026-12-31",
    }).status_code == 422
    assert client.post("/api/events/export", headers=first, json={"date_from": "2026-01-01"}).status_code == 422


def test_event_pdf_empty_period_long_text_pagination_and_limits(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    _, empty = pdf(client.post("/api/events/export", headers=first, json=period))
    assert "Keine Ereignisnotizen im gewählten Zeitraum." in empty
    note = ("Langer Text über Prüfungen und Ereignisse. " * 450) + "\nLetzter Absatz."
    create_note(client, first, notes=note)
    reader, text = pdf(client.post("/api/events/export", headers=first, json=period))
    assert len(reader.pages) > 1
    for page in reader.pages:
        images = [item.get_object() for item in page["/Resources"]["/XObject"].values()
                  if item.get_object().get("/Subtype") == "/Image"]
        assert any(image["/Width"] == 1536 and image["/Height"] == 1024 for image in images)
    assert "Letzter Absatz." in text
    assert all(f"Seite {index}" in page.extract_text() for index, page in enumerate(reader.pages, start=1))
    monkeypatch.setattr(events, "MAX_CHARACTERS", 100)
    assert client.post("/api/events/export", headers=first, json=period).status_code == 422
    monkeypatch.setattr(events, "MAX_CHARACTERS", 1_000_000)
    monkeypatch.setattr(events, "MAX_ROWS", 0)
    assert client.post("/api/events/export", headers=first, json=period).status_code == 422


def test_web_template_data_uses_live_metadata_preserves_text_and_groups_months():
    period = events.EventReportInput(date_from="2026-10-01", date_to="2027-01-31")
    data = events.event_report_data("WEG <Test>", "Erika Prüfung", period, [
        SimpleNamespace(event_date=date(2026, 10, 1), title="Prüfung", notes="Zeile 1\r\nZeile 2\n\n<b>Nur Text</b>",
                         report_detail="ausführlich"),
        SimpleNamespace(event_date=date(2026, 10, 2), title="Besprechung", notes="Kurznotiz\n\nWeitere Einzelheiten",
                         report_detail="kurz"),
        SimpleNamespace(event_date=date(2026, 10, 3), title="Interne Ergänzung", notes="Nicht im Bericht",
                         report_detail="nicht_berücksichtigen"),
        SimpleNamespace(event_date=date(2027, 1, 31), title="Abschluss", notes="Letzte Notiz",
                         report_detail="ausführlich"),
    ])
    assert data["report"]["propertyName"] == data["report"]["objectCode"] == "WEG <Test>"
    assert data["report"]["author"] == "Erika Prüfung"
    assert data["report"]["periodLabel"] == "2026/2027"
    assert data["report"]["periodStart"] == "2026-10-01"
    assert data["report"]["periodEnd"] == "2027-01-31"
    assert [section["label"] for section in data["sections"]] == ["Oktober 2026", "Januar 2027"]
    assert len(data["sections"][0]["entries"]) == 2
    entry = data["sections"][0]["entries"][0]
    assert entry["paragraphs"] == ["Zeile 1\nZeile 2", "<b>Nur Text</b>"]
    assert not entry["keepTogether"]
    assert data["sections"][0]["entries"][1]["paragraphs"] == ["Kurznotiz"]
    assert all("Interne Ergänzung" not in entry["title"] for section in data["sections"] for entry in section["entries"])


@pytest.mark.parametrize("failure", ["missing-node", "timeout", "renderer-error", "invalid-pdf"])
def test_web_template_failures_produce_actionable_errors_without_report_data(monkeypatch, failure):
    period = events.EventReportInput(date_from="2026-01-01", date_to="2026-12-31")
    if failure == "missing-node":
        monkeypatch.setattr(events.shutil, "which", lambda _: None)
    else:
        monkeypatch.setattr(events.shutil, "which", lambda _: "node")
        def run(*args, **kwargs):
            if failure == "timeout":
                raise subprocess.TimeoutExpired("node", 120)
            if failure == "renderer-error":
                raise subprocess.CalledProcessError(1, "node", stderr=b"CONFIDENTIAL")
            return SimpleNamespace(stdout=b"not a PDF")
        monkeypatch.setattr(events.subprocess, "run", run)
    with pytest.raises(HTTPException) as result:
        events.event_report_pdf("CONFIDENTIAL", "CONFIDENTIAL", period, [])
    assert result.value.status_code == 503
    assert "CONFIDENTIAL" not in result.value.detail


def test_events_permissions_cover_notes_pdf_history_counts_audit_and_reports(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    record = create_note(client, first)
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    before = set_rights({"reports": {"view": False, "create": False, "edit": False}})
    try:
        assert client.post("/api/events/export", headers=board_scope, json=period).status_code == 200
    finally:
        restore_rights(before)
    before = set_rights({"events": {"view": False, "create": False, "edit": False}})
    try:
        assert client.get("/api/events", headers=board_scope).status_code == 403
        assert client.get(f"/api/events/{record['id']}", headers=board_scope).status_code == 403
        assert client.post("/api/events/export", headers=board_scope, json=period).status_code == 403
        assert client.get(f"/api/history/events/{record['id']}", headers=board_scope).status_code == 403
        assert "events" not in client.get("/api/dashboard", headers=board_scope).json()["counts"]
        assert not any(row["entity"] == "event_note" for row in client.get("/api/audit", headers=board_scope).json())
        catalog = client.get("/api/reports/catalog", headers=board_scope).json()
        assert not any(area["area"] == "events" for area in catalog["areas"])
        assert client.post("/api/events", headers=board_scope, json={
            "event_date": "2026-10-23", "title": "Nicht erlaubt", "notes": "Keine Freigabe",
        }).status_code == 403
    finally:
        restore_rights(before)


def test_event_notes_transfer_roundtrip_and_archives_without_notes(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    first = scopes[0]
    record = create_note(client, first)
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200, archive.text
    destination = import_zip(client, admin, archive.content)
    assert destination.status_code == 201, destination.text
    imported_scope = {**admin, "X-Community-ID": str(destination.json()["id"])}
    imported = client.get("/api/events", headers=imported_scope).json()[0]
    assert imported["id"] != record["id"]
    assert {key: imported[key] for key in ("event_date", "title", "notes", "created_at")} == {
        key: record[key] for key in ("event_date", "title", "notes", "created_at")
    }
    files = unpack(archive.content)
    manifest = json.loads(files["manifest.json"])
    manifest["records"].pop("events")
    files["manifest.json"] = json.dumps(manifest).encode()
    legacy = import_zip(client, admin, pack(files))
    assert legacy.status_code == 201, legacy.text
    assert client.get("/api/events", headers={**admin, "X-Community-ID": str(legacy.json()["id"])}).json() == []
