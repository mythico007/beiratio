import json

import pytest

from app import main
from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights
from test_data_transfer import import_zip, pack, unpack


def create_topic(client, headers, **values):
    response = client.post("/api/agenda", headers=headers, json={"title": "Dachsanierung", **values})
    assert response.status_code == 201, response.text
    return response.json()


def test_meeting_status_settings_are_global_and_validated(multiweg):
    client, _, scopes, _, board, _ = multiweg
    first, second, _ = scopes
    original = client.get("/api/settings", headers=first).json()["meeting_statuses"]
    url = "/api/settings/meeting-statuses"
    try:
        assert client.put(url, json={"meeting_statuses": ["Offen"]}).status_code == 401
        response = client.put(url, headers=board, json={"meeting_statuses": [" Neu ", "Besprochen"]})
        assert response.status_code == 200
        assert response.json()["meeting_statuses"] == ["Neu", "Besprochen"]
        assert client.get("/api/settings", headers=first).json()["meeting_statuses"] == ["Neu", "Besprochen"]
        assert client.get("/api/settings", headers=second).json()["meeting_statuses"] == ["Neu", "Besprochen"]
        for values in ([], [" "], ["Neu", "neu"], ["x" * 101], ["Test"] * 101):
            assert client.put(url, headers=first, json={"meeting_statuses": values}).status_code == 422
        assert client.get("/api/settings", headers=second).json()["meeting_statuses"] == ["Neu", "Besprochen"]
    finally:
        assert client.put(url, headers=first, json={"meeting_statuses": original}).status_code == 200


