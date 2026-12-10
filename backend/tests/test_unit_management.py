from datetime import datetime, timedelta, timezone

import pytest

from test_multiweg import multiweg


def configure_carddav(client, scope, monkeypatch, password="top-secret"):
    from app import unit_management

    books = [
        {"url": "https://carddav.example.test/owners/", "name": "Eigentümer"},
        {"url": "https://carddav.example.test/tenants/", "name": "Mieter"},
        {"url": "https://carddav.example.test/contractors/", "name": "Handwerker"},
    ]
    monkeypatch.setattr(unit_management, "discover_addressbooks", lambda _config: books)
    response = client.put("/api/settings/carddav", headers=scope, json={
        "server_url": "https://carddav.example.test/",
        "username": "beiratio",
        "password": password,
        "owner_addressbook": books[0]["url"],
        "tenant_addressbook": books[1]["url"],
        "contractor_addressbook": books[2]["url"],
    })
    assert response.status_code == 200, response.text
    return books


def test_units_are_scoped_and_reject_duplicate_numbers(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    body = {
        "number": "A-01", "ownership_share": 125.5, "rented": True,
        "square_meters": 78.25, "location": "Haus A, 2. OG links",
        "owner_name": "Ada Beispiel", "owner_email": "ADA@example.test",
        "tenant_name": "Max Mieter",
    }

    created = client.post("/api/units", headers=first, json=body)
    assert created.status_code == 201, created.text
    assert created.json()["owner_email"] == "ada@example.test"
    assert client.get("/api/units", headers=second).json() == []
    assert client.post("/api/units", headers=first, json=body).status_code == 409
    assert client.patch(f"/api/units/{created.json()['id']}", headers=second, json=body).status_code == 404


def test_fractional_meat_roundtrips_and_preserves_legacy_update_compatibility(multiweg):
    from decimal import Decimal
    from app import main

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    response = client.post("/api/units", headers=scope, json={"number": "Fraction", "ownership_share": "16,3 / 1000"})
    assert response.status_code == 201, response.text
    unit = response.json()
    assert Decimal(str(unit["ownership_share"])) == Decimal("16.3")
    assert Decimal(str(unit["ownership_share_denominator"])) == Decimal("1000")
    with main.SessionLocal() as db:
        assert db.get(main.CommunityUnit, unit["id"]).ownership_share_value == Decimal("0.0163")
    endpoint = f"/api/units/{unit['id']}"
    updated = client.patch(endpoint, headers=scope, json={"number": "Fraction", "ownership_share": "17,4"})
    assert updated.status_code == 200, updated.text
    assert Decimal(str(updated.json()["ownership_share_denominator"])) == Decimal("1000")
    assert client.patch(endpoint, headers=scope, json={"number": "Fraction", "ownership_share": 1001}).status_code == 422
    changed = client.patch(endpoint, headers=scope, json={"number": "Fraction", "ownership_share": "1/2"})
    assert changed.status_code == 200, changed.text
    assert Decimal(str(changed.json()["ownership_share_denominator"])) == Decimal("2")
    cleared = client.patch(endpoint, headers=scope, json={
        "number": "Fraction", "ownership_share": "125,5", "ownership_share_denominator": None,
    })
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["ownership_share_denominator"] is None
    before = client.get("/api/units", headers=scope).json()
    for invalid in ("1/0", "1/-2", "-1/2", "3/2", "1/2/3", "1/", "1/NaN", "abc/1000"):
        assert client.post("/api/units", headers=scope, json={"number": "Invalid", "ownership_share": invalid}).status_code == 422
        assert client.get("/api/units", headers=scope).json() == before
    assert client.post("/api/units", headers=scope, json={
        "number": "Conflict", "ownership_share": "16,3/1000", "ownership_share_denominator": 100,
    }).status_code == 422


def test_csv_import_includes_location_rental_status_and_fractional_meat(multiweg):
    from decimal import Decimal

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    header = "Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen;Lage;Vermietet\r\n"
    text = header + 'A-01;78,25;16,3/1000;K-01;Notiz;"Haus A, EG links";ja\r\nB-02;42;8/100;K-02;;007;nein\r\n'
    response = client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", text.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    units = client.get("/api/units", headers=scope).json()
    assert units[0]["location"] == "Haus A, EG links"
    assert units[0]["rented"] is True
    assert Decimal(str(units[0]["ownership_share"])) == Decimal("16.3")
    assert Decimal(str(units[0]["ownership_share_denominator"])) == Decimal("1000")
    assert units[1]["location"] == "007"
    assert units[1]["rented"] is False
    assert Decimal(str(units[1]["ownership_share_denominator"])) == Decimal("100")
    invalid = header + "A-01;10;1/1000;K;;Geändert;1\r\nBad;10;1/0;K;;Haus;0\r\n"
    assert client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", invalid.encode(), "text/csv")}).status_code == 422
    assert client.get("/api/units", headers=scope).json() == units
    invalid = header + "A-01;10;1/1000;K;;Geändert;vielleicht\r\n"
    assert client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", invalid.encode(), "text/csv")}).status_code == 422
    assert client.get("/api/units", headers=scope).json() == units
    canonical = 'Name/ID,Fläche,MEAT,Kellerkennzeichnung,Bemerkungen,Lage,Vermietet,MEAT-Nenner\r\nA-01,78,"17,4",K,Note,Text,0,1000\r\n'
    response = client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", canonical.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    updated = client.get("/api/units", headers=scope).json()[0]
    assert updated["rented"] is False
    assert Decimal(str(updated["ownership_share"])) == Decimal("17.4")
    assert Decimal(str(updated["ownership_share_denominator"])) == Decimal("1000")
    plain = header + "A-01;78;17,4;K;Note;Neue Lage;true\r\n"
    response = client.post("/api/settings/units/import", headers=scope, files={"file": ("units.csv", plain.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    assert client.get("/api/units", headers=scope).json()[0]["ownership_share_denominator"] is None


def test_csv_import_updates_structure_atomically_without_overwriting_contacts(multiweg):
    client, _, scopes, _, _, _ = multiweg
    first, second, _ = scopes
    existing = client.post("/api/units", headers=first, json={
        "number": "A-01", "owner_name": "Altbestand", "rented": True, "location": "Haus A",
    }).json()

    def upload(text, scope=first):
        return client.post("/api/settings/units/import", headers=scope,
                           files={"file": ("einheiten.csv", text.encode("utf-8-sig"), "text/csv")})

    header = "Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen\r\n"
    response = upload(header + 'A-01;78,25;125,5001;K-01;"Notiz; mit Trennzeichen"\r\nB-02;42;100;K-02;Neu\r\n')
    assert response.status_code == 200, response.text
    assert response.json() == {"created": 1, "updated": 1}
    rows = client.get("/api/units", headers=first).json()
    row = next(row for row in rows if row["id"] == existing["id"])
    assert float(row["square_meters"]) == 78.25
    assert float(row["ownership_share"]) == 125.5001
    assert row["cellar"] == "K-01"
    assert row["notes"] == "Notiz; mit Trennzeichen"
    assert row["owner_name"] == "Altbestand"
    assert row["rented"] is True
    assert row["location"] == "Haus A"
    assert client.get("/api/units", headers=second).json() == []
    before = client.get("/api/units", headers=first).json()
    for invalid in (
        header + "A-01;999;999;K;Change\r\nBad;-1;10;K;Invalid\r\n",
        header + "A-01;99;99;K;First\r\nA-01;88;88;K;Duplicate\r\n",
        header + "Bad;1;2;K\r\n",
        "Name/ID;Fläche;MEAT\r\nBad;1;2\r\n",
    ):
        assert upload(invalid).status_code == 422
        assert client.get("/api/units", headers=first).json() == before
    comma = 'Name/ID,Fläche,MEAT,Kellerkennzeichnung,Bemerkungen\r\nC-03,"31,5","65,25",K-03,Komma\r\n'
    assert upload(comma, second).json() == {"created": 1, "updated": 0}


def test_csv_import_respects_create_and_edit_permissions(multiweg):
    from copy import deepcopy

    client, _, scopes, communities, board, _ = multiweg
    scope = scopes[0]
    board_scope = {**board, "X-Community-ID": str(communities[0])}
    client.post("/api/units", headers=scope, json={"number": "Existing"})
    original = client.get("/api/settings", headers=scope).json()["permissions"]
    permissions = deepcopy(original)
    permissions["board"]["units"].update(create=False, edit=True)
    header = "Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen\r\n"

    def upload(number):
        return client.post("/api/settings/units/import", headers=board_scope,
                           files={"file": ("units.csv", (header + f"{number};50;100;K;Note\r\n").encode(), "text/csv")})

    try:
        assert client.put("/api/settings/permissions", headers=scope, json={"permissions": permissions}).status_code == 200
        assert upload("New").status_code == 403
        assert upload("Existing").status_code == 200
        permissions["board"]["units"]["edit"] = False
        assert client.put("/api/settings/permissions", headers=scope, json={"permissions": permissions}).status_code == 200
        assert upload("Existing").status_code == 403
    finally:
        assert client.put("/api/settings/permissions", headers=scope, json={"permissions": original}).status_code == 200


def test_legacy_unit_schema_is_upgraded_idempotently(tmp_path, monkeypatch):
    from sqlalchemy import Column, MetaData, Table, create_engine, inspect
    from sqlalchemy.orm import sessionmaker
    from app import main

    added = {"cellar", "notes", "owner_address", "tenant_address", "owner_contact_id", "tenant_contact_id",
             "owner_contact_ids", "tenant_contact_ids", "ownership_share_denominator"}
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    legacy = Table("community_units", MetaData(), *[
        Column(column.name, column.type, primary_key=column.primary_key, nullable=column.nullable)
        for column in main.CommunityUnit.__table__.columns if column.name not in added
    ])
    legacy.create(engine)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    try:
        main.seed_database()
        main.seed_database()
        assert added.issubset({column["name"] for column in inspect(engine).get_columns("community_units")})
    finally:
        engine.dispose()


def test_carddav_separates_books_and_never_returns_password(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch)

    settings = client.get("/api/settings/carddav", headers=scope)
    assert settings.status_code == 200
    assert settings.json()["password_configured"] is True
    assert "password" not in settings.json()
    assert client.get("/api/settings/carddav", headers=scope).headers["cache-control"] == "no-store"

    from app import main

    with main.SessionLocal() as db:
        row = db.get(main.CarddavConfiguration, int(scope["X-Community-ID"]))
        assert row is not None
        assert "top-secret" not in row.encrypted

    duplicate = client.put("/api/settings/carddav", headers=scope, json={
        "server_url": "https://carddav.example.test/",
        "username": "beiratio",
        "owner_addressbook": books[0]["url"],
        "tenant_addressbook": books[0]["url"],
        "contractor_addressbook": books[2]["url"],
    })
    assert duplicate.status_code == 422


def test_carddav_rejects_cross_origin_contact_href(monkeypatch):
    from app import unit_management

    xml = b'''<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">
      <d:response><d:href>https://attacker.example/steal.vcf</d:href><d:propstat>
        <d:prop><d:getetag>"1"</d:getetag><c:address-data>BEGIN:VCARD
UID:uid-1
FN:Beispiel
END:VCARD</c:address-data></d:prop><d:status>HTTP/1.1 200 OK</d:status>
      </d:propstat></d:response>
    </d:multistatus>'''
    monkeypatch.setattr(unit_management, "_dav_request", lambda *_args, **_kwargs: (xml, {}))

    with pytest.raises(ValueError, match="demselben HTTPS-Server"):
        unit_management._read_book({"server_url": "https://carddav.example.test/"}, "https://carddav.example.test/book/")


@pytest.mark.parametrize("password", ["top-secret", " top-secret "])
def test_carddav_discovery_reuses_saved_password_only_for_same_connection(multiweg, monkeypatch, password):
    from app import unit_management

    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch, password=password)
    connections = []

    def discover(config):
        connections.append(config)
        return books

    monkeypatch.setattr(unit_management, "discover_addressbooks", discover)
    body = {"server_url": "https://carddav.example.test", "username": "beiratio", "password": ""}
    response = client.post("/api/settings/carddav/discover", headers=scope, json=body)
    assert response.status_code == 200, response.text
    assert connections[-1]["password"] == password
    assert "top-secret" not in response.text
    for changed in (
        {"username": "different-user"},
        {"server_url": "https://different.example.test/"},
    ):
        assert client.post("/api/settings/carddav/discover", headers=scope, json={
            **body, **changed,
        }).status_code == 200
        assert connections[-1]["password"] == ""
    assert client.post("/api/settings/carddav/discover", headers=scopes[1], json=body).status_code == 200
    assert connections[-1]["password"] == ""


def test_local_owner_edit_syncs_once_without_false_etag_conflict(multiweg, monkeypatch):
    client, _, scopes, _, _, _ = multiweg
    scope = scopes[0]
    books = configure_carddav(client, scope, monkeypatch)
    created = client.post("/api/units", headers=scope, json={
        "number": "B-12", "owner_name": "Ada Beispiel",
        "owner_email": "ada@example.test", "owner_phone": "123",
    })
    assert created.status_code == 201, created.text

    from app import main, unit_management

    now = datetime.now(timezone.utc)
    with main.SessionLocal() as db:
        unit = db.get(main.CommunityUnit, created.json()["id"])
        unit.owner_etag = '"old-etag"'
        unit.owner_synced_at = now - timedelta(minutes=10)
        unit.owner_updated_at = now - timedelta(minutes=1)
        db.commit()

    remote = {
        "ada-uid": {
            "href": books[0]["url"] + "ada-uid.vcf",
            "etag": '"old-etag"',
            "card": {
                "UID": "ada-uid", "X-BEIRATIO-KIND": "owners", "X-BEIRATIO-UNIT": "B-12",
                "FN": "Remote name", "EMAIL": "remote@example.test", "TEL": "456",
            },
        },
    }
    remote["ada-uid"]["vcard"] = (
        "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:ada-uid\r\nFN:Remote name\r\n"
        "EMAIL:remote@example.test\r\nTEL:456\r\nX-BEIRATIO-UNIT:B-12\r\n"
        "X-SYNO-EXTRA:Must survive\r\nEND:VCARD\r\n"
    )
    calls = []

    def request(_config, _href, method, content=b"", headers=None):
        if method == "PUT":
            calls.append(method)
            remote["ada-uid"]["vcard"] = content.decode()
            return b"", {"ETag": '"new-etag"'}
        assert method == "GET"
        return remote["ada-uid"]["vcard"].encode(), {"ETag": '"new-etag"'}

    monkeypatch.setattr(unit_management, "_read_book", lambda *_args: remote)
    monkeypatch.setattr(unit_management, "_dav_request", request)
    first = client.post("/api/carddav/sync/owners", headers=scope)
    assert first.status_code == 200, first.text
    assert first.json()["exported"] == 1
    assert calls == ["PUT"]
    assert "X-SYNO-EXTRA:Must survive" in remote["ada-uid"]["vcard"]

    remote["ada-uid"]["etag"] = '"new-etag"'
    remote["ada-uid"]["card"].update({
        "FN": "Ada Beispiel", "EMAIL": "ada@example.test", "TEL": "123",
    })
    second = client.post("/api/carddav/sync/owners", headers=scope)
    assert second.status_code == 200, second.text
    assert second.json()["unchanged"] == 1
    assert calls == ["PUT"]
