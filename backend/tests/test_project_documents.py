from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights
from test_data_transfer import import_zip


def test_project_documents_scope_history_transfer_and_delete_protection(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    document = client.post("/api/documents", headers=first, params={"name": "Projektplan"},
                           files={"file": ("plan.pdf", b"%PDF-project-plan", "application/pdf")}).json()
    body = {"title": "Dokumentprojekt", "document_ids": [document["id"]]}
    created = client.post("/api/projects", headers=first, json=body)
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["document_ids"] == [document["id"]]
    assert client.post("/api/projects", headers=second, json=body).status_code == 400
    assert client.patch(f"/api/projects/{project['id']}", headers=second, json=body).status_code == 404
    assert client.delete(f"/api/documents/{document['id']}", headers=first).status_code == 409
    history_path = f"/api/history/projects/{project['id']}"
    original = client.get(history_path, headers=first).json()["revisions"][0]
    assert original["state"]["document_ids"] == [document["id"]]
    changed = client.patch(f"/api/projects/{project['id']}", headers=first, json={"title": "Ohne Links", "document_ids": []})
    assert changed.status_code == 200
    assert changed.json()["document_ids"] == []
    latest = client.get(history_path, headers=first).json()["revisions"][0]
    restored = client.post(f"{history_path}/{original['id']}/restore", headers=first,
                           json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    assert client.get("/api/projects", headers=first).json()[0]["document_ids"] == [document["id"]]
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200
    imported = import_zip(client, admin, archive.content)
    assert imported.status_code == 201, imported.text
    target = {**admin, "X-Community-ID": str(imported.json()["id"])}
    imported_document = client.get("/api/documents", headers=target).json()[0]
    assert imported_document["id"] != document["id"]
    assert client.get("/api/projects", headers=target).json()[0]["document_ids"] == [imported_document["id"]]
    assert client.delete(f"/api/projects/{project['id']}", headers=first).status_code == 204
    assert client.delete(f"/api/documents/{document['id']}", headers=first).status_code == 204


def test_project_document_permissions_validation_and_preservation(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    document = client.post("/api/documents", headers=first, params={"name": "Plan"},
                           files={"file": ("plan.pdf", b"%PDF-test", "application/pdf")}).json()
    body = {"title": "Projekt", "document_ids": [document["id"]]}
    project = client.post("/api/projects", headers=first, json=body).json()
    for ids in ([document["id"], document["id"]], [0], [-1], [document["id"]] * 101):
        assert client.post("/api/projects", headers=first, json={**body, "document_ids": ids}).status_code == 422
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    before = set_rights({"documents": {"view": False, "create": False, "edit": False}})
    try:
        assert client.post("/api/projects", headers=board_scope, json=body).status_code == 403
        path = f"/api/projects/{project['id']}"
        for update in ({"title": "Ohne Änderung der Links"}, body):
            response = client.patch(path, headers=board_scope, json=update)
            assert response.status_code == 200, response.text
            assert response.json()["document_ids"] == [document["id"]]
        assert client.patch(path, headers=board_scope, json={**body, "document_ids": []}).status_code == 403
    finally:
        restore_rights(before)