def test_agenda_crud_scope_statuses_and_history(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    topic = create_topic(client, board_scope, title=" Dachsanierung ", description="Angebote abstimmen")
    assert topic["title"] == "Dachsanierung"
    assert topic["status"] == "Geplant" and topic["meeting_date"] is None
    path = f"/api/agenda/{topic['id']}"
    assert client.get(path, headers=first).json() == topic
    assert client.get("/api/agenda", headers=second).json() == []
    assert client.get(path, headers=second).status_code == 404
    assert client.patch(path, headers=second, json={"title": "Fremd"}).status_code == 404
    assert client.delete(path, headers=second).status_code == 404
    assert client.get("/api/dashboard", headers=first).json()["counts"]["agenda"] == 1
    original = client.get(f"/api/history/agenda/{topic['id']}", headers=first).json()["revisions"][0]
    for status in ("Besprochen", "Übernommen", "Zurückgestellt", "Verworfen"):
        changed = client.patch(path, headers=board_scope, json={
            "title": topic["title"], "status": status, "meeting_date": "2027-03-15", "notes": "Ergebnis festgehalten",
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["status"] == status
    assert client.delete(path, headers=board_scope).status_code == 403
    assert client.delete(path, headers=first).status_code == 204
    latest = client.get(f"/api/history/agenda/{topic['id']}", headers=first).json()["revisions"][0]
    response = client.post(f"/api/history/agenda/{topic['id']}/{original['id']}/restore",
                           headers=first, json={"expected_revision_id": latest["id"]})
    assert response.status_code == 200, response.text
    assert client.get(path, headers=first).json() == topic
    assert client.get(f"/api/history/agenda/{topic['id']}", headers=second).json()["revisions"] == []


@pytest.mark.parametrize("changes", [
    {"title": "  "}, {"title": "x" * 241}, {"description": "x" * 20001}, {"notes": "x" * 20001},
    {"status": "Unbekannt"}, {"meeting_date": "2027-02-29"}, {"community_id": 1},
])
def test_agenda_validation(multiweg, changes):
    client, _, scopes, _, _, _ = multiweg
    assert client.post("/api/agenda", headers=scopes[0], json={"title": "TOP", **changes}).status_code == 422
    assert client.get("/api/agenda", headers=scopes[0]).json() == []


def test_agenda_dated_notes_are_saved_and_validated(multiweg):
    client, _, scopes, _, _, _ = multiweg
    response = client.post("/api/agenda", headers=scopes[0], json={
        "title": "Heizungsanlage prüfen",
        "dated_notes": [{"date": "2027-02-10", "text": "Fragen zur Wartung sammeln."}],
    })
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["dated_notes"] == [{"date": "2027-02-10", "text": "Fragen zur Wartung sammeln."}]
    assert client.patch(f"/api/agenda/{record['id']}", headers=scopes[0], json={
        "title": "Heizungsanlage prüfen", "dated_notes": [{"date": "2027-02-30", "text": "Ungültiges Datum"}],
    }).status_code == 422


def test_agenda_permissions_cover_crud_history_counts_audit_and_reports(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    topic = create_topic(client, first)
    path = f"/api/agenda/{topic['id']}"
    before = set_rights({"agenda": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        for method, url, kwargs in [
            ("get", "/api/agenda", {}), ("get", path, {}),
            ("post", "/api/agenda", {"json": {"title": "Neu"}}),
            ("patch", path, {"json": {"title": "Geändert"}}), ("delete", path, {}),
            ("get", f"/api/history/agenda/{topic['id']}", {}),
        ]:
            assert getattr(client, method)(url, headers=board_scope, **kwargs).status_code == 403
        assert "agenda" not in client.get("/api/dashboard", headers=board_scope).json()["counts"]
        assert not any(row["entity"] == "agenda_item" for row in client.get("/api/audit", headers=board_scope).json())
        catalog = client.get("/api/reports/catalog", headers=board_scope).json()
        assert "agenda" not in {entry["area"] for entry in catalog["areas"]}
    finally:
        restore_rights(before)
    assert client.get("/api/agenda").status_code == 401
    assert client.get("/api/agenda", headers={**board, "X-Community-ID": str(communities[2])}).status_code == 403


def test_agenda_export_import_and_legacy_archives(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    topic = create_topic(client, scopes[0], meeting_date="2027-03-15", status="Übernommen", notes="In Tagesordnung",
                         dated_notes=[{"date": "2027-03-10", "text": "Fragen zur Tagesordnung sammeln."}])
    archive = client.get("/api/settings/data-export", headers=scopes[0])
    assert archive.status_code == 200, archive.text
    imported = import_zip(client, admin, archive.content)
    assert imported.status_code == 201, imported.text
    scope = {**admin, "X-Community-ID": str(imported.json()["id"])}
    copy = client.get("/api/agenda", headers=scope).json()[0]
    assert {key: copy[key] for key in topic if key != "id"} == {key: value for key, value in topic.items() if key != "id"}
    files = unpack(archive.content)
    manifest = json.loads(files["manifest.json"])
    manifest["records"].pop("agenda")
    files["manifest.json"] = json.dumps(manifest).encode()
    legacy = import_zip(client, admin, pack(files))
    assert legacy.status_code == 201, legacy.text
    assert client.get("/api/agenda", headers={**admin, "X-Community-ID": str(legacy.json()["id"])}).json() == []


def test_navigation_is_personal_scoped_validated_and_extensible(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    initial = client.get("/api/settings", headers=first).json()["navigation_order"]
    assert "agenda" in initial
    changed = list(reversed(initial))
    url = "/api/settings/navigation-order"
    assert client.put(url, headers=first, json={"navigation_order": changed}).status_code == 200
    assert client.get("/api/settings", headers=first).json()["navigation_order"] == changed
    assert client.get("/api/settings", headers=second).json()["navigation_order"] == initial
    assert client.get("/api/settings", headers=board_scope).json()["navigation_order"] == initial
    assert client.put(url, headers=board_scope, json={"navigation_order": changed}).status_code == 200
    assert client.get("/api/settings", headers=first).json()["navigation_order"] == changed
    assert client.put(url, headers={**board, "X-Community-ID": str(communities[2])},
                      json={"navigation_order": initial}).status_code == 403
    assert client.put(url, json={"navigation_order": initial}).status_code == 401
    for invalid in ([], initial[:-1], initial + [initial[0]], ["unknown", *initial[1:]]):
        assert client.put(url, headers=first, json={"navigation_order": invalid}).status_code == 422
    with main.SessionLocal() as db:
        user_id = client.get("/api/auth/me", headers=first).json()["id"]
        preference = db.get(main.NavigationPreference, (user_id, communities[0]))
        preference.order = ["reports", "obsolete", "items"]
        db.commit()
    extended = client.get("/api/settings", headers=first).json()["navigation_order"]
    assert extended[:2] == ["reports", "items"]
    assert set(extended) == set(initial) and len(extended) == len(initial)
