from copy import deepcopy
from io import BytesIO
import json
import zipfile

import pytest

from app import unit_management as dav, vcard
from test_unit_management import configure_carddav, multiweg

FULL_CARD = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:synology-contact\r\n"
    "FN:Erika Beispiel\r\nN:Beispiel;Erika;;Dr.;\r\n"
    "ORG:Beispiel GmbH;Entwicklung\r\n"
    "item1.EMAIL;TYPE=HOME;PREF=1:erika@example.test\r\n"
    "item1.X-ABLabel:Privat\r\nEMAIL;TYPE=WORK:work@example.test\r\n"
    "TEL;TYPE=CELL:+49 123\r\nTEL;TYPE=WORK,VOICE:+49 456\r\n"
    "ADR;TYPE=HOME:;;Teststraße 1;Berlin;;10115;Deutschland\r\n"
    "ADR;TYPE=WORK:;;Andere Straße 2;Hamburg;;20095;Deutschland\r\n"
    "BDAY:1980-01-02\r\nNOTE:Zeile 1\\nZeile 2\\, mit Komma\r\n"
    "PHOTO;ENCODING=b;TYPE=PNG:aGVsbG8=\r\n"
    'custom.X-SYNO-PROPERTY;LABEL="https://example.test/a;b";X-EXTRA=^n:beliebig\\;Wert\r\n'
    "END:VCARD\r\n"
)


class Server:
    def __init__(self):
        self.entries = {}
        self.writes = []
        self.fail_uid = None
        self.revision = 1

    def add(self, text, href=None):
        uid = vcard.first(text, "UID")
        self.revision += 1
        entry = {
            "vcard": text, "card": dav.parse_vcard(text), "etag": f'"{self.revision}"',
            "href": href or f"https://carddav.example.test/owners/{uid}.vcf",
        }
        self.entries[uid] = entry
        return entry

    def read(self, _config, _url):
        return deepcopy({uid: entry for uid, entry in self.entries.items() if entry["href"].startswith(_url)})

    def request(self, _config, href, method, content=b"", headers=None):
        entry = next((entry for entry in self.entries.values() if entry["href"] == href), None)
        if method == "GET":
            if not entry:
                raise ValueError("CardDAV-Anbieter antwortet mit HTTP 404.")
            return entry["vcard"].encode(), {"ETag": entry["etag"]}
        if entry and (headers or {}).get("If-Match") != entry["etag"]:
            raise ValueError("CardDAV-Anbieter antwortet mit HTTP 412.")
        if not entry and (headers or {}).get("If-None-Match") != "*":
            raise ValueError("CardDAV-Anbieter antwortet mit HTTP 412.")
        if method == "PUT":
            text = content.decode()
            if vcard.first(text, "UID") == self.fail_uid:
                raise ValueError("CardDAV-Anbieter antwortet mit HTTP 503.")
            saved = self.add(text, href)
            self.writes.append((method, text))
            return b"", {"ETag": saved["etag"]}
        assert method == "DELETE"
        del self.entries[vcard.first(entry["vcard"], "UID")]
        self.writes.append((method, entry["vcard"]))
        return b"", {}


@pytest.fixture
def server(monkeypatch):
    result = Server()
    monkeypatch.setattr(dav, "_read_book", result.read)
    monkeypatch.setattr(dav, "_dav_request", result.request)
    return result


def contacts(client, scope, kind="owners"):
    response = client.get(f"/api/contacts?kind={kind}", headers=scope)
    assert response.status_code == 200, response.text
    return response.json()


def sync(client, scope, kind="owners"):
    response = client.post(f"/api/carddav/sync/{kind}", headers=scope)
    assert response.status_code == 200, response.text
    return response.json()


