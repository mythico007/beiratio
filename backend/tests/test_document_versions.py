import json

import pytest

from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights


def upload(client, headers, name="Vertrag", version="1", category="Allgemein", content=b"%PDF-old",
           document_date=None):
    params = {"name": name, "version": version, "category": category}
    if document_date:
        params["document_date"] = document_date
    response = client.post("/api/documents", headers=headers,
                           params=params,
                           files={"file": ("vertrag.pdf", content, "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_upload_limit_is_global_persistent_admin_only_and_strictly_validated(multiweg):
    from app import main

    client, admin, scopes, _, board, _ = multiweg
    url = "/api/settings/document-upload"
    original = client.get(url, headers=admin).json()
    try:
        assert client.get(url).status_code == 401
        assert client.get(url, headers=board).json() == original
        assert client.put(url, headers=board, json={"max_document_mib": 100}).status_code == 403
        for value in (0, 251, 1.5, "25", True, None):
            assert client.put(url, headers=admin, json={"max_document_mib": value}).status_code == 422
        assert client.put(url, headers=admin, json={"max_document_mib": 100, "extra": 1}).status_code == 422
        assert client.put(url, headers=admin, json={"max_document_mib": 250}).json() == {"max_document_mib": 250}
        for headers in scopes:
            assert client.get("/api/settings", headers=headers).json()["document_upload_limit_mib"] == 250
        with main.SessionLocal() as db:
            assert json.loads(db.get(main.AppSetting, "document_upload").value) == {"max_document_mib": 250}
    finally:
        assert client.put(url, headers=admin, json=original).status_code == 200


def test_limit_changes_apply_to_uploads_and_versions_without_blocking_existing_files(multiweg):
    client, admin, scopes, *_ = multiweg
    headers = scopes[0]
    url = "/api/settings/document-upload"
    original = client.get(url, headers=admin).json()
    try:
        assert client.put(url, headers=admin, json={"max_document_mib": 1}).status_code == 200
        content = b"x" * (1024 * 1024)
        document = upload(client, headers, content=content)
        assert client.put(url, headers=admin, json={"max_document_mib": 2}).status_code == 200
        larger = content + b"x"
        response = client.post(f"/api/documents/{document}/versions", headers=headers, params={"version": "2"},
                               files={"file": ("neu.pdf", larger, "application/pdf")})
        assert response.status_code == 201, response.text
        version = response.json()["id"]
        assert client.put(url, headers=admin, json={"max_document_mib": 1}).status_code == 200
        for endpoint, params in (("/api/documents", {"name": "Zu groß"}),
                                 (f"/api/documents/{document}/versions", {"version": "3"})):
            response = client.post(endpoint, headers=headers, params=params,
                                   files={"file": ("gross.pdf", larger, "application/pdf")})
            assert response.status_code == 413
            assert "1 MiB (1.048.576 Bytes)" in response.json()["detail"]
        assert client.get(f"/api/documents/{version}/download", headers=headers).content == larger
        exported = client.get("/api/settings/data-export", headers=headers)
        assert exported.status_code == 200, exported.text
        from test_data_transfer import import_zip
        assert import_zip(client, admin, exported.content, "Uploadgrenze").status_code == 201
    finally:
        assert client.put(url, headers=admin, json=original).status_code == 200


def test_onedrive_links_use_configured_limit_but_existing_downloads_remain_available(multiweg, monkeypatch):
    import io
    from app import onedrive

    client, admin, scopes, *_ = multiweg
    headers = scopes[0]
    url = "/api/settings/document-upload"
    original = client.get(url, headers=admin).json()
    content = b"x" * (3 * 1024 * 1024)
    monkeypatch.setattr(onedrive, "_config", lambda *_: {**onedrive.DEFAULTS, "enabled": True, "auth_mode": "personal"})
    monkeypatch.setattr(onedrive, "_graph_json", lambda *_: {
        "id": "file", "name": "gross.pdf", "parentReference": {"driveId": "drive"},
        "file": {"mimeType": "application/pdf"}, "size": len(content), "webUrl": "https://onedrive.live.com/file",
    })
    monkeypatch.setattr(onedrive, "_access_token", lambda *_: "test-token")
    monkeypatch.setattr(onedrive, "urlopen", lambda *_, **__: io.BytesIO(content))
    try:
        assert client.put(url, headers=admin, json={"max_document_mib": 2}).status_code == 200
        response = client.post("/api/documents/onedrive", headers=headers, json={"file_path": "gross.pdf"})
        assert response.status_code == 413
        assert "2 MiB" in response.json()["detail"]
        assert client.put(url, headers=admin, json={"max_document_mib": 4}).status_code == 200
        response = client.post("/api/documents/onedrive", headers=headers, json={"file_path": "gross.pdf"})
        assert response.status_code == 201, response.text
        assert client.put(url, headers=admin, json={"max_document_mib": 2}).status_code == 200
        assert client.get(f"/api/documents/{response.json()['id']}/download", headers=headers).content == content
    finally:
        assert client.put(url, headers=admin, json=original).status_code == 200


def test_24_mib_document_upload_version_download_and_history_export(multiweg):
    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    content = b"%PDF-" + b"x" * (24 * 1024 * 1024 - 5)
    original = upload(client, headers, content=content)
    assert client.get(f"/api/documents/{original}/download", headers=headers).content == content
    response = client.post(f"/api/documents/{original}/versions", headers=headers, params={"version": "2"},
                           files={"file": ("neu.pdf", content, "application/pdf")})
    assert response.status_code == 201, response.text
    assert client.get(f"/api/documents/{response.json()['id']}/download", headers=headers).content == content
    assert client.get("/api/settings/data-export", headers=headers).status_code == 200


def test_upload_above_50_mib_reports_limit_and_leaves_no_document_or_file(multiweg):
    from app import main

    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    before_files = set(main.UPLOAD_DIR.iterdir())
    before_documents = client.get("/api/documents?include_versions=true", headers=headers).json()
    response = client.post("/api/documents", headers=headers, params={"name": "Zu groß"},
                           files={"file": ("gross.pdf", b"x" * (50 * 1024 * 1024 + 1), "application/pdf")})
    assert response.status_code == 413
    assert "50 MiB" in response.json()["detail"]
    assert "52.428.800 Bytes" in response.json()["detail"]
    assert set(main.UPLOAD_DIR.iterdir()) == before_files
    assert client.get("/api/documents?include_versions=true", headers=headers).json() == before_documents


def test_document_date_orders_versions_without_mixing_metadata_or_files(multiweg):
    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    entries = [
        ("2026.10.28", "2026-10-28", b"%PDF-2026"),
        ("2001.08.17", "2001-06-17", b"%PDF-2001"),
        ("2015.09.22", "2015-09-22", b"%PDF-2015"),
    ]
    ids = [upload(client, headers, version=version, document_date=day, content=content)
           for version, day, content in entries]
    latest = client.get("/api/documents", headers=headers).json()
    assert [row["id"] for row in latest] == [ids[0]]
    assert latest[0]["version"] == latest[0]["latest_version"] == "2026.10.28"
    versions = client.get("/api/documents?include_versions=true", headers=headers).json()
    assert [row["id"] for row in versions] == [ids[0], ids[2], ids[1]]
    for document_id, (version, day, content) in zip(ids, entries):
        row = next(row for row in versions if row["id"] == document_id)
        assert (row["version"], row["document_date"]) == (version, day)
        assert row["latest_document_id"] == ids[0]
        assert row["latest_version"] == "2026.10.28"
        assert row["is_latest"] is (document_id == ids[0])
        assert client.get(f"/api/documents/{document_id}/download", headers=headers).content == content


def test_same_document_date_uses_last_upload_and_missing_date_uses_upload_day(multiweg):
    from datetime import datetime, timezone
    from app import main

    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    first = upload(client, headers, version="9", document_date="2026-10-28")
    second = upload(client, headers, version="2", document_date="2026-10-28")
    with main.SessionLocal() as db:
        db.get(main.Document, first).created_at = datetime(2026, 11, 2, tzinfo=timezone.utc)
        db.get(main.Document, second).created_at = datetime(2026, 11, 3, tzinfo=timezone.utc)
        db.commit()
    assert client.get("/api/documents", headers=headers).json()[0]["id"] == second
    undated = upload(client, headers, version="Ohne Datum")
    with main.SessionLocal() as db:
        db.get(main.Document, undated).created_at = datetime(2026, 10, 27, tzinfo=timezone.utc)
        db.commit()
    assert client.get("/api/documents", headers=headers).json()[0]["id"] == second
    with main.SessionLocal() as db:
        db.get(main.Document, undated).created_at = datetime(2026, 10, 29, tzinfo=timezone.utc)
        db.commit()
    assert client.get("/api/documents", headers=headers).json()[0]["id"] == undated


def test_latest_list_groups_only_same_name_category_and_community(multiweg):
    client, _, scopes, *_ = multiweg
    first, second, _ = scopes
    old = upload(client, first)
    latest = upload(client, first, version="2", content=b"%PDF-new")
    other_category = upload(client, first, category="Verträge")
    other_name = upload(client, first, name="Anderer Vertrag")
    foreign = upload(client, second, version="3")
    rows = client.get("/api/documents", headers=first).json()
    assert {row["id"] for row in rows} == {latest, other_category, other_name}
    versions = client.get("/api/documents?include_versions=true", headers=first).json()
    previous = next(row for row in versions if row["id"] == old)
    assert previous["is_latest"] is False
    assert previous["latest_document_id"] == latest
    assert previous["latest_version"] == "2"
    assert previous["version_count"] == 2
    assert foreign not in {row["id"] for row in versions}
    dashboard = client.get("/api/dashboard", headers=first).json()
    assert dashboard["documents"] == dashboard["counts"]["documents"] == 3
    assert client.get(f"/api/documents/{old}/download", headers=first).content == b"%PDF-old"
    assert client.get(f"/api/documents/{old}/download", headers=second).status_code == 404


@pytest.mark.parametrize("area,body", [
    ("items", {"title": "Verknüpfter Vorgang", "category": "Allgemein"}),
    ("resolutions", {"title": "Verknüpfter Beschluss", "number": "V-1"}),
    ("offers", {"supplier": "Firma", "subject": "Verknüpftes Angebot"}),
    ("inspections", {"object_name": "Haus", "inspection_type": "Prüfung", "due_date": "2027-01-01"}),
    ("projects", {"title": "Verknüpftes Projekt"}),
    ("warranties", {"title": "Verknüpfte Gewährleistung"}),
])
def test_new_version_keeps_all_business_links_pinned_and_can_be_selected_explicitly(multiweg, area, body):
    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    original = upload(client, headers)
    response = client.post(f"/api/{area}", headers=headers, json={**body, "document_ids": [original]})
    assert response.status_code == 201, response.text
    record_id = response.json()["id"]
    response = client.post(f"/api/documents/{original}/versions", headers=headers, params={"version": "2"},
                           files={"file": ("neu.pdf", b"%PDF-new", "application/pdf")})
    assert response.status_code == 201, response.text
    new_id = response.json()["id"]
    assert new_id != original
    record = next(row for row in client.get(f"/api/{area}", headers=headers).json() if row["id"] == record_id)
    assert record["document_ids"] == [original]
    assert client.get(f"/api/documents/{original}/download", headers=headers).content == b"%PDF-old"
    assert client.get(f"/api/documents/{new_id}/download", headers=headers).content == b"%PDF-new"
    assert client.patch(f"/api/{area}/{record_id}", headers=headers,
                        json={**body, "document_ids": [new_id]}).json()["document_ids"] == [new_id]
    assert client.get("/api/history/verify", headers=headers).json()["chain_valid"]


def test_family_rename_preserves_grouping_and_export_roundtrip_preserves_pinned_versions(multiweg):
    client, admin, scopes, *_ = multiweg
    headers = scopes[0]
    original = upload(client, headers)
    latest = upload(client, headers, version="2", content=b"%PDF-new")
    item = client.post("/api/items", headers=headers,
                       json={"title": "Versioniert", "category": "Allgemein", "document_ids": [original]}).json()
    response = client.patch(f"/api/documents/{latest}", headers=headers,
                            json={"name": "Neuer Name", "category": "Verträge", "version": "2"})
    assert response.status_code == 200
    versions = client.get("/api/documents?include_versions=true", headers=headers).json()
    assert len(versions) == 2
    assert all(row["name"] == "Neuer Name" and row["category"] == "Verträge" for row in versions)
    from test_data_transfer import import_zip

    exported = client.get("/api/settings/data-export", headers=headers)
    assert exported.status_code == 200, exported.text
    imported = import_zip(client, admin, exported.content, "Versionenimport")
    assert imported.status_code == 201, imported.text
    target = {**admin, "X-Community-ID": str(imported.json()["id"])}
    assert len(client.get("/api/documents", headers=target).json()) == 1
    imported_versions = client.get("/api/documents?include_versions=true", headers=target).json()
    assert len(imported_versions) == 2
    imported_item = client.get("/api/items", headers=target).json()[0]
    pinned_id = imported_item["document_ids"][0]
    assert next(row for row in imported_versions if row["id"] == pinned_id)["is_latest"] is False
    assert client.get(f"/api/documents/{pinned_id}/download", headers=target).content == b"%PDF-old"
    assert item["document_ids"] == [original]


def test_version_access_respects_document_rights(multiweg):
    client, admin, scopes, _, board, _ = multiweg
    original = upload(client, scopes[0])
    previous = set_rights({"documents": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        for path in ("/api/documents", "/api/documents?include_versions=true",
                     f"/api/documents/{original}/download", f"/api/documents/{original}/versions"):
            assert client.get(path, headers=board).status_code == 403
    finally:
        restore_rights(previous)


def test_reports_list_latest_documents_but_identify_outdated_pinned_references(multiweg, monkeypatch):
    from app import reporting

    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    original = upload(client, headers)
    latest = upload(client, headers, version="2", content=b"%PDF-new")
    item = client.post("/api/items", headers=headers,
                       json={"title": "Versionierter Bericht", "category": "Allgemein",
                             "document_ids": [original]}).json()
    captured = []

    def pdf(title, community, sections):
        captured.append(sections)
        return b"%PDF-report"

    monkeypatch.setattr(reporting, "_pdf", pdf)
    response = client.post("/api/reports/export?format=pdf", headers=headers,
                           json={"title": "Dokumente", "sections": [
                               {"area": "documents", "columns": ["name", "version"]}]})
    assert response.status_code == 200, response.text
    assert captured[-1][0][2] == [["Vertrag", "2"]]
    response = client.get(f"/api/reports/items/{item['id']}/pdf", headers=headers)
    assert response.status_code == 200, response.text
    document_section = next(section for section in captured[-1] if section[0] == "Dokumente")
    assert len(document_section[2]) == 1
    assert document_section[2][0][2] == "1 (Veraltete Version - aktuell: 2)"
    assert client.get(f"/api/documents/{latest}/download", headers=headers).content == b"%PDF-new"


def test_restoring_a_renamed_document_adds_to_current_family_without_changing_pinned_files(multiweg):
    client, _, scopes, *_ = multiweg
    headers = scopes[0]
    original = upload(client, headers)
    revision = client.get(f"/api/history/documents/{original}", headers=headers).json()["revisions"][0]
    latest = upload(client, headers, version="2", content=b"%PDF-new")
    assert client.patch(f"/api/documents/{latest}", headers=headers,
                        json={"name": "Umbenannt", "category": "Verträge", "version": "2"}).status_code == 200
    expected = client.get(f"/api/history/documents/{original}", headers=headers).json()["revisions"][0]["id"]
    response = client.post(f"/api/history/documents/{original}/{revision['id']}/restore",
                           headers=headers, json={"expected_revision_id": expected})
    assert response.status_code == 200, response.text
    restored = response.json()["id"]
    current = client.get("/api/documents", headers=headers).json()
    assert len(current) == 1
    assert current[0]["id"] == restored and current[0]["name"] == "Umbenannt"
    assert current[0]["version_count"] == 3
    assert client.get(f"/api/documents/{original}/download", headers=headers).content == b"%PDF-old"
    assert client.get(f"/api/documents/{latest}/download", headers=headers).content == b"%PDF-new"
    assert client.get(f"/api/documents/{restored}/download", headers=headers).content == b"%PDF-old"
