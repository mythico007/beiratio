from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app


LINKED_BODIES = [
    ("items", {"title": "Wartung abstimmen", "category": "Wartung"}),
    ("offers", {"subject": "Wartungsangebot", "supplier": "Testfirma"}),
    ("resolutions", {"number": "D-1", "title": "Wartung beauftragen"}),
    ("inspections", {"object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2099-01-01"}),
]


@pytest.fixture
def multiweg():
    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"})
        admin = {"Authorization": f"Bearer {login.json()['access_token']}"}
        communities = []
        for suffix in ("A", "B", "C"):
            created = client.post("/api/communities", headers=admin, json={"name": f"ZZZ Test-WEG {suffix} {uuid4().hex}"})
            assert created.status_code == 201
            communities.append(created.json()["id"])
        scopes = [{**admin, "X-Community-ID": str(community_id)} for community_id in communities]
        email = f"beirat-{uuid4().hex}@example.com"
        created = client.post("/api/users", headers=admin, json={
            "name": "WEG-Beirat", "email": email, "password": "Multi-WEG-Test-Password-1",
            "role": "board", "community_ids": communities[:2],
        })
        assert created.status_code == 201
        user_id = created.json()["id"]
        login = client.post("/api/auth/login", json={"email": email, "password": "Multi-WEG-Test-Password-1"})
        board = {"Authorization": f"Bearer {login.json()['access_token']}"}
        yield client, admin, scopes, communities, board, user_id


@pytest.mark.parametrize("area,body", [
    ("items", {"title": "Privater Vorgang", "category": "Test"}),
    ("resolutions", {"number": "1", "title": "Privater Beschluss"}),
    ("offers", {"supplier": "Private Firma", "subject": "Privates Angebot"}),
    ("inspections", {"object_name": "Privates Haus", "inspection_type": "Wartung", "due_date": "2099-01-01"}),
    ("documents", {"name": "Privates Dokument", "category": "Allgemein", "version": "1.0"}),
])
def test_records_counts_audit_and_files_are_isolated(multiweg, area, body):
    client, _, scopes, communities, _, _ = multiweg
    first, second, _ = scopes
    if area == "documents":
        response = client.post(f"/api/{area}", headers=first, params={**body, "community_id": communities[1]},
                               files={"file": ("privat.pdf", b"%PDF-private", "application/pdf")})
    else:
        response = client.post(f"/api/{area}", headers=first, json={**body, "community_id": communities[1]})
    assert response.status_code == 201
    record_id = response.json()["id"]
    assert record_id in [row["id"] for row in client.get(f"/api/{area}", headers=first).json()]
    assert client.get(f"/api/{area}", headers=second).json() == []
    assert client.patch(f"/api/{area}/{record_id}", headers=second, json=body).status_code == 404
    assert client.patch(f"/api/{area}/{record_id}", headers=first, json=body).status_code == 200
    second_dashboard = client.get("/api/dashboard", headers=second).json()
    first_dashboard = client.get("/api/dashboard", headers=first).json()
    assert first_dashboard["counts"][area] == 1
    assert second_dashboard["counts"][area] == 0
    entity = {"items": "work_item", "resolutions": "resolution", "offers": "offer", "inspections": "inspection", "documents": "document"}[area]
    assert not any(row["entity"] == entity and row["entity_id"] == record_id for row in client.get("/api/audit", headers=second).json())
    assert any(row["entity"] == entity and row["entity_id"] == record_id for row in client.get("/api/audit", headers=first).json())
    if area == "items":
        assert second_dashboard["recent_items"] == []
    if area == "documents":
        for action in ("download", "preview"):
            assert client.get(f"/api/documents/{record_id}/{action}", headers=second).status_code == 404
            assert client.get(f"/api/documents/{record_id}/{action}", headers=first).status_code == 200


def test_memberships_are_enforced_and_revocation_takes_effect(multiweg):
    client, admin, scopes, communities, board, user_id = multiweg
    available = client.get("/api/communities", headers=board).json()
    assert {community["id"] for community in available} == set(communities[:2])
    for endpoint in ("settings", "dashboard", "items", "documents", "resolutions", "offers", "inspections", "contractors", "audit"):
        assert client.get(f"/api/{endpoint}", headers={**board, "X-Community-ID": str(communities[2])}).status_code == 403
    assert client.post("/api/communities", headers=board, json={"name": "Verboten"}).status_code == 403
    assert client.get("/api/users", headers=board).status_code == 403
    changed = client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": [communities[1]]})
    assert changed.status_code == 200
    assert changed.json()["community_ids"] == [communities[1]]
    assert client.get("/api/dashboard", headers={**board, "X-Community-ID": str(communities[0])}).status_code == 403
    assert client.get("/api/dashboard", headers={**board, "X-Community-ID": str(communities[1])}).status_code == 200
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": []}).status_code == 200
    from app.main import seed_database

    seed_database()
    assert client.get("/api/communities", headers=board).json() == []
    assert client.get("/api/settings", headers=board).status_code == 403
    assert client.get("/api/communities", headers=admin).status_code == 200
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": [9999999]}).status_code == 400
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": [communities[0], communities[0]]}).status_code == 400


def test_column_order_is_per_user_and_shared_across_communities(multiweg):
    client, admin, scopes, communities, board, user_id = multiweg
    url = "/api/profile/column-order/collection-items"
    first, second = scopes[:2]
    board_first = {**board, "X-Community-ID": str(communities[0])}
    assert client.get(url).status_code == 401
    assert client.get(url, headers=first).json() == {"order": []}
    assert client.get(url, headers=board_first).json() == {"order": []}
    order = {"order": ["Aktionen", "Vorgang", "Status"]}
    assert client.put(url, headers=first, json=order).json() == order
    assert client.get(url, headers=second).json() == order
    assert client.get(url, headers=board_first).json() == {"order": []}
    assert client.get("/api/profile/column-order/collection-documents", headers=first).json() == {"order": []}
    mail_order_url = "/api/profile/column-order/mail-imports"
    assert client.get(mail_order_url, headers=first).json() == {"order": []}
    assert client.put(mail_order_url, headers=first, json={"order": ["Status", "E-Mail"]}).json() == {
        "order": ["Status", "E-Mail"],
    }
    for invalid in (["Status", "Status"], [""], ["a" * 161], ["x"] * 51):
        assert client.put(url, headers=first, json={"order": invalid}).status_code == 422
    assert client.put("/api/profile/column-order/unknown", headers=first, json=order).status_code == 404
    assert client.put(url, headers=first, json={"order": []}).json() == {"order": []}
    assert client.put(url, headers=board_first, json=order).status_code == 200
    assert client.delete(f"/api/users/{user_id}", headers=admin).status_code == 204
    from app.main import ColumnPreference, SessionLocal
    with SessionLocal() as db:
        assert db.get(ColumnPreference, (user_id, "collection-items")) is None


