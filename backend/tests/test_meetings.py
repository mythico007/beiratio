import json

from test_data_transfer import import_zip, pack, unpack
from test_multiweg import multiweg
from test_reporting import restore_rights, set_rights


def create(client, headers, **values):
    response = client.post("/api/meetings", headers=headers, json={
        "title": "Heizung", "description": "Wartung besprechen", **values,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_scope_permissions_validation_and_status_retention(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, third = scopes
    body = {"creation_date": "2026-01-01", "meeting_date": "2026-02-01",
            "follow_up_date": "2026-03-01", "priority": "Hoch",
            "assignee": "Beirat", "result": "Angebot anfordern"}
    topic = create(client, first, **body)
    other = create(client, third)
    assert all(topic[key] == value for key, value in body.items())
    board_headers = {**board, "X-Community-ID": str(communities[0])}
    overview = client.get("/api/meetings-overview", headers=board_headers)
    assert overview.status_code == 200
    assert topic["id"] in [row["id"] for row in overview.json()]
    assert other["id"] not in [row["id"] for row in overview.json()]
    assert client.get(f"/api/meetings/{topic['id']}", headers=second).status_code == 404
    assert client.patch(f"/api/meetings/{topic['id']}", headers=second, json={"title": "x", "description": "y"}).status_code == 404
    for invalid in ({"description": "  "}, {"title": ""}, {"priority": "Sofort"}, {"meeting_date": "2026-02-30"}, {"status": "Ungültig"}):
        assert client.post("/api/meetings", headers=first, json={"title": "x", "description": "y", **invalid}).status_code == 422
    original = client.get("/api/settings", headers=first).json()["meeting_statuses"]
    try:
        assert client.put("/api/settings/meeting-statuses", headers=first, json={"meeting_statuses": ["Neu"]}).status_code == 200
        edited = client.patch(f"/api/meetings/{topic['id']}", headers=first, json={
            "title": topic["title"], "description": topic["description"], "status": topic["status"], **body,
        })
        assert edited.status_code == 200, edited.text
        assert create(client, first)["status"] == "Neu"
    finally:
        assert client.put("/api/settings/meeting-statuses", headers=first, json={"meeting_statuses": original}).status_code == 200
    before = set_rights({"meetings": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        assert client.get("/api/meetings-overview", headers=board_headers).status_code == 403
        assert client.get("/api/meetings", headers=board_headers).status_code == 403
    finally:
        restore_rights(before)


def test_links_history_and_export_roundtrip(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    item = client.post("/api/items", headers=first, json={"title": "Vorgang", "category": "Wartung"}).json()
    project = client.post("/api/projects", headers=first, json={"title": "Projekt"}).json()
    document = client.post("/api/documents", headers=first, params={"name": "Test.pdf", "category": "Allgemein"},
                           files={"file": ("Test.pdf", b"%PDF-test", "application/pdf")}).json()
    foreign = client.post("/api/projects", headers=second, json={"title": "Fremd"}).json()
    topic = create(client, first, work_item_ids=[item["id"]], meeting_date="2027-01-01", follow_up_date="2027-02-01")
    report = client.get(f"/api/reports/items/{item['id']}/pdf", headers=first)
    assert report.status_code == 200 and report.content.startswith(b"%PDF-")
    path = f"/api/record-links/meetings/{topic['id']}"
    changes = [{"area": "projects", "id": project["id"], "linked": True},
               {"area": "documents", "id": document["id"], "linked": True}]
    response = client.put(path, headers=first, json={"link_changes": changes})
    assert response.status_code == 200, response.text
    reverse = client.get(f"/api/record-links/projects/{project['id']}", headers=first).json()
    assert any(link["area"] == "meetings" and link["id"] == topic["id"] for link in reverse)
    assert client.put(path, headers=first, json={"link_changes": [
        {"area": "projects", "id": foreign["id"], "linked": True}]}).status_code == 404
    assert client.delete(f"/api/documents/{document['id']}", headers=first).status_code == 409
    assert client.delete(f"/api/projects/{project['id']}", headers=first).status_code == 409
    original = client.get(f"/api/history/meetings/{topic['id']}", headers=first).json()["revisions"][0]
    changed = client.patch(f"/api/meetings/{topic['id']}", headers=first, json={
        "title": "Neu", "description": "Text", "meeting_date": "2027-04-01"})
    assert changed.status_code == 200, changed.text
    latest = client.get(f"/api/history/meetings/{topic['id']}", headers=first).json()["revisions"][0]
    restored = client.post(f"/api/history/meetings/{topic['id']}/{original['id']}/restore",
                           headers=first, json={"expected_revision_id": latest["id"]})
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/meetings/{topic['id']}", headers=first).json()["meeting_date"] == "2027-01-01"
    archive = client.get("/api/settings/data-export", headers=first)
    assert archive.status_code == 200, archive.text
    imported = import_zip(client, admin, archive.content)
    assert imported.status_code == 201, imported.text
    scope = {**admin, "X-Community-ID": str(imported.json()["id"])}
    copy = client.get("/api/meetings", headers=scope).json()[0]
    assert copy["title"] == topic["title"] and copy["follow_up_date"] == "2027-02-01"
    linked = client.get(f"/api/record-links/meetings/{copy['id']}", headers=scope).json()
    assert {row["area"] for row in linked} >= {"items", "projects", "documents"}
    assert all(row["id"] != {"items": item["id"], "projects": project["id"], "documents": document["id"]}[row["area"]]
               for row in linked if row["area"] in {"items", "projects", "documents"})
    files = unpack(archive.content)
    manifest = json.loads(files["manifest.json"])
    manifest["records"]["meetings"][0]["data"]["linked_records"]["projects"] = [99999999]
    files["manifest.json"] = json.dumps(manifest).encode()
    assert import_zip(client, admin, pack(files)).status_code == 400


def test_hidden_links_are_not_visible_or_mutable(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first = scopes[0]
    board_headers = {**board, "X-Community-ID": str(communities[0])}
    topic = create(client, first)
    project = client.post("/api/projects", headers=first, json={"title": "Geschützt"}).json()
    path = f"/api/record-links/meetings/{topic['id']}"
    change = {"area": "projects", "id": project["id"], "linked": True}
    assert client.put(path, headers=first, json={"link_changes": [change]}).status_code == 200
    before = set_rights({"projects": {"view": False, "create": False, "edit": False, "delete": False}})
    try:
        assert not any(row["area"] == "projects" for row in client.get(path, headers=board_headers).json())
        assert client.put(path, headers=board_headers, json={"link_changes": [{**change, "linked": False}]}).status_code == 403
        edited = client.patch(f"/api/meetings/{topic['id']}", headers=board_headers, json={
            "title": "Geändert", "description": "Unverändert verknüpft",
        })
        assert edited.status_code == 200, edited.text
    finally:
        restore_rights(before)
    assert any(row["area"] == "projects" and row["id"] == project["id"]
               for row in client.get(path, headers=first).json())


def test_meeting_topics_can_be_assigned_to_an_accessible_community(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    board_first = {**board, "X-Community-ID": str(communities[0])}
    topic = create(client, board_first, community_id=communities[1])
    assert topic["community_id"] == communities[1]
    assert topic["id"] not in [row["id"] for row in client.get("/api/meetings", headers=scopes[0]).json()]
    assert topic["id"] in [row["id"] for row in client.get("/api/meetings", headers=scopes[1]).json()]

    board_second = {**board, "X-Community-ID": str(communities[1])}
    moved = client.patch(f"/api/meetings/{topic['id']}", headers=board_second, json={
        "title": topic["title"], "description": topic["description"],
        "community_id": communities[0],
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["community_id"] == communities[0]
    available = client.get("/api/communities", headers=board).json()
    assert next(item for item in available if item["id"] == communities[0])["short_name"] == ""
    assert client.get(f"/api/meetings/{topic['id']}", headers=board_second).status_code == 404
    forbidden = client.post("/api/meetings", headers=board_first, json={
        "title": "Nicht zugänglich", "description": "Test", "community_id": communities[2],
    })
    assert forbidden.status_code == 403


def test_moving_meeting_transfers_its_linked_records(multiweg):
    client, _, scopes, communities, _, _ = multiweg
    first, second, _ = scopes
    linked_records = {}
    record_inputs = [
        ("projects", {"title": "Projekt"}),
        ("resolutions", {"number": "D-2", "title": "Beschluss"}),
        ("offers", {"supplier": "Firma", "subject": "Angebot"}),
        ("inspections", {"object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2099-01-01"}),
        ("warranties", {"title": "Gewährleistung"}),
        ("events", {"event_date": "2027-01-01", "title": "Ereignis", "notes": "Notiz"}),
        ("agenda", {"title": "Versammlungspunkt"}),
        ("contractors", {"name": "Firma", "trade": "Heizung"}),
    ]
    for area, body in record_inputs:
        response = client.post(f"/api/{area}", headers=first, json=body)
        assert response.status_code == 201, response.text
        linked_records[area] = response.json()

    document = client.post("/api/documents", headers=first, params={
        "name": "Protokoll.pdf", "category": "Allgemein",
    }, files={"file": ("Protokoll.pdf", b"%PDF-test", "application/pdf")})
    assert document.status_code == 201, document.text
    linked_records["documents"] = document.json()
    item = client.post("/api/items", headers=first, json={
        "title": "Vorgang", "category": "Wartung",
    })
    assert item.status_code == 201, item.text

    topic = create(client, first, work_item_ids=[item.json()["id"]])
    path = f"/api/record-links/meetings/{topic['id']}"
    changes = [{"area": area, "id": record["id"], "linked": True}
               for area, record in linked_records.items()]
    linked = client.put(path, headers=first, json={"link_changes": changes})
    assert linked.status_code == 200, linked.text

    moved = client.patch(f"/api/meetings/{topic['id']}", headers=first, json={
        "title": topic["title"], "description": topic["description"],
        "community_id": communities[1],
    })
    assert moved.status_code == 200, moved.text

    for area, record in linked_records.items():
        target_records = client.get(f"/api/{area}", headers=second).json()
        assert record["id"] in [entry["id"] for entry in target_records], area
        if area != "contractors":
            source_records = client.get(f"/api/{area}", headers=first).json()
            assert record["id"] not in [entry["id"] for entry in source_records], area
    target_items = client.get("/api/items", headers=second).json()
    assert item.json()["id"] in [entry["id"] for entry in target_items]
    assert item.json()["id"] not in [entry["id"] for entry in client.get("/api/items", headers=first).json()]
    assert communities[1] in next(
        entry for entry in client.get("/api/contractors", headers=second).json()
        if entry["id"] == linked_records["contractors"]["id"]
    )["community_ids"]
    assert {entry["area"] for entry in client.get(path, headers=second).json()} >= set(linked_records) | {"items"}


def test_moving_meeting_requires_edit_rights_for_linked_records(multiweg):
    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    item = client.post("/api/items", headers=first, json={"title": "Vorgang", "category": "Wartung"}).json()
    topic = create(client, first, work_item_ids=[item["id"]])
    before = set_rights({"items": {"view": True, "create": False, "edit": False, "delete": False}})
    try:
        response = client.patch(f"/api/meetings/{topic['id']}", headers=board, json={
            "title": topic["title"], "description": topic["description"],
            "community_id": communities[1],
        })
        assert response.status_code == 403
        assert client.get(f"/api/meetings/{topic['id']}", headers=first).status_code == 200
        assert client.get("/api/items", headers=first).json()[0]["id"] == item["id"]
        assert client.get("/api/items", headers=second).json() == []
    finally:
        restore_rights(before)


def test_moving_meeting_does_not_transfer_links_removed_in_same_update(multiweg):
    client, _, scopes, communities, _, _ = multiweg
    first, second, _ = scopes
    item = client.post("/api/items", headers=first, json={"title": "Vorgang", "category": "Wartung"}).json()
    topic = create(client, first, work_item_ids=[item["id"]])
    moved = client.patch(f"/api/meetings/{topic['id']}", headers=first, json={
        "title": topic["title"], "description": topic["description"],
        "community_id": communities[1], "work_item_ids": [],
    })
    assert moved.status_code == 200, moved.text
    assert client.get("/api/items", headers=first).json()[0]["id"] == item["id"]
    assert client.get("/api/items", headers=second).json() == []
    assert client.get(f"/api/meetings/{topic['id']}", headers=second).json()["work_item_ids"] == []