def edit(client, scope, contact, text):
    response = client.put(f"/api/contacts/{contact['id']}", headers=scope, json={
        "kind": contact["kind"], "vcard": text,
        "unit_id": contact["unit_id"], "contractor_id": contact["contractor_id"],
        "expected_updated_at": contact["updated_at"],
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_contact_assignment_to_multiple_units_tracks_edits_and_exports_once(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope, foreign, _ = scopes
    configure_carddav(client, scope, monkeypatch)
    created = client.post("/api/contacts", headers=scope, json={"kind": "owners", "vcard": FULL_CARD})
    assert created.status_code == 201, created.text
    contact = created.json()
    units = []
    for number in ("A-01", "A-02"):
        response = client.post("/api/units", headers=scope, json={"number": number, "owner_contact_id": contact["id"]})
        assert response.status_code == 201, response.text
        assert response.json()["owner_name"] == "Erika Beispiel"
        assert "Teststraße 1" in response.json()["owner_address"]
        units.append(response.json())
    assert client.post("/api/units", headers=foreign, json={"number": "B-01", "owner_contact_id": contact["id"]}).status_code == 404
    assert client.post("/api/units", headers=scope, json={"number": "Bad", "tenant_contact_id": contact["id"]}).status_code == 422
    edited = edit(client, scope, contact, vcard.set_first(FULL_CARD, "FN", "Neuer Eigentümer"))
    assert all(row["owner_name"] == "Neuer Eigentümer" for row in client.get("/api/units", headers=scope).json())
    result = sync(client, scope)
    assert result["exported"] == 0
    assert len(server.entries) == 1
    assert len(contacts(client, scope)) == 1
    cleared = client.patch(f"/api/units/{units[0]['id']}", headers=scope, json={"number": "A-01", "owner_contact_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["owner_name"] == ""
    assert sync(client, scope)["exported"] == 0
    saved_contact = contacts(client, scope)[0]
    edit(client, scope, saved_contact, vcard.set_first(edited["vcard"], "FN", "Letzter Stand"))
    rows = client.get("/api/units", headers=scope).json()
    assert rows[0]["owner_name"] == ""
    assert rows[1]["owner_name"] == "Letzter Stand"

def test_multiple_contacts_per_unit_preserve_links_and_clean_up_deletions(multiweg, monkeypatch, server):
    from app import main

    client, _, scopes, _, _, _ = multiweg
    scope, foreign, _ = scopes
    configure_carddav(client, scope, monkeypatch)
    assigned = {}
    for kind in ("owners", "tenants"):
        assigned[kind] = []
        for index in range(2):
            text = vcard.set_first(vcard.set_first(FULL_CARD, "UID", f"{kind}-{index}"), "FN", f"{kind} {index}")
            response = client.post("/api/contacts", headers=scope, json={"kind": kind, "vcard": text})
            assert response.status_code == 201, response.text
            assigned[kind].append(response.json())
    owners = [row["id"] for row in assigned["owners"]]
    tenants = [row["id"] for row in assigned["tenants"]]
    body = {"number": "Plural", "rented": True, "owner_contact_ids": owners, "tenant_contact_ids": tenants}
    created = client.post("/api/units", headers=scope, json=body)
    assert created.status_code == 201, created.text
    unit = created.json()
    endpoint = f"/api/units/{unit['id']}"
    assert unit["owner_contact_ids"] == owners
    assert unit["tenant_contact_ids"] == tenants
    assert unit["owner_contact_id"] == owners[0]
    assert unit["tenant_contact_id"] == tenants[0]
    edit(client, scope, assigned["owners"][1], vcard.set_first(assigned["owners"][1]["vcard"], "FN", "Zweiter Eigentümer geändert"))
    assert client.get("/api/units", headers=scope).json()[0]["updated_at"] != unit["updated_at"]
    assert sync(client, scope)["exported"] == 0
    assert sync(client, scope, "tenants")["exported"] == 0
    assert len(server.entries) == 4
    assert sync(client, scope)["exported"] == 0
    off = client.patch(endpoint, headers=scope, json={"number": "Plural", "rented": False})
    assert off.status_code == 200, off.text
    assert off.json()["tenant_contact_ids"] == tenants
    csv = "Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen;Lage;Vermietet\r\nPlural;78;16,3/1000;K;Notiz;EG;ja\r\n"
    assert client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", csv.encode(), "text/csv")}).status_code == 200
    unchanged = client.get("/api/units", headers=scope).json()
    assert unchanged[0]["owner_contact_ids"] == owners
    assert unchanged[0]["tenant_contact_ids"] == tenants
    for invalid in ([owners[0], owners[0]], [owners[0], tenants[0]], [owners[0], 99999999], [0]):
        assert client.patch(endpoint, headers=scope, json={**body, "owner_contact_ids": invalid}).status_code in (404, 422)
        assert client.get("/api/units", headers=scope).json() == unchanged
    assert client.post("/api/units", headers=foreign, json=body).status_code == 404
    for prefix, kind, order in (("owner", "owners", (0, 1)), ("tenant", "tenants", (1, 0))):
        remaining = (owners if kind == "owners" else tenants).copy()
        for index in order:
            contact = next(row for row in contacts(client, scope, kind) if row["id"] == assigned[kind][index]["id"])
            assert client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
                "confirm": True, "expected_updated_at": contact["updated_at"],
            }).status_code == 200
            unit = client.get("/api/units", headers=scope).json()[0]
            remaining.remove(contact["id"])
            assert unit[f"{prefix}_contact_ids"] == remaining
            assert unit[f"{prefix}_contact_id"] == (remaining[0] if remaining else None)
            assert unit[f"{prefix}_name"] == (next(row["name"] for row in contacts(client, scope, kind) if row["id"] == remaining[0]) if remaining else "")
            assert sync(client, scope, kind)["deleted"] == 0
    assert server.entries == {}
    with main.SessionLocal() as db:
        record = db.get(main.CommunityUnit, unit["id"])
        assert record.owner_contact_ids == []
        assert record.tenant_contact_ids == []


def test_startup_backfills_single_assignments_without_replacing_multiple_contacts(multiweg):
    from app import main

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    owners = []
    for index in range(2):
        response = client.post("/api/contacts", headers=scope, json={
            "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "UID", f"migration-{index}"),
        })
        assert response.status_code == 201, response.text
        owners.append(response.json()["id"])
    legacy = client.post("/api/units", headers=scope, json={"number": "Legacy", "owner_contact_id": owners[0]}).json()
    assert client.post("/api/units", headers=scope, json={"number": "Plural", "owner_contact_ids": owners}).status_code == 201
    with main.SessionLocal() as db:
        db.get(main.CommunityUnit, legacy["id"]).owner_contact_ids = []
        db.commit()
    main.seed_database()
    main.seed_database()
    rows = {row["number"]: row for row in client.get("/api/units", headers=scope).json()}
    assert rows["Legacy"]["owner_contact_ids"] == [owners[0]]
    assert rows["Plural"]["owner_contact_ids"] == owners


@pytest.mark.parametrize("version", ["3.0", "4.0"])
def test_full_cards_roundtrip_without_losing_properties_parameters_or_unicode(version):
    original = FULL_CARD.replace("VERSION:3.0", f"VERSION:{version}")
    original = vcard.set_first(original, "NOTE", "ä漢字 " * 80 + "\nSemikolon; Komma, und \\")
    encoded = vcard.serialize(vcard.properties(original))
    assert vcard.properties(encoded) == vcard.properties(original)
    assert vcard.fingerprint(encoded) == vcard.fingerprint(original)
    assert all(len(line.encode()) <= 75 for line in encoded.split("\r\n"))
    fields = vcard.properties(encoded)
    assert sum(field["name"] == "EMAIL" for field in fields) == 2
    assert sum(field["name"] == "ADR" for field in fields) == 2
    assert any(field["name"] == "X-SYNO-PROPERTY" and field["group"] == "custom" for field in fields)


def test_import_edit_and_export_preserves_entire_server_card(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    assert sync(client, scope)["imported"] == 1
    contact = contacts(client, scope)[0]
    assert vcard.properties(contact["vcard"]) == vcard.properties(FULL_CARD)
    edited = edit(client, scope, contact, vcard.set_first(contact["vcard"], "FN", "Neuer Name"))
    assert not edited["pending"]
    assert edited["transfer"]["status"] == "synced"
    assert sync(client, scope)["exported"] == 0
    exported = server.entries[contact["uid"]]["vcard"]
    for name in ("PHOTO", "ADR", "EMAIL", "TEL", "X-SYNO-PROPERTY", "N", "BDAY"):
        assert [field for field in vcard.properties(exported) if field["name"] == name] == [
            field for field in vcard.properties(FULL_CARD) if field["name"] == name
        ]
    assert sync(client, scope)["unchanged"] == 1
    assert len(server.writes) == 1


def test_conflicts_require_explicit_resolution_and_use_latest_etag(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    sync(client, scope)
    contact = contacts(client, scope)[0]
    server.add(vcard.set_first(FULL_CARD, "FN", "Server Name"))
    edited = edit(client, scope, contact, vcard.set_first(contact["vcard"], "NOTE", "Lokale Notiz"))
    assert edited["transfer"]["status"] == "conflict"
    assert sync(client, scope)["conflicts"] == 1
    assert server.writes == []
    conflicted = contacts(client, scope)[0]
    assert "Server Name" in conflicted["conflict_vcard"]
    merged = vcard.set_first(conflicted["vcard"], "FN", "Server Name")
    resolved = client.post(f"/api/contacts/{contact['id']}/resolve", headers=scope, json={
        "choice": "merge", "vcard": merged, "expected_updated_at": conflicted["updated_at"],
    })
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["transfer"]["status"] == "synced"
    assert sync(client, scope)["exported"] == 0
    assert vcard.first(server.entries[contact["uid"]]["vcard"], "NOTE") == "Lokale Notiz"


def test_local_and_remote_deletions_require_confirmation(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    sync(client, scope)
    contact = contacts(client, scope)[0]
    assert client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
        "expected_updated_at": contact["updated_at"],
    }).status_code == 422
    response = client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
        "confirm": True, "expected_updated_at": contact["updated_at"],
    })
    assert response.status_code == 200
    assert response.json()["transfer"]["status"] == "synced"
    assert sync(client, scope)["deleted"] == 0
    assert server.entries == {}
    assert contacts(client, scope) == []

    second = vcard.set_first(FULL_CARD, "UID", "second-contact")
    server.add(second)
    sync(client, scope)
    contact = contacts(client, scope)[0]
    server.entries.clear()
    assert sync(client, scope)["conflicts"] == 1
    pending = contacts(client, scope)[0]
    assert pending["remote_deleted"]
    assert client.post(f"/api/contacts/{contact['id']}/resolve", headers=scope, json={
        "choice": "remote", "expected_updated_at": pending["updated_at"],
    }).status_code == 422
    assert client.post(f"/api/contacts/{contact['id']}/resolve", headers=scope, json={
        "choice": "remote", "confirm_deletion": True, "expected_updated_at": pending["updated_at"],
    }).status_code == 200
    assert contacts(client, scope) == []


def test_contact_crud_scoping_stale_updates_and_link_validation(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    configure_carddav(client, first, monkeypatch)
    response = client.post("/api/contacts", headers=first, json={"kind": "owners", "vcard": FULL_CARD})
    assert response.status_code == 201, response.text
    contact = response.json()
    assert contacts(client, second) == []
    assert client.put(f"/api/contacts/{contact['id']}", headers=second, json={
        "kind": "owners", "vcard": FULL_CARD, "expected_updated_at": contact["updated_at"],
    }).status_code == 404
    edit(client, first, contact, vcard.set_first(FULL_CARD, "FN", "Geändert"))
    assert client.put(f"/api/contacts/{contact['id']}", headers=first, json={
        "kind": "owners", "vcard": FULL_CARD, "expected_updated_at": contact["updated_at"],
    }).status_code == 409
    assert client.post("/api/contacts", headers=first, json={
        "kind": "owners", "vcard": FULL_CARD, "unit_id": 999999,
    }).status_code == 422


def test_partial_remote_failure_does_not_undo_successful_writes(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.fail_uid = "two"
    for uid in ("one", "two"):
        assert client.post("/api/contacts", headers=scope, json={
            "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "UID", uid),
        }).status_code == 201
    result = sync(client, scope)
    assert result["exported"] == 0
    assert result["errors"]
    saved = {contact["uid"]: contact for contact in contacts(client, scope)}
    assert not saved["one"]["pending"]
    assert saved["two"]["pending"]
    server.fail_uid = None
    assert sync(client, scope)["exported"] == 1
    assert not next(contact for contact in contacts(client, scope) if contact["uid"] == "two")["pending"]


def test_full_contacts_are_preserved_in_weg_archive_with_remapped_links(multiweg):
    client, admin, scopes, _, _, _ = multiweg
    scope = scopes[0]
    unit = client.post("/api/units", headers=scope, json={"number": "1"}).json()
    response = client.post("/api/contacts", headers=scope, json={
        "kind": "owners", "vcard": FULL_CARD, "unit_id": unit["id"],
    })
    assert response.status_code == 201, response.text
    second_owner = client.post("/api/contacts", headers=scope, json={
        "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "UID", "second-owner"),
    }).json()
    tenants = [client.post("/api/contacts", headers=scope, json={
        "kind": "tenants", "vcard": vcard.set_first(FULL_CARD, "UID", f"tenant-{index}"),
    }).json() for index in range(2)]
    additional = client.post("/api/units", headers=scope, json={
        "number": "Weitere Einheit", "cellar": "K-02", "notes": "Struktur",
        "owner_contact_ids": [response.json()["id"], second_owner["id"]],
        "tenant_contact_ids": [row["id"] for row in tenants], "rented": True,
    })
    assert additional.status_code == 201, additional.text
    archive = client.get("/api/settings/data-export", headers=scope)
    assert archive.status_code == 200
    with zipfile.ZipFile(BytesIO(archive.content)) as files:
        manifest = json.loads(files.read("manifest.json"))
        assert manifest["records"]["contacts"][0]["data"]["vcard"] == response.json()["vcard"]
    imported = client.post("/api/settings/data-import", headers=admin, data={"name": "ZZZ Vollständige Kontakte"},
                           files={"file": ("weg.zip", archive.content, "application/zip")})
    assert imported.status_code == 201, imported.text
    new_scope = {**admin, "X-Community-ID": str(imported.json()["id"])}
    recovered = contacts(client, new_scope)[0]
    assert vcard.properties(recovered["vcard"]) == vcard.properties(FULL_CARD)
    assert recovered["unit_id"] != unit["id"]
    restored_units = {row["number"]: row for row in client.get("/api/units", headers=new_scope).json()}
    recovered_owners = {row["uid"]: row["id"] for row in contacts(client, new_scope)}
    recovered_tenants = {row["uid"]: row["id"] for row in contacts(client, new_scope, "tenants")}
    assert restored_units["Weitere Einheit"]["owner_contact_ids"] == [recovered_owners["synology-contact"], recovered_owners["second-owner"]]
    assert restored_units["Weitere Einheit"]["tenant_contact_ids"] == [recovered_tenants[f"tenant-{index}"] for index in range(2)]
    assert all(value not in [row["id"] for row in tenants] for value in restored_units["Weitere Einheit"]["tenant_contact_ids"])
    for row in manifest["records"]["units"]:
        row["data"].pop("owner_contact_ids")
        row["data"].pop("tenant_contact_ids")
    legacy = BytesIO()
    with zipfile.ZipFile(BytesIO(archive.content)) as source, zipfile.ZipFile(legacy, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.infolist():
            target.writestr(entry.filename, json.dumps(manifest) if entry.filename == "manifest.json" else source.read(entry.filename))
    imported_legacy = client.post("/api/settings/data-import", headers=admin, data={"name": "ZZZ Legacy Kontakte"},
                                  files={"file": ("legacy.zip", legacy.getvalue(), "application/zip")})
    assert imported_legacy.status_code == 201, imported_legacy.text
    legacy_scope = {**admin, "X-Community-ID": str(imported_legacy.json()["id"])}
    legacy_owner = contacts(client, legacy_scope)[0]["id"]
    assert all(row["owner_contact_ids"] == [legacy_owner] for row in client.get("/api/units", headers=legacy_scope).json())
    recovered_units = client.get("/api/units", headers=new_scope).json()
    assert all(row["owner_contact_id"] == recovered["id"] for row in recovered_units)
    assert next(row for row in recovered_units if row["number"] == "Weitere Einheit")["cellar"] == "K-02"


def test_carddav_requests_authenticate_writes_and_preserve_resource_paths(monkeypatch):
    captured = []

    class Reply:
        status = 204

        def read(self, _size):
            return b""

        def getheaders(self):
            return []

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, method, path, body, headers):
            captured.append((method, path, headers))

        def getresponse(self):
            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(dav, "PublicHTTPSConnection", Connection)
    config = {"username": "synology-user", "password": "secret"}
    for method in ("PUT", "DELETE"):
        dav._dav_request(config, "https://carddav.example.test/addressbook/contact.vcf", method, b"", {"If-Match": '"etag"'})
    for method, path, headers in captured:
        assert path.endswith("contact.vcf") and not path.endswith("/")
        assert headers["Authorization"].startswith("Basic ")
        assert headers["If-Match"] == '"etag"'
        if method == "PUT":
            assert headers["Content-Type"].startswith("text/vcard")


def test_read_book_preserves_full_server_cards_and_resource_href(monkeypatch):
    import xml.etree.ElementTree as ET

    root = ET.Element("{DAV:}multistatus")
    response = ET.SubElement(root, "{DAV:}response")
    ET.SubElement(response, "{DAV:}href").text = "/owners/erika.vcf"
    propstat = ET.SubElement(response, "{DAV:}propstat")
    prop = ET.SubElement(propstat, "{DAV:}prop")
    ET.SubElement(prop, "{DAV:}getetag").text = '"1"'
    ET.SubElement(prop, "{urn:ietf:params:xml:ns:carddav}address-data").text = FULL_CARD
    ET.SubElement(propstat, "{DAV:}status").text = "HTTP/1.1 200 OK"
    monkeypatch.setattr(dav, "_dav_request", lambda *_args, **_kwargs: (ET.tostring(root), {}))
    book = dav._read_book({"server_url": "https://carddav.example.test/"}, "https://carddav.example.test/owners/")
    assert book["synology-contact"]["href"] == "https://carddav.example.test/owners/erika.vcf"
    assert vcard.properties(book["synology-contact"]["vcard"]) == vcard.properties(FULL_CARD)


def test_initial_uid_collision_does_not_overwrite_an_unknown_server_contact(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    assert client.post("/api/contacts", headers=scope, json={
        "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "FN", "Lokal importiert"),
    }).status_code == 201
    result = sync(client, scope)
    assert result["conflicts"] == 1
    assert result["exported"] == 0
    assert server.writes == []
    assert vcard.first(server.entries["synology-contact"]["vcard"], "FN") == "Erika Beispiel"


def test_contractor_sync_keeps_person_name_organization_and_full_card_separate(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD, "https://carddav.example.test/contractors/erika.vcf")
    assert sync(client, scope, "contractors")["imported"] == 1
    company = client.get("/api/contractors", headers=scope).json()[0]
    assert company["name"] == "Beispiel GmbH"
    assert sync(client, scope, "contractors")["unchanged"] == 1
    assert vcard.first(server.entries["synology-contact"]["vcard"], "FN") == "Erika Beispiel"
    assert server.writes == []


def test_company_contacts_are_created_and_updated_as_carddav_cards(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    created = client.post("/api/contractors", headers=scope, json={
        "name": "Beispiel GmbH", "trades": ["Heizung"], "phone": "+49 30 100",
        "email": "firma@example.com", "street": "Hauptstraße 1", "postal_code": "10115",
        "city": "Berlin", "website": "https://beispiel.example.com",
        "services": "Wartung", "notes": "Notdienst", "important": True,
        "contacts": [
            {"name": "Anna Beispiel", "phone": "+49 111", "email": "anna@example.com"},
            {"name": "Bernd Beispiel", "phone": "+49 222", "email": "bernd@example.com"},
        ],
    })
    assert created.status_code == 201, created.text
    company = created.json()
    assert len(contacts(client, scope, "contractors")) == 2
    assert len(server.entries) == 2
    cards = {vcard.first(entry["vcard"], "FN"): entry["vcard"] for entry in server.entries.values()}
    assert set(cards) == {"Anna Beispiel", "Bernd Beispiel"}
    for name, card in cards.items():
        assert vcard.first(card, "ORG") == "Beispiel GmbH"
        assert vcard.first(card, "EMAIL") == name.split()[0].lower() + "@example.com"
    assert vcard.first(cards["Anna Beispiel"], "TEL") == "+49 111"
    assert [vcard.unescape(entry["value"]) for entry in vcard.properties(cards["Anna Beispiel"])
            if entry["name"] == "EMAIL"] == ["anna@example.com", "firma@example.com"]
    assert [vcard.unescape(entry["value"]) for entry in vcard.properties(cards["Anna Beispiel"])
            if entry["name"] == "TEL"] == ["+49 111", "+49 30 100"]
    assert vcard.structured(cards["Anna Beispiel"], "ADR") == [
        "", "", "Hauptstraße 1", "Berlin", "", "10115", "",
    ]
    assert vcard.first(cards["Anna Beispiel"], "URL") == "https://beispiel.example.com"
    assert vcard.first(cards["Anna Beispiel"], "CATEGORIES") == "Heizung,Wichtiger Kontakt"
    assert vcard.first(cards["Anna Beispiel"], "NOTE") == "Wartung\n\nNotdienst"
    assert company["name"] == "Beispiel GmbH"
    assert company["phone"] == "+49 30 100"
    assert company["email"] == "firma@example.com"

    updated = client.patch(f"/api/contractors/{company['id']}", headers=scope, json={
        "name": "Beispiel & Partner GmbH", "trades": ["Heizung"],
        "phone": "+49 30 100", "email": "firma@example.com",
        "street": "Nebenstraße 2", "postal_code": "10117", "city": "Potsdam",
        "website": "https://partner.example.com", "services": "Prüfung",
        "notes": "24/7", "important": False,
        "contacts": [
            {**company["contacts"][0], "phone": "+49 113"},
            company["contacts"][1],
            {"name": "Clara Beispiel", "phone": "+49 333", "email": "clara@example.com"},
        ],
    })
    assert updated.status_code == 200, updated.text
    assert len(contacts(client, scope, "contractors")) == 3
    assert len(server.entries) == 3
    cards = {vcard.first(entry["vcard"], "FN"): entry["vcard"] for entry in server.entries.values()}
    assert vcard.first(cards["Anna Beispiel"], "ORG") == "Beispiel & Partner GmbH"
    assert vcard.first(cards["Anna Beispiel"], "TEL") == "+49 113"
    assert vcard.first(cards["Bernd Beispiel"], "ORG") == "Beispiel & Partner GmbH"
    assert vcard.first(cards["Clara Beispiel"], "ORG") == "Beispiel & Partner GmbH"
    assert vcard.first(cards["Clara Beispiel"], "EMAIL") == "clara@example.com"
    assert vcard.structured(cards["Anna Beispiel"], "ADR")[2:6] == [
        "Nebenstraße 2", "Potsdam", "", "10117",
    ]
    assert vcard.first(cards["Anna Beispiel"], "URL") == "https://partner.example.com"
    assert vcard.first(cards["Anna Beispiel"], "CATEGORIES") == "Heizung"
    assert vcard.first(cards["Anna Beispiel"], "NOTE") == "Prüfung\n\n24/7"
    assert len(server.writes) == 5


def test_inactive_company_marks_all_contact_cards(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    created = client.post("/api/contractors", headers=scope, json={
        "name": "Alt GmbH", "trades": ["Heizung"],
        "contacts": [{"name": "Anna", "phone": "1"}, {"name": "Bernd", "phone": "2"}],
    }).json()
    update = {"name": "Alt GmbH", "trades": ["Heizung"], "contacts": created["contacts"], "inactive": True}
    assert client.patch(f"/api/contractors/{created['id']}", headers=scope, json=update).status_code == 200
    cards = [entry["vcard"] for entry in server.entries.values()]
    assert len(cards) == 2
    assert {vcard.first(card, "FN") for card in cards} == {"Anna", "Bernd"}
    for card in cards:
        assert vcard.first(card, "ORG") == "[inaktiv] Alt GmbH"
        assert vcard.first(card, "CATEGORIES") == "Heizung,Inaktiv"
        assert vcard.first(card, "X-BEIRATIO-INACTIVE") == "1"
    update["inactive"] = False
    client.patch(f"/api/contractors/{created['id']}", headers=scope, json=update)
    for entry in server.entries.values():
        assert vcard.first(entry["vcard"], "ORG") == "Alt GmbH"
        assert vcard.first(entry["vcard"], "X-BEIRATIO-INACTIVE") in (None, "")

def test_bulk_inactive_marks_selected_companies(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    ids = [client.post("/api/contractors", headers=scope, json={
        "name": name, "trades": ["Heizung"], "contacts": [{"name": "Kontakt", "phone": "1"}],
    }).json()["id"] for name in ("Erste GmbH", "Zweite GmbH")]
    response = client.post("/api/contractors/bulk-inactive", headers=scope, json={"ids": ids, "inactive": True})
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 2
    assert all(row["inactive"] for row in client.get("/api/contractors", headers=scope).json())
    assert {vcard.first(entry["vcard"], "ORG") for entry in server.entries.values()} == {
        "[inaktiv] Erste GmbH", "[inaktiv] Zweite GmbH"}
    again = client.post("/api/contractors/bulk-inactive", headers=scope, json={"ids": ids, "inactive": True})
    assert again.json()["updated"] == 0
    for contractor_id in ids:
        revisions = client.get(f"/api/history/contractors/{contractor_id}", headers=scope).json()["revisions"]
        assert any(revision["action"] == "update" for revision in revisions), revisions
        assert len(revisions) >= 2


def test_company_save_reports_carddav_transfer_errors(multiweg, monkeypatch, server):
    from app import unit_management

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    monkeypatch.setattr(unit_management, "_dav_request", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        ValueError("CardDAV-Server nicht erreichbar.")
    ))
    created = client.post("/api/contractors", headers=scope, json={
        "name": "Beispiel GmbH", "trades": ["Heizung"],
        "contacts": [{"name": "Anna Beispiel", "email": "anna@example.com"}],
    })
    assert created.status_code == 201, created.text
    assert created.json()["carddav_sync_errors"] == ["CardDAV-Server nicht erreichbar."]
    assert len(contacts(client, scope, "contractors")) == 1


def test_contact_permissions_do_not_allow_viewers_to_write_or_sync(multiweg):
    from copy import deepcopy

    client, admin, scopes, communities, board, _ = multiweg
    scope = scopes[0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    contact = client.post("/api/contacts", headers=scope, json={"kind": "owners", "vcard": FULL_CARD}).json()
    original = client.get("/api/settings", headers=admin).json()["permissions"]
    permissions = deepcopy(original)
    permissions["board"]["units"] = {"view": True, "create": False, "edit": False, "delete": False}
    try:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        assert contacts(client, board_scope)[0]["uid"] == "synology-contact"
        assert client.post("/api/contacts", headers=board_scope, json={"kind": "owners", "vcard": FULL_CARD}).status_code == 403
        assert client.put(f"/api/contacts/{contact['id']}", headers=board_scope, json={
            "kind": "owners", "vcard": FULL_CARD, "expected_updated_at": contact["updated_at"],
        }).status_code == 403
        assert client.post("/api/carddav/sync/owners", headers=board_scope).status_code == 403
        assert client.request("DELETE", f"/api/contacts/{contact['id']}", headers=board_scope, json={
            "confirm": True, "expected_updated_at": contact["updated_at"],
        }).status_code == 403
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200


@pytest.mark.parametrize("href", ["/other-book/contact.vcf", "/owners/%2e%2e/other-book/contact.vcf"])
def test_contact_hrefs_cannot_escape_selected_book(href):
    from app.calendar_feed import validate_feed_url

    with pytest.raises(ValueError, match="außerhalb"):
        dav._validate_href(href, "https://carddav.example.test/owners/",
                           validate_feed_url("https://carddav.example.test/"), collection=False)


def test_configuration_change_during_sync_never_moves_contacts_between_books(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch)
    alternate = "https://carddav.example.test/alternate/"
    monkeypatch.setattr(dav, "discover_addressbooks", lambda _config: [*books, {"name": "Alternate", "url": alternate}])

    def select_book(book):
        response = client.put("/api/settings/carddav", headers=scope, json={
            "server_url": "https://carddav.example.test/", "username": "beiratio",
            "owner_addressbook": book, "tenant_addressbook": books[1]["url"],
            "contractor_addressbook": books[2]["url"],
        })
        assert response.status_code == 200, response.text

    select_book(alternate)
    created = client.post("/api/contacts", headers=scope, json={"kind": "owners", "vcard": FULL_CARD})
    assert created.status_code == 201
    select_book(books[0]["url"])
    server.writes.clear()
    assert contacts(client, scope) == []
    assert client.put(f"/api/contacts/{created.json()['id']}", headers=scope, json={
        "kind": "owners", "vcard": FULL_CARD, "expected_updated_at": created.json()["updated_at"],
    }).status_code == 404

    def changed_config(_config, _url):
        select_book(alternate)
        return {}

    monkeypatch.setattr(dav, "_read_book", changed_config)
    result = sync(client, scope)
    assert result["exported"] == 0
    assert server.writes == []
    assert contacts(client, scope)[0]["uid"] == "synology-contact"


@pytest.mark.parametrize("kind", ["owners", "tenants", "contractors"])
def test_contact_changes_transfer_immediately_to_selected_book(multiweg, monkeypatch, server, kind):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch)
    response = client.post("/api/contacts", headers=scope, json={"kind": kind, "vcard": FULL_CARD})
    assert response.status_code == 201, response.text
    contact = response.json()
    assert contact["transfer"] == {"status": "synced", "errors": []}
    assert not contact["pending"]
    book = books[["owners", "tenants", "contractors"].index(kind)]["url"]
    assert server.entries[contact["uid"]]["href"].startswith(book)
    changed = vcard.set_first(contact["vcard"], "ADR", ";;Neue Straße 42;Berlin;;10115;Deutschland")
    saved = edit(client, scope, contact, changed)
    assert saved["transfer"]["status"] == "synced"
    assert "Neue Straße 42" in server.entries[contact["uid"]]["vcard"]
    assert [method for method, _ in server.writes] == ["PUT", "PUT"]
    assert client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
        "confirm": False, "expected_updated_at": saved["updated_at"],
    }).status_code == 422
    assert contact["uid"] in server.entries
    deleted = client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
        "confirm": True, "expected_updated_at": saved["updated_at"],
    })
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["transfer"]["status"] == "synced"
    assert contact["uid"] not in server.entries
    assert contacts(client, scope, kind) == []


def test_direct_transfer_leaves_other_remote_and_pending_contacts_untouched(multiweg, monkeypatch, server):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch)
    server.fail_uid = "pending"
    pending = client.post("/api/contacts", headers=scope, json={
        "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "UID", "pending"),
    }).json()
    assert pending["transfer"]["status"] == "pending"
    server.fail_uid = None
    server.add(FULL_CARD, books[0]["url"] + "remote-only.vcf")
    created = client.post("/api/contacts", headers=scope, json={
        "kind": "owners", "vcard": vcard.set_first(FULL_CARD, "UID", "selected"),
    })
    assert created.status_code == 201, created.text
    assert created.json()["transfer"]["status"] == "synced"
    assert {contact["uid"] for contact in contacts(client, scope)} == {"pending", "selected"}
    assert set(server.entries) == {"synology-contact", "selected"}
    assert next(contact for contact in contacts(client, scope) if contact["uid"] == "pending")["pending"]


@pytest.mark.parametrize("changed", [True, False])
def test_direct_transfer_reports_failure_and_keeps_confirmed_deletion_pending(multiweg, monkeypatch, server, changed):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    sync(client, scope)
    contact = contacts(client, scope)[0]

    def unavailable(*_args, **_kwargs):
        raise ValueError("CardDAV-Anbieter antwortet mit HTTP 503.")

    monkeypatch.setattr(dav, "_read_book", unavailable)
    text = vcard.set_first(contact["vcard"], "NOTE", "Lokal gesichert") if changed else contact["vcard"]
    saved = edit(client, scope, contact, text)
    assert saved["transfer"]["status"] == "pending"
    assert saved["transfer"]["errors"]
    assert vcard.first(contacts(client, scope)[0]["vcard"], "NOTE") == vcard.first(text, "NOTE")
    deleted = client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
        "confirm": True, "expected_updated_at": saved["updated_at"],
    })
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["transfer"]["status"] == "pending"
    assert contact["uid"] in server.entries
    monkeypatch.setattr(dav, "_read_book", server.read)
    assert sync(client, scope)["deleted"] == 1
    assert not server.entries