def test_management_data_is_per_community_and_categories_remain_global(multiweg):
    client, admin, scopes, communities, board, _ = multiweg
    original = client.get("/api/settings", headers=scopes[0]).json()
    details = {
        "name": "ZZZ Verwaltungstest", "management_name": "Verwaltung Beispiel",
        "management_contact": "Frau Muster", "management_phone": "030 123", "management_mobile": "0170 456",
        "management_email": "verwaltung@example.com", "management_website": "https://example.com",
        "management_street": "Musterstraße 5", "management_postal_code": "10115",
        "management_city": "Berlin", "management_notes": "Mo–Fr 9–17 Uhr",
    }
    updated = client.put("/api/settings/community", headers=scopes[0], json=details)
    assert updated.status_code == 200
    assert updated.json()["community"]["id"] == communities[0]
    assert client.get("/api/settings", headers=scopes[1]).json()["community"]["management_name"] == ""
    board_first = {**board, "X-Community-ID": str(communities[0])}
    assert client.get("/api/settings", headers=board_first).json()["community"]["management_notes"] == details["management_notes"]
    assert client.put("/api/settings/community", headers=board_first, json=details).status_code == 403
    assert client.put("/api/settings/community", headers=scopes[0], json={**details, "management_website": "javascript:alert(1)"}).status_code == 422
    try:
        assert client.put("/api/settings/categories", headers=board_first, json={"categories": ["Globaler Test"]}).status_code == 200
        assert client.get("/api/settings", headers=scopes[1]).json()["categories"] == ["Globaler Test"]
    finally:
        assert client.put("/api/settings/categories", headers=admin, json={"categories": original["categories"]}).status_code == 200


def test_community_buildings_and_meter_type_units(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    unit = client.post("/api/units", headers=first, json={"number": "Haus-A-01"})
    assert unit.status_code == 201, unit.text

    community = client.get("/api/settings", headers=first).json()["community"]
    assert community["installation_locations"] == ["Waschküche", "Heizungskeller", "Stromzählerraum"]
    details = {key: value for key, value in community.items() if key != "id"}
    details["buildings"] = [
        {"name": "Haus A", "unit_ids": [unit.json()["id"]], "special_values": [
            {"name": "Warmwasservorlauftemperatur", "type": "number", "value": "55.5", "unit": "°C"},
            {"name": "Feuerlöscher Wartungsdatum", "type": "date", "value": "2027-03-01", "unit": ""},
        ]},
        {"name": "Haus B", "unit_ids": [], "special_values": []},
    ]
    details["meter_types"] = [{"name": "Solar", "units": ["kWh", "MWh"]}]
    details["installation_locations"].append("Keller")
    updated = client.put("/api/settings/community", headers=first, json=details)
    assert updated.status_code == 200, updated.text
    assert updated.json()["community"]["buildings"] == details["buildings"]
    assert client.put("/api/settings/community", headers=first, json={
        **details, "buildings": [{
            **details["buildings"][0], "special_values": [
                {"name": "Wartungsdatum", "type": "date", "value": "kein Datum", "unit": ""},
            ],
        }, details["buildings"][1]],
    }).status_code == 422

    foreign_unit = client.post("/api/units", headers=second, json={"number": "Haus-B-01"})
    assert foreign_unit.status_code == 201, foreign_unit.text
    assert client.put("/api/settings/community", headers=first, json={
        **details, "buildings": [{"name": "Haus A", "unit_ids": [foreign_unit.json()["id"]]}],
    }).status_code == 422
    assert client.put("/api/settings/community", headers=first, json={
        **details,
        "buildings": [{"name": "Haus A", "unit_ids": [unit.json()["id"]]},
                      {"name": "Haus B", "unit_ids": [unit.json()["id"]]}],
    }).status_code == 422

    meter = client.post("/api/meters", headers=first, json={
        "name": "Solarzähler", "meter_number": "SOLAR-01", "meter_type": "Solar", "unit": "kWh",
        "building": "Haus A", "installation_location": "Keller",
    })
    assert meter.status_code == 201, meter.text
    assert client.post("/api/meters", headers=first, json={
        "name": "Falsche Einheit", "meter_number": "SOLAR-02", "meter_type": "Solar", "unit": "m³",
        "building": "Haus A", "installation_location": "Keller",
    }).status_code == 422
    assert client.post("/api/meters", headers=first, json={
        "name": "Falscher Ort", "meter_number": "SOLAR-03", "meter_type": "Solar", "unit": "kWh",
        "building": "Haus A", "installation_location": "Dachboden",
    }).status_code == 422
    assert client.put("/api/settings/community", headers=first, json={
        **details, "meter_types": [{"name": "Solar", "units": ["MWh"]}],
    }).status_code == 409
    assert client.put("/api/settings/community", headers=first, json={
        **details, "buildings": [{"name": "Haus B", "unit_ids": []}],
    }).status_code == 409
    assert client.put("/api/settings/community", headers=first, json={
        **details, "installation_locations": details["installation_locations"][:-1],
    }).status_code == 409
    assert client.delete(f"/api/units/{unit.json()['id']}", headers=first).status_code == 409

    assert client.patch(f"/api/meters/{meter.json()['id']}", headers=first, json={
        "name": "Solarzähler", "meter_number": "SOLAR-01", "meter_type": "Solar", "unit": "kWh",
        "building": "Haus B", "installation_location": "Heizungskeller",
    }).status_code == 200
    details["buildings"] = [{"name": "Haus B", "unit_ids": []}]
    details["installation_locations"] = details["installation_locations"][:-1]
    assert client.put("/api/settings/community", headers=first, json=details).status_code == 200
    assert client.delete(f"/api/units/{unit.json()['id']}", headers=first).status_code == 204


def test_shared_contractors_and_offer_links_respect_assignments(multiweg):
    client, admin, scopes, communities, board, _ = multiweg
    first, second, third = scopes
    board_first = {**board, "X-Community-ID": str(communities[0])}
    body = {"name": "Geteilte Haustechnik", "trades": ["Heizung"], "important": True, "community_ids": communities[:2]}
    created = client.post("/api/contractors", headers=first, json=body)
    assert created.status_code == 201
    contractor_id = created.json()["id"]
    assert client.get("/api/contractors", headers=third).json() == []
    for scope in (first, second):
        assert client.get(f"/api/contractors/{contractor_id}", headers=scope).status_code == 200
        assert client.get("/api/dashboard", headers=scope).json()["important_contractors"][0]["id"] == contractor_id
        offer = client.post("/api/offers", headers=scope, json={"subject": "Wartung", "contractor_id": contractor_id})
        assert offer.status_code == 201
    assert client.post("/api/offers", headers=third, json={"subject": "Unzulässig", "contractor_id": contractor_id}).status_code == 400
    assert client.patch(f"/api/contractors/{contractor_id}", headers=first, json={**body, "community_ids": [communities[0]]}).status_code == 409
    assert client.patch(f"/api/contractors/{contractor_id}", headers=board_first, json={**body, "name": "Neuer Firmenname"}).status_code == 200
    assert client.get("/api/offers", headers=second).json()[0]["supplier"] == "Neuer Firmenname"
    shared_all = {**body, "community_ids": communities}
    assert client.patch(f"/api/contractors/{contractor_id}", headers=admin | {"X-Community-ID": str(communities[0])}, json=shared_all).status_code == 200
    fetched = client.get(f"/api/contractors/{contractor_id}", headers=board_first)
    assert fetched.status_code == 200
    assert fetched.json()["community_ids"] == communities[:2]
    assert fetched.json()["editable"] is False
    assert client.patch(f"/api/contractors/{contractor_id}", headers=board_first, json=body).status_code == 403
    assert client.post("/api/contractors", headers=board_first, json=shared_all).status_code == 403
    private = client.post("/api/contractors", headers=third, json={"name": "Nur dritte WEG", "trade": "Heizung"})
    assert private.status_code == 201
    assert client.get(f"/api/contractors/{private.json()['id']}", headers=first).status_code == 404


@pytest.mark.parametrize("area,body", [
    *LINKED_BODIES,
    ("contractors", {"name": "Zum Loeschen", "trades": ["Heizung"]}),
    ("documents", {}),
])
def test_delete_is_scoped_permission_checked_and_audited(multiweg, area, body):
    from app.main import UPLOAD_DIR

    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_first = {**board, "X-Community-ID": str(communities[0])}
    if area == "documents":
        response = client.post("/api/documents", headers=first, params={"name": "Loeschen.pdf"},
                               files={"file": ("Loeschen.pdf", b"%PDF-test", "application/pdf")})
        path = UPLOAD_DIR / response.json()["filename"]
        assert path.is_file()
    else:
        response = client.post(f"/api/{area}", headers=first, json=body)
    assert response.status_code == 201
    record_id = response.json()["id"]
    url = f"/api/{area}/{record_id}"
    assert client.delete(url, headers=board_first).status_code == 403
    assert client.delete(url, headers=second).status_code == 404
    assert client.delete(url, headers=first).status_code == 204
    assert client.delete(url, headers=first).status_code == 404
    assert client.get(f"/api/{area}", headers=first).json() == []
    assert client.get("/api/dashboard", headers=first).json()["counts"][area] == 0
    assert any(row["action"] == "delete" and row["entity_id"] == record_id
               for row in client.get("/api/audit", headers=first).json())
    if area == "documents":
        assert path.exists()
        assert client.get(f"{url}/download", headers=first).status_code == 404


@pytest.mark.parametrize("area,body", LINKED_BODIES)
def test_multiple_document_links_are_scoped_removable_and_protect_files(multiweg, area, body):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    ids = []
    for name in ("Erster Bericht", "Zweiter Bericht"):
        document = client.post("/api/documents", headers=first, params={"name": name},
                               files={"file": (name + ".pdf", b"%PDF-test", "application/pdf")})
        assert document.status_code == 201
        ids.append(document.json()["id"])
    foreign = client.post("/api/documents", headers=second, params={"name": "Fremder Bericht"},
                          files={"file": ("fremd.pdf", b"%PDF-test", "application/pdf")}).json()["id"]
    assert client.post(f"/api/{area}", headers=first, json={**body, "document_ids": [foreign]}).status_code == 400
    for invalid in ([ids[0], ids[0]], [-1]):
        assert client.post(f"/api/{area}", headers=first, json={**body, "document_ids": invalid}).status_code == 422
    created = client.post(f"/api/{area}", headers=first, json={**body, "document_ids": ids})
    assert created.status_code == 201
    assert set(created.json()["document_ids"]) == set(ids)
    record_id = created.json()["id"]
    url = f"/api/{area}/{record_id}"
    assert client.get(f"/api/{area}", headers=first).json()[0]["document_ids"] == ids
    assert client.delete(f"/api/documents/{ids[0]}", headers=first).status_code == 409
    assert client.patch(url, headers=first, json=body).json()["document_ids"] == ids
    assert client.patch(url, headers=first, json={**body, "document_ids": [foreign]}).status_code == 400
    assert client.patch(url, headers=second, json={**body, "document_ids": []}).status_code == 404
    assert client.patch(url, headers=first, json={**body, "document_ids": [ids[1]]}).json()["document_ids"] == [ids[1]]
    assert client.delete(f"/api/documents/{ids[0]}", headers=first).status_code == 204
    assert client.delete(url, headers=first).status_code == 204
    assert client.get(f"/api/documents/{ids[1]}/download", headers=first).status_code == 200
    assert client.delete(f"/api/documents/{ids[1]}", headers=first).status_code == 204


def test_deleting_shared_contractor_requires_all_communities_and_no_offers(multiweg):
    from copy import deepcopy

    client, admin, scopes, communities, board, _ = multiweg
    first = scopes[0]
    created = client.post("/api/contractors", headers=first, json={
        "name": "Gemeinsame Firma", "trades": ["Heizung"], "community_ids": communities,
    })
    contractor_id = created.json()["id"]
    original = client.get("/api/settings", headers=first).json()["permissions"]
    permissions = deepcopy(original)
    permissions["board"]["contractors"]["delete"] = True
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        board_first = {**board, "X-Community-ID": str(communities[0])}
        assert client.delete(f"/api/contractors/{contractor_id}", headers=board_first).status_code == 403
        offer = client.post("/api/offers", headers=scopes[2], json={"subject": "Test", "contractor_id": contractor_id})
        assert offer.status_code == 201
        assert client.delete(f"/api/contractors/{contractor_id}", headers=first).status_code == 409
        assert client.delete(f"/api/offers/{offer.json()['id']}", headers=scopes[2]).status_code == 204
        assert client.delete(f"/api/contractors/{contractor_id}", headers=first).status_code == 204
        for scope in scopes:
            assert client.get("/api/contractors", headers=scope).json() == []
            assert any(row["action"] == "delete" and row["entity"] == "contractor"
                       for row in client.get("/api/audit", headers=scope).json())
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200


@pytest.mark.parametrize("area,record_body", [
    ("items", {"title": "Vorgang", "category": "Test"}),
    ("offers", {"subject": "Angebot", "supplier": "Firma"}),
])
def test_document_links_require_document_access_but_survive_other_edits(multiweg, area, record_body):
    from copy import deepcopy

    client, admin, scopes, communities, board, _ = multiweg
    first = scopes[0]
    document = client.post("/api/documents", headers=first, params={"name": "Bericht"},
                           files={"file": ("bericht.pdf", b"%PDF-test", "application/pdf")}).json()["id"]
    body = {**record_body, "document_ids": [document]}
    record_id = client.post(f"/api/{area}", headers=first, json=body).json()["id"]
    original = client.get("/api/settings", headers=first).json()["permissions"]
    permissions = deepcopy(original)
    permissions["board"]["documents"] = {"view": False, "create": False, "edit": False, "delete": False}
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        board_first = {**board, "X-Community-ID": str(communities[0])}
        assert client.post(f"/api/{area}", headers=board_first, json=body).status_code == 403
        assert client.patch(f"/api/{area}/{record_id}", headers=board_first, json={**body, "document_ids": []}).status_code == 403
        updated = client.patch(f"/api/{area}/{record_id}", headers=board_first, json=record_body)
        assert updated.status_code == 200
        assert updated.json()["document_ids"] == [document]
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200


def test_assignee_choices_are_scoped_active_and_not_the_admin_user_directory(multiweg):
    from copy import deepcopy

    client, admin, scopes, communities, board, board_id = multiweg
    created = {}
    for label, role, ids in (
        ("first", "owner", communities[:1]), ("foreign", "board", communities[2:]),
        ("inactive", "board", communities[:1]), ("global", "admin", []),
    ):
        response = client.post("/api/users", headers=admin, json={
            "name": label, "email": f"{label}-{uuid4().hex}@example.com", "role": role,
            "password": "Assignee-Test-Password-1", "community_ids": ids,
        })
        assert response.status_code == 201
        created[label] = response.json()
    assert client.patch(f"/api/users/{created['inactive']['id']}", headers=admin, json={"active": False}).status_code == 200
    board_first = {**board, "X-Community-ID": str(communities[0])}
    response = client.get("/api/assignees", headers=board_first)
    assert response.status_code == 200
    ids = {row["id"] for row in response.json()}
    assert {board_id, created["first"]["id"], created["global"]["id"]}.issubset(ids)
    assert created["foreign"]["id"] not in ids
    assert created["inactive"]["id"] not in ids
    assert all(set(row) == {"id", "name", "email"} for row in response.json())
    assert client.get("/api/users", headers=board_first).status_code == 403
    assert client.get("/api/assignees", headers={**board, "X-Community-ID": str(communities[2])}).status_code == 403
    assert client.get("/api/assignees").status_code == 401
    original = client.get("/api/settings", headers=admin).json()["permissions"]
    permissions = deepcopy(original)
    for area in ("items", "projects", "warranties", "meetings"):
        permissions["board"][area]["create"] = permissions["board"][area]["edit"] = False
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        assert client.get("/api/assignees", headers=board_first).status_code == 403
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200


def test_dashboard_layout_is_personal_scoped_and_validated(multiweg):
    client, admin, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_first = {**board, "X-Community-ID": str(communities[0])}
    initial = client.get("/api/dashboard/layout", headers=first).json()
    changed = {**initial, "stat_order": list(reversed(initial["stat_order"])),
               "panel_order": list(reversed(initial["panel_order"])), "hidden": ["waste", "documents"],
               "initially_open": ["recent", "contacts"],
               "appointments": {"days": 14, "limit": 3, "calendar_ids": ["shared"]}}
    assert client.put("/api/dashboard/layout", headers=first, json=changed).status_code == 200
    assert client.get("/api/dashboard/layout", headers=first).json() == changed
    assert client.get("/api/dashboard/layout", headers=second).json() == initial
    assert client.get("/api/dashboard/layout", headers=board_first).json() == initial
    assert client.put("/api/dashboard/layout", headers=board_first, json={
        **initial, "hidden": ["recent"], "initially_open": [],
    }).status_code == 200
    assert client.get("/api/dashboard/layout", headers=board_first).json()["initially_open"] == []
    assert client.get("/api/dashboard/layout", headers=first).json() == changed
    assert client.get("/api/dashboard/layout", headers={**board, "X-Community-ID": str(communities[2])}).status_code == 403
    for invalid in ({"stat_order": ["open"]}, {"hidden": ["unknown"]}, {"hidden": ["waste", "waste"]},
                    {"panel_order": ["recent"] * 5}, {"user_id": 999}, {"contact_order": [1, 1]},
                    {"appointments": {"days": 0}}, {"appointments": {"days": 366}},
                    {"appointments": {"limit": 0}}, {"appointments": {"limit": 51}},
                    {"appointments": {"calendar_ids": ["shared", "shared"]}},
                    {"appointments": {"calendar_ids": ["not,a-calendar"]}},
                    {"initially_open": ["unknown"]}, {"initially_open": ["open"]},
                    {"initially_open": ["recent", "recent"]}):
        assert client.put("/api/dashboard/layout", headers=first, json={**initial, **invalid}).status_code == 422
    assert client.get("/api/dashboard/layout").status_code == 401


def test_existing_dashboard_layout_gains_appointments_without_losing_preferences(multiweg):
    from app import main

    client, _, scopes, _, _, _ = multiweg
    headers = scopes[0]
    original = client.get("/api/dashboard/layout", headers=headers).json()
    legacy = {key: value for key, value in original.items() if key not in {"appointments", "initially_open"}}
    legacy["panel_order"] = [panel for panel in reversed(original["panel_order"]) if panel != "appointments"]
    legacy["hidden"] = ["waste"]
    with main.SessionLocal() as db:
        user_id = client.get("/api/auth/me", headers=headers).json()["id"]
        db.add(main.DashboardPreference(user_id=user_id, community_id=int(headers["X-Community-ID"]), layout=legacy))
        db.commit()
    upgraded = client.get("/api/dashboard/layout", headers=headers)
    assert upgraded.status_code == 200
    assert upgraded.json()["panel_order"] == [*legacy["panel_order"], "appointments"]
    assert upgraded.json()["hidden"] == ["waste"]
    assert upgraded.json()["appointments"] == {"days": 30, "limit": 5, "calendar_ids": None}
    assert upgraded.json()["initially_open"] == ["shortcuts", "waste", "appointments"]
    assert client.put("/api/dashboard/layout", headers=headers, json=legacy).json() == upgraded.json()


def test_dashboard_grid_sizes_order_and_legacy_migration(multiweg):
    from app import main

    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    initial = client.get("/api/dashboard/layout", headers=first).json()
    legacy = {key: value for key, value in initial.items() if key not in {"tile_order", "tile_sizes"}}
    legacy["stat_order"] = list(reversed(legacy["stat_order"]))
    legacy["panel_order"] = list(reversed(legacy["panel_order"]))
    legacy["hidden"] = ["contacts"]
    with main.SessionLocal() as db:
        user_id = client.get("/api/auth/me", headers=first).json()["id"]
        db.add(main.DashboardPreference(user_id=user_id, community_id=int(first["X-Community-ID"]), layout=legacy))
        db.commit()
    upgraded = client.get("/api/dashboard/layout", headers=first).json()
    assert upgraded["tile_order"] == legacy["stat_order"] + legacy["panel_order"] + ["item_trend"]
    assert upgraded["hidden"] == ["contacts"] and upgraded["tile_sizes"] == {}
    order = upgraded["tile_order"][:]
    order.insert(0, order.pop(order.index("item_trend")))
    changed = {**upgraded, "tile_order": order, "tile_sizes": {
        "item_trend": {"columns": 12, "min_height": 240},
        "open": {"columns": 4, "min_height": 0},
    }, "hidden": ["contacts", "item_trend"]}
    assert client.put("/api/dashboard/layout", headers=first, json=changed).json() == changed
    assert client.get("/api/dashboard/layout", headers=second).json() == initial
    for invalid in (
        {"tile_order": order[:-1]}, {"tile_order": order[:-1] + [order[0]]},
        {"tile_sizes": {"other": {"columns": 3, "min_height": 0}}},
        {"tile_sizes": {"open": {"columns": 99, "min_height": 0}}},
        {"tile_sizes": {"open": {"columns": 3, "min_height": -1}}},
    ):
        assert client.put("/api/dashboard/layout", headers=first, json={**changed, **invalid}).status_code == 422
    older_client = {key: value for key, value in changed.items() if key not in {"tile_order", "tile_sizes"}}
    older_saved = client.put("/api/dashboard/layout", headers=first, json=older_client).json()
    assert older_saved["tile_sizes"] == changed["tile_sizes"]
    assert older_saved["tile_order"] == changed["tile_order"]


def test_dashboard_creation_trend_uses_scoped_dates_and_permissions(multiweg):
    from copy import deepcopy
    from datetime import datetime, timedelta, timezone

    client, admin, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    today = datetime.now(timezone.utc).date()
    monday = today - timedelta(days=today.weekday())
    for headers, day in ((first, today), (first, monday - timedelta(days=1)),
                         (first, monday - timedelta(weeks=8)), (first, today + timedelta(days=1)),
                         (second, today)):
        response = client.post("/api/items", headers=headers, json={
            "title": "Verlauf", "category": "Wartung", "creation_date": day.isoformat(),
        })
        assert response.status_code == 201, response.text
    trend = client.get("/api/dashboard", headers=first).json()["item_creation_trend"]
    assert len(trend) == 8
    assert trend[-1] == {"week_start": monday.isoformat(), "count": 1}
    assert trend[-2] == {"week_start": (monday - timedelta(weeks=1)).isoformat(), "count": 1}
    assert sum(entry["count"] for entry in trend) == 2
    assert sum(entry["count"] for entry in client.get("/api/dashboard", headers=second).json()["item_creation_trend"]) == 1
    original = client.get("/api/settings", headers=admin).json()["permissions"]
    changed = deepcopy(original)
    changed["board"]["items"] = {"view": False, "create": False, "edit": False, "delete": False}
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": changed}).status_code == 200
        board_scope = {**board, "X-Community-ID": str(communities[0])}
        assert "item_creation_trend" not in client.get("/api/dashboard", headers=board_scope).json()
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200


def test_offer_dates_validation_and_open_inspections(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first = scopes[0]
    body = {"supplier": "Firma", "subject": "Dach", "offer_date": "2026-10-25", "binding_until": "2026-11-25"}
    created = client.post("/api/offers", headers=first, json=body)
    assert created.status_code == 201
    assert created.json()["offer_date"] == body["offer_date"]
    assert created.json()["binding_until"] == body["binding_until"]
    url = f"/api/offers/{created.json()['id']}"
    assert client.patch(url, headers=first, json={**body, "binding_until": "2026-10-24"}).status_code == 422
    assert client.post("/api/offers", headers=first, json={**body, "offer_date": "2026-02-30"}).status_code == 422
    assert client.patch(url, headers=first, json={**body, "offer_date": "", "binding_until": ""}).status_code == 200
    result = client.post("/api/inspections", headers=first, json={
        "object_name": "Aufzug", "inspection_type": "Wartung", "due_date": "2026-11-01", "status": "Offen",
    })
    assert result.status_code == 201 and result.json()["status"] == "Offen"


def test_creating_offer_also_creates_open_offer_follow_up(multiweg):
    client, _, scopes, _, _, _ = multiweg
    response = client.post("/api/offers", headers=scopes[0], json={
        "supplier": "Beispiel GmbH", "subject": "Fassadenprüfung", "amount": 12345,
    })
    assert response.status_code == 201
    follow_up = next(item for item in client.get("/api/items?filter=open", headers=scopes[0]).json()
                     if item["title"] == "Angebot prüfen: Fassadenprüfung")
    assert follow_up["status"] == "Offen"
    assert follow_up["category"] == "Angebote"
    assert "Beispiel GmbH" in follow_up["description"]


def test_community_order_is_configurable_and_applies_to_users(multiweg):
    client, admin, _, communities, board, _ = multiweg
    previous = [community["id"] for community in client.get("/api/communities", headers=admin).json()]
    changed = list(reversed(previous))
    saved = client.put("/api/settings/community-order", headers=admin, json={"community_ids": changed})
    assert saved.status_code == 200
    assert [community["id"] for community in client.get("/api/communities", headers=admin).json()] == changed
    assert [community["id"] for community in client.get("/api/communities", headers=board).json()] == [
        community_id for community_id in changed if community_id in communities[:2]
    ]
    assert client.put("/api/settings/community-order", headers=admin, json={"community_ids": changed[:-1]}).status_code == 400
    assert client.put("/api/settings/community-order", headers=admin, json={"community_ids": previous}).status_code == 200


def test_management_assignee_uses_current_community_contact(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    details = client.get("/api/settings", headers=first).json()["community"]
    details.pop("id")
    details.update(management_name="Verwaltung A", management_email="verwaltung-a@example.com")
    assert client.put("/api/settings/community", headers=first, json=details).status_code == 200
    choices = client.get("/api/assignees", headers=first).json()
    assert next(row for row in choices if row["id"] == 0) == {
        "id": 0, "name": "Verwaltung", "email": "verwaltung-a@example.com",
    }
    assert not any(row["email"] == "verwaltung-a@example.com" for row in client.get("/api/assignees", headers=second).json())
    assert client.post("/api/items", headers=first, json={
        "title": "Verwaltungsaufgabe", "category": "Test", "assignee": "Verwaltung",
    }).json()["assignee"] == "Verwaltung"


def test_projects_tasks_milestones_deadlines_and_permissions(multiweg):
    from copy import deepcopy

    client, admin, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_first = {**board, "X-Community-ID": str(communities[0])}
    body = {
        "title": "Fassadensanierung", "assignee": "Frau Muster", "status": "In Umsetzung",
        "start_date": "2026-01-01", "end_date": "2027-06-01",
        "tasks": [
            {"id": "task-1", "title": "Angebote einholen", "due_date": "2026-01-10", "assignee": "Herr Beispiel"},
            {"id": "task-2", "title": "Erledigt", "due_date": "2026-01-05", "done": True},
        ],
        "milestones": [{"id": "milestone-1", "title": "Baubeginn", "due_date": "2027-01-01"}],
    }
    created = client.post("/api/projects", headers=board_first, json=body)
    assert created.status_code == 201
    project = created.json()
    url = f"/api/projects/{project['id']}"
    assert project["tasks"][0]["done"] is False
    assert client.get("/api/projects", headers=second).json() == []
    assert client.patch(url, headers=second, json=body).status_code == 404
    assert client.delete(url, headers=second).status_code == 404
    dashboard = client.get("/api/dashboard", headers=first).json()
    assert dashboard["counts"]["projects"] == dashboard["active_projects"] == 1
    assert [entry["title"] for entry in dashboard["project_deadlines"]] == ["Angebote einholen", "Baubeginn"]
    assert client.get("/api/dashboard", headers=second).json()["project_deadlines"] == []
    changed = deepcopy(body)
    changed["tasks"][0]["done"] = True
    assert client.patch(url, headers=board_first, json=changed).status_code == 200
    assert [entry["kind"] for entry in client.get("/api/dashboard", headers=first).json()["project_deadlines"]] == ["Meilenstein"]
    for invalid in (
        {**body, "end_date": "2025-01-01"},
        {**body, "title": " "},
        {**body, "tasks": [{"id": "milestone-1", "title": "Doppelt"}]},
        {**body, "tasks": [{"id": "t", "title": "Fehler", "due_date": "unbekannt"}]},
    ):
        assert client.patch(url, headers=first, json=invalid).status_code == 422
    original = client.get("/api/settings", headers=first).json()["permissions"]
    permissions = deepcopy(original)
    permissions["board"]["projects"] = {"view": False, "create": False, "edit": False, "delete": False}
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        for method, path in (("get", "/api/projects"), ("patch", url), ("delete", url), ("post", "/api/projects")):
            options = {"json": body} if method in {"post", "patch"} else {}
            assert getattr(client, method)(path, headers=board_first, **options).status_code == 403
        hidden = client.get("/api/dashboard", headers=board_first).json()
        assert hidden["active_projects"] == 0
        assert hidden["project_deadlines"] == []
        assert "projects" not in hidden["counts"]
        assert not any(entry["entity"] == "project" for entry in client.get("/api/audit", headers=board_first).json())
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200
    assert client.patch(url, headers=first, json={**body, "status": "Abgeschlossen"}).status_code == 200
    finished = client.get("/api/dashboard", headers=first).json()
    assert finished["active_projects"] == 0
    assert finished["project_deadlines"] == []
    assert client.delete(url, headers=board_first).status_code == 403
    assert client.delete(url, headers=first).status_code == 204
    assert client.get("/api/projects", headers=first).json() == []
    assert any(entry["entity"] == "project" and entry["action"] == "delete"
               for entry in client.get("/api/audit", headers=first).json())


def test_project_can_assign_execution_and_section_companies(multiweg):
    client, _, scopes, communities, _, _ = multiweg
    headers = scopes[0]
    created_company = client.post("/api/contractors", headers=headers, json={
        "name": "Projektbau GmbH", "trades": ["Heizung"], "community_ids": [communities[0]],
    })
    assert created_company.status_code == 201
    contractor_id = created_company.json()["id"]
    body = {
        "title": "Heizungssanierung",
        "implementing_contractor_id": contractor_id,
        "contractor_contact_name": "Frau Beispiel", "contractor_contact_phone": "+49 89 1234567",
        "tasks": [{"id": "planung", "title": "Planung", "contractor_id": contractor_id}],
    }
    response = client.post("/api/projects", headers=headers, json=body)
    assert response.status_code == 201
    assert response.json()["implementing_contractor_id"] == contractor_id
    assert response.json()["contractor_contact_name"] == "Frau Beispiel"
    assert response.json()["contractor_contact_phone"] == "+49 89 1234567"
    assert response.json()["tasks"][0]["contractor_id"] == contractor_id
    assert client.delete(f"/api/contractors/{contractor_id}", headers=headers).status_code == 409
    assert client.patch(f"/api/projects/{response.json()['id']}", headers=headers, json={
        **body, "implementing_contractor_id": None, "tasks": [{"id": "planung", "title": "Planung"}],
    }).status_code == 200
    assert client.delete(f"/api/contractors/{contractor_id}", headers=headers).status_code == 204


def test_waste_calendar_configuration_is_scoped_and_errors_are_explicit(multiweg, monkeypatch):
    from app import main
    from app.calendar_feed import CalendarFeedError

    client, _, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    body = {"name": "WEG mit Abholkalender", "waste_calendar_url": "https://abfall.example.com/termine.ics"}
    board_first = {**board, "X-Community-ID": str(communities[0])}
    assert client.get("/api/waste-calendar", headers=first).json() == {"configured": False, "events": []}
    assert client.put("/api/settings/community", headers=board_first, json=body).status_code == 403
    assert client.put("/api/settings/community", headers=first, json=body).status_code == 200
    calls = []
    events = [{"date": "2026-10-26", "title": "Restmuell", "location": ""}]

    def calendar(url, today, end):
        calls.append(url)
        return events

    monkeypatch.setattr(main, "calendar_events", calendar)
    assert client.get("/api/waste-calendar", headers=first).json() == {"configured": True, "events": events}
    assert calls == [body["waste_calendar_url"]]
    assert client.get("/api/waste-calendar", headers=second).json() == {"configured": False, "events": []}
    for url in ("http://example.com/abfall.ics", "file:///etc/passwd", "https://user:secret@example.com/test", "https://example.com:8443/ics"):
        assert client.put("/api/settings/community", headers=first, json={**body, "waste_calendar_url": url}).status_code == 422

    def broken(url, today, end):
        raise CalendarFeedError("Anbieter nicht erreichbar")

    monkeypatch.setattr(main, "calendar_events", broken)
    response = client.get("/api/waste-calendar", headers=first)
    assert response.status_code == 502
    assert response.json()["detail"] == "Anbieter nicht erreichbar"
    assert client.put("/api/settings/community", headers=first, json={**body, "waste_calendar_url": ""}).status_code == 200
    assert client.get("/api/waste-calendar", headers=first).json()["configured"] is False


def test_waste_calendar_display_settings_are_scoped_and_limit_each_type(multiweg, monkeypatch):
    from app import main

    client, admin, scopes, communities, board, _ = multiweg
    first, second, _ = scopes
    board_first = {**board, "X-Community-ID": str(communities[0])}
    assert client.put("/api/settings/community", headers=first, json={
        "name": client.get("/api/settings", headers=first).json()["community"]["name"],
        "waste_calendar_url": "https://example.com/abfall.ics",
    }).status_code == 200
    events = [{"date": f"2026-11-{day:02d}", "title": title, "location": "Hof"}
              for day in range(1, 5) for title in ("Papier", "Bio")]
    monkeypatch.setattr(main, "calendar_events", lambda *args: events)
    options = {"title": "Abholung", "description": "Tonnen bereitstellen", "occurrences": 3,
               "display": "icon", "show_location": False, "type_visibility_days": 30,
               "show_types_without_pickup": True, "type_styles": []}
    result = client.put("/api/settings/waste-calendar", headers=board_first, json=options)
    assert result.status_code == 200
    assert result.json()["community"]["waste_calendar"] == {
        **options, "next_year_url": "", "next_year_start_days": 184,
    }
    assert client.get("/api/settings", headers=second).json()["community"]["waste_calendar"]["occurrences"] == 2
    selected = client.get("/api/waste-calendar", headers=first).json()["events"]
    assert len(selected) == 6
    assert sum(event["title"] == "Papier" for event in selected) == 3
    assert sum(event["title"] == "Bio" for event in selected) == 3
    for invalid in ({"occurrences": 0}, {"occurrences": 11}, {"occurrences": True}, {"display": "invalid"}, {"title": " "}):
        assert client.put("/api/settings/waste-calendar", headers=first, json={**options, **invalid}).status_code == 422
    viewer = client.post("/api/users", headers=admin, json={
        "name": "Leser", "email": f"waste-{uuid4().hex}@example.com", "password": "Waste-Test-Password-1",
        "role": "viewer", "community_ids": communities[:1],
    })
    assert viewer.status_code == 201
    login = client.post("/api/auth/login", json={"email": viewer.json()["email"], "password": "Waste-Test-Password-1"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Community-ID": str(communities[0])}
    assert client.put("/api/settings/waste-calendar", headers=headers, json=options).status_code == 403


def test_waste_calendar_filters_inactive_types_and_validates_type_styles(multiweg, monkeypatch):
    from datetime import date, timedelta
    from app import main

    client, _, scopes, communities, board, _ = multiweg
    headers = {**scopes[0], "X-Community-ID": str(communities[0])}
    assert client.put("/api/settings/community", headers=headers, json={
        "name": client.get("/api/settings", headers=headers).json()["community"]["name"],
        "waste_calendar_url": "https://example.com/abfall.ics",
    }).status_code == 200
    today = date.today()
    events = [
        {"date": (today + timedelta(days=2)).isoformat(), "title": "Papier", "location": ""},
        {"date": (today + timedelta(days=35)).isoformat(), "title": "Bio", "location": ""},
        {"date": (today + timedelta(days=40)).isoformat(), "title": "Restabfall", "location": ""},
    ]
    monkeypatch.setattr(main, "calendar_events", lambda *args: events)
    options = {
        "title": "Abholung", "description": "", "occurrences": 10, "display": "icon-text",
        "show_location": True, "type_visibility_days": 7, "show_types_without_pickup": False,
        "type_styles": [{"name": "Papier", "icon": "Package", "color": "#336699"}],
    }
    saved = client.put("/api/settings/waste-calendar", headers={**board, "X-Community-ID": headers["X-Community-ID"]}, json=options)
    assert saved.status_code == 200
    assert saved.json()["community"]["waste_calendar"] == {
        **options, "next_year_url": "", "next_year_start_days": 184,
    }
    selected = client.get("/api/waste-calendar", headers=headers).json()["events"]
    assert [event["title"] for event in selected] == ["Papier"]

    options["show_types_without_pickup"] = True
    assert client.put("/api/settings/waste-calendar", headers={**board, "X-Community-ID": headers["X-Community-ID"]}, json=options).status_code == 200
    assert len(client.get("/api/waste-calendar", headers=headers).json()["events"]) == 3
    for invalid in (
        {"type_visibility_days": 0},
        {"type_visibility_days": 61},
        {"type_styles": [{"name": "Papier", "icon": "Unknown", "color": "#336699"}]},
        {"type_styles": [{"name": "Papier", "icon": "Package", "color": "blue"}]},
        {"type_styles": [{"name": "Papier", "icon": "Package", "color": "#336699"},
                         {"name": " papier ", "icon": "Leaf", "color": "#336699"}]},
    ):
        assert client.put("/api/settings/waste-calendar", headers={**board, "X-Community-ID": headers["X-Community-ID"]},
                          json={**options, **invalid}).status_code == 422


def test_waste_calendar_next_year_threshold_merge_and_fallback(multiweg, monkeypatch):
    from datetime import date
    from app import main
    from app import calendar_feed
    from app.calendar_feed import CalendarFeedError

    client, _, scopes, communities, board, _ = multiweg
    headers = scopes[0]
    board_headers = {**board, "X-Community-ID": str(communities[0])}
    primary = "https://example.com/current.ics"
    template = "https://example.com/{year}.ics"
    assert client.put("/api/settings/community", headers=headers, json={
        "name": "Abfalltest", "waste_calendar_url": primary,
    }).status_code == 200
    options = {
        "next_year_url": template, "next_year_start_days": 184, "occurrences": 10,
    }
    assert client.put("/api/settings/waste-calendar", headers=board_headers, json=options).status_code == 200
    assert client.get("/api/settings", headers=headers).json()["community"]["waste_calendar"]["next_year_url"] == template
    for invalid in (
        {"next_year_url": "http://example.com/{year}.ics"},
        {"next_year_url": "https://example.com/{other}.ics"},
        {"next_year_url": "https://user:pass@example.com/{year}.ics"},
        {"next_year_start_days": 0}, {"next_year_start_days": 367},
    ):
        assert client.put("/api/settings/waste-calendar", headers=board_headers, json={**options, **invalid}).status_code == 422

    class Clock(date):
        current = date(2026, 6, 30)

        @classmethod
        def today(cls):
            return cls.current

    monkeypatch.setattr(main, "date", Clock)
    calls = []
    duplicate = {"date": "2027-01-05", "title": "Papier", "location": "Hof"}

    def calendar(url, start, end):
        calls.append((url, start, end))
        if url == primary:
            return [{"date": "2026-07-10", "title": "Bio", "location": ""}, duplicate]
        return [duplicate, {"date": "2027-12-30", "title": "Bio", "location": ""}]

    monkeypatch.setattr(main, "calendar_events", calendar)
    client.get("/api/waste-calendar", headers=headers)
    assert calls == [(primary, date(2026, 6, 30), date(2026, 8, 29))]
    calls.clear()
    Clock.current = date(2026, 7, 1)
    response = client.get("/api/waste-calendar", headers=headers)
    assert calls == [(primary, date(2026, 7, 1), date(2028, 1, 1)),
                     ("https://example.com/2027.ics", date(2027, 1, 1), date(2028, 1, 1))]
    assert [event["date"] for event in response.json()["events"]] == ["2026-07-10", "2027-01-05", "2027-12-30"]

    content = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:yearly
DTSTART;VALUE=DATE:20271230
SUMMARY:Bio
END:VEVENT
END:VCALENDAR
"""
    calendar_feed._cache.clear()
    monkeypatch.setattr(calendar_feed, "download_calendar", lambda url: content)
    monkeypatch.setattr(main, "calendar_events", calendar_feed.calendar_events)
    assert client.get("/api/waste-calendar", headers=headers).json()["events"] == [
        {"date": "2027-12-30", "title": "Bio", "location": ""},
    ]

    def unavailable(url, start, end):
        if url != primary:
            raise CalendarFeedError("Noch nicht verfügbar")
        return [duplicate]

    monkeypatch.setattr(main, "calendar_events", unavailable)
    assert client.get("/api/waste-calendar", headers=headers).json() == {
        "configured": True, "events": [duplicate], "next_year_unavailable": True,
    }
    calls.clear()
    monkeypatch.setattr(main, "calendar_events", calendar)
    Clock.current = date(2027, 7, 1)
    client.get("/api/waste-calendar", headers=headers)
    assert calls[1][0] == "https://example.com/2028.ics"


def test_waste_calendar_primary_year_template_and_settings_permissions(multiweg, monkeypatch):
    from datetime import date
    from app import main
    from app.calendar_feed import CalendarFeedError

    client, _, scopes, communities, board, _ = multiweg
    admin = scopes[0]
    board_headers = {**board, "X-Community-ID": str(communities[0])}
    template = "https://example.com/{year}/abfall-{year}.ics"
    assert client.put("/api/settings/community", headers=admin, json={
        "name": "Abfalltest", "waste_calendar_url": "https://example.com/current.ics",
        "waste_calendar": {"next_year_url": "https://example.com/next.ics"},
    }).status_code == 200
    assert client.put("/api/settings/waste-calendar", headers=board_headers, json={
        "next_year_url": "https://example.com/next.ics",
    }).json()["community"]["waste_calendar_url"] == "https://example.com/current.ics"
    assert client.put("/api/settings/waste-calendar", headers=admin, json={
        "waste_calendar_url": template, "next_year_url": "https://example.com/next.ics",
        "next_year_start_days": 10, "occurrences": 10,
    }).json()["community"]["waste_calendar"]["next_year_url"] == ""
    assert client.get("/api/settings", headers=admin).json()["community"]["waste_calendar_url"] == template
    assert client.put("/api/settings/waste-calendar", headers=board_headers, json={
        "waste_calendar_url": "https://example.com/other.ics",
    }).status_code == 403
    for url in ("https://example.com/{other}.ics", "https://example.com/{year", "http://example.com/{year}",
                "https://user:pass@example.com/{year}", "https://example.com:8443/{year}"):
        assert client.put("/api/settings/waste-calendar", headers=admin, json={"waste_calendar_url": url}).status_code == 422
        assert client.put("/api/settings/community", headers=admin, json={"name": "Test", "waste_calendar_url": url}).status_code == 422

    class Clock(date):
        current = date(2026, 8, 1)

        @classmethod
        def today(cls):
            return cls.current

    monkeypatch.setattr(main, "date", Clock)
    calls = []

    def calendar(url, start, end):
        calls.append((url, start, end))
        if "2027" in url:
            return [{"date": "2027-01-05", "title": "Papier", "location": ""}]
        return [{"date": "2026-12-20", "title": "Bio", "location": ""}]

    monkeypatch.setattr(main, "calendar_events", calendar)
    client.get("/api/waste-calendar", headers=admin)
    assert calls == [("https://example.com/2026/abfall-2026.ics", date(2026, 8, 1), date(2026, 9, 30))]
    calls.clear()
    Clock.current = date(2026, 12, 1)
    response = client.get("/api/waste-calendar", headers=admin)
    assert calls == [
        ("https://example.com/2026/abfall-2026.ics", date(2026, 12, 1), date(2027, 1, 30)),
        ("https://example.com/2027/abfall-2027.ics", date(2027, 1, 1), date(2027, 1, 30)),
    ]
    assert len(response.json()["events"]) == 2
    Clock.current = date(2026, 12, 25)
    calls.clear()
    client.get("/api/waste-calendar", headers=admin)
    assert calls[1][2] == date(2028, 1, 1)

    def unavailable(url, start, end):
        if "2027" in url:
            raise CalendarFeedError("Noch nicht verfügbar")
        return [{"date": "2026-12-30", "title": "Bio", "location": ""}]

    monkeypatch.setattr(main, "calendar_events", unavailable)
    assert client.get("/api/waste-calendar", headers=admin).json() == {
        "configured": True, "events": [{"date": "2026-12-30", "title": "Bio", "location": ""}],
        "next_year_unavailable": True,
    }
    Clock.current = date(2027, 1, 1)
    calls.clear()
    monkeypatch.setattr(main, "calendar_events", calendar)
    client.get("/api/waste-calendar", headers=admin)
    assert calls[0][0] == "https://example.com/2027/abfall-2027.ics"