def test_direct_transfer_without_connection_stays_local(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]

    def no_network(*_args, **_kwargs):
        pytest.fail("Ohne Konfiguration darf kein Serverzugriff erfolgen.")

    monkeypatch.setattr(dav, "_read_book", no_network)
    created = client.post("/api/contacts", headers=scope, json={"kind": "owners", "vcard": FULL_CARD})
    assert created.status_code == 201, created.text
    assert created.json()["transfer"] == {"status": "local", "errors": []}
    assert created.json()["pending"]


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_direct_transfer_never_overwrites_changes_during_request(multiweg, monkeypatch, server, method):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    configure_carddav(client, scope, monkeypatch)
    server.add(FULL_CARD)
    sync(client, scope)
    contact = contacts(client, scope)[0]

    def changed_during_request(config, href, action, content=b"", headers=None):
        if action == method:
            server.add(vcard.set_first(FULL_CARD, "NOTE", "Gleichzeitig auf dem Server geändert"), href)
        return server.request(config, href, action, content, headers)

    monkeypatch.setattr(dav, "_dav_request", changed_during_request)
    if method == "PUT":
        result = edit(client, scope, contact, vcard.set_first(contact["vcard"], "NOTE", "Lokale Änderung"))
    else:
        response = client.request("DELETE", f"/api/contacts/{contact['id']}", headers=scope, json={
            "confirm": True, "expected_updated_at": contact["updated_at"],
        })
        assert response.status_code == 200, response.text
        result = response.json()
    assert result["transfer"]["status"] == "conflict"
    assert result["pending"]
    assert result["transfer"]["errors"]
    assert server.writes == []
    assert vcard.first(server.entries[contact["uid"]]["vcard"], "NOTE") == "Gleichzeitig auf dem Server geändert"


def test_direct_transfer_uses_create_and_delete_rights_without_requiring_edit(multiweg, monkeypatch, server):
    client, admin, scopes, communities, board, _ = multiweg
    scope = scopes[0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    configure_carddav(client, scope, monkeypatch)
    original = client.get("/api/settings", headers=admin).json()["permissions"]
    permissions = deepcopy(original)
    try:
        permissions["board"]["units"] = {"view": True, "create": True, "edit": False, "delete": False}
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        created = client.post("/api/contacts", headers=board_scope, json={"kind": "owners", "vcard": FULL_CARD})
        assert created.status_code == 201, created.text
        contact = created.json()
        assert contact["transfer"]["status"] == "synced"
        permissions["board"]["units"] = {"view": True, "create": False, "edit": False, "delete": True}
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": permissions}).status_code == 200
        deleted = client.request("DELETE", f"/api/contacts/{contact['id']}", headers=board_scope, json={
            "confirm": True, "expected_updated_at": contact["updated_at"],
        })
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["transfer"]["status"] == "synced"
        assert not server.entries
        assert client.post("/api/carddav/sync/owners", headers=board_scope).status_code == 403
    finally:
        assert client.put("/api/settings/permissions", headers=admin, json={"permissions": original}).status_code == 200
