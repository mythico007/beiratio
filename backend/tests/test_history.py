import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy import event
from sqlalchemy.orm import Session


# Project-local checkpoint storage; deliberately not the upload directory.
PROOFS = Path(os.environ["AUDIT_CHECKPOINT_DIR"])

from app import main
from app.history import register
from app.reporting import register as register_reporting


@pytest.fixture
def history_client():
    previous_override = main.app.dependency_overrides.get(main.current_user)
    register_reporting(main)
    register(main)
    try:
        with TestClient(main.app) as client:
            with main.SessionLocal() as db:
                admin = db.scalar(select(main.User).where(main.User.email == "admin@example.com"))
                community_id = db.scalar(select(main.CommunityRecord.id).order_by(main.CommunityRecord.id))
                identity = SimpleNamespace(id=admin.id, email=admin.email, name=admin.name, role="admin",
                                           memberships=[SimpleNamespace(community_id=community_id)])
            main.app.dependency_overrides[main.current_user] = lambda: identity
            client.headers["X-Community-ID"] = str(community_id)
            yield client, identity, community_id
    finally:
        if previous_override is None:
            main.app.dependency_overrides.pop(main.current_user, None)
        else:
            main.app.dependency_overrides[main.current_user] = previous_override


def create_item(client, **extra):
    response = client.post("/api/items", json={"title": "Historientest", "category": "Allgemein", **extra})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def history(client, area, record_id):
    response = client.get(f"/api/history/{area}/{record_id}")
    assert response.status_code == 200, response.text
    return response.json()["revisions"]


def restore(client, area, record_id, revision):
    latest = history(client, area, record_id)[0]["id"]
    return client.post(f"/api/history/{area}/{record_id}/{revision['id']}/restore",
                       json={"expected_revision_id": latest})


def test_update_delete_and_restore_full_state(history_client):
    client, _, _ = history_client
    record_id = create_item(client, description="Vollständiger Ausgangstext", assignee="Beirat")
    original = history(client, "items", record_id)[0]
    assert original["state"]["description"] == "Vollständiger Ausgangstext"
    assert client.patch(f"/api/items/{record_id}", json={"title": "Neu", "category": "Allgemein"}).status_code == 200
    assert client.delete(f"/api/items/{record_id}").status_code == 204
    entries = history(client, "items", record_id)
    assert entries[0]["action"] == "delete" and entries[0]["state"] is None
    assert restore(client, "items", record_id, original).status_code == 200
    with main.SessionLocal() as db:
        record = db.get(main.WorkItem, record_id)
        assert record.description == "Vollständiger Ausgangstext"
        assert record.assignee == "Beirat"
    verification = client.get("/api/history/verify").json()
    assert verification["chain_valid"]
    assert verification["signed"] == original["signed"]
    if verification["checkpoint_configured"]:
        assert verification["checkpoint_valid"]


def test_fractional_unit_history_restores_numerator_and_denominator(history_client, monkeypatch):
    client, _, _ = history_client
    created = client.post("/api/units", json={"number": "Fraction-history", "ownership_share": "16,3/1000", "rented": True})
    assert created.status_code == 201, created.text
    record_id = created.json()["id"]
    original = history(client, "units", record_id)[0]
    assert float(original["state"]["ownership_share_denominator"]) == 1000
    assert client.patch(f"/api/units/{record_id}", json={"number": "Fraction-history", "ownership_share": "8/100"}).status_code == 200
    response = restore(client, "units", record_id, original)
    assert response.status_code == 200, response.text
    restored = next(unit for unit in client.get("/api/units").json() if unit["id"] == record_id)
    assert float(restored["ownership_share"]) == 16.3
    assert float(restored["ownership_share_denominator"]) == 1000
    assert restored["rented"] is True
    fields = main.history_service["fields"]
    with monkeypatch.context() as patch:
        patch.setitem(fields, "units", fields["units"].replace(" ownership_share_denominator", ""))
        legacy = client.post("/api/units", json={"number": "Legacy-fraction-history", "ownership_share": 125.5})
        assert legacy.status_code == 201, legacy.text
        legacy_id = legacy.json()["id"]
        previous = history(client, "units", legacy_id)[0]
        assert "ownership_share_denominator" not in previous["state"]
    assert client.patch(f"/api/units/{legacy_id}", json={"number": "Legacy-fraction-history", "ownership_share": "16,3/1000"}).status_code == 200
    response = restore(client, "units", legacy_id, previous)
    assert response.status_code == 200, response.text
    restored = next(unit for unit in client.get("/api/units").json() if unit["id"] == legacy_id)
    assert restored["ownership_share_denominator"] is None
    assert float(restored["ownership_share"]) == 125.5


def test_multiple_unit_contacts_restore_and_reject_deleted_links(history_client, monkeypatch):
    client, _, _ = history_client
    ids = {}
    saved = {}
    for kind in ("owners", "tenants"):
        ids[kind] = []
        for index in range(2):
            response = client.post("/api/contacts", json={
                "kind": kind, "vcard": f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:history-{kind}-{index}\r\nFN:{kind} {index}\r\nEND:VCARD\r\n",
            })
            assert response.status_code == 201, response.text
            contact = response.json()
            ids[kind].append(contact["id"])
            saved[contact["id"]] = contact
    created = client.post("/api/units", json={
        "number": "Plural-history", "rented": True,
        "owner_contact_ids": ids["owners"], "tenant_contact_ids": ids["tenants"],
    })
    assert created.status_code == 201, created.text
    record_id = created.json()["id"]
    original = history(client, "units", record_id)[0]
    assert client.patch(f"/api/units/{record_id}", json={
        "number": "Plural-history", "owner_contact_ids": ids["owners"][1:], "tenant_contact_ids": [],
    }).status_code == 200
    response = restore(client, "units", record_id, original)
    assert response.status_code == 200, response.text
    restored = next(row for row in client.get("/api/units").json() if row["id"] == record_id)
    assert restored["owner_contact_ids"] == ids["owners"]
    assert restored["tenant_contact_ids"] == ids["tenants"]
    assert restored["rented"] is True
    fields = main.history_service["fields"]
    with monkeypatch.context() as patch:
        patch.setitem(fields, "units", fields["units"].replace(" owner_contact_ids", "").replace(" tenant_contact_ids", ""))
        legacy = client.post("/api/units", json={"number": "Legacy-contact-history", "owner_contact_id": ids["owners"][0]})
        assert legacy.status_code == 201, legacy.text
        legacy_id = legacy.json()["id"]
        previous = history(client, "units", legacy_id)[0]
    assert client.patch(f"/api/units/{legacy_id}", json={
        "number": "Legacy-contact-history", "owner_contact_ids": ids["owners"],
    }).status_code == 200
    assert restore(client, "units", legacy_id, previous).status_code == 200
    assert next(row for row in client.get("/api/units").json() if row["id"] == legacy_id)["owner_contact_ids"] == ids["owners"][:1]
    deleted = saved[ids["owners"][1]]
    assert client.request("DELETE", f"/api/contacts/{deleted['id']}", json={
        "confirm": True, "expected_updated_at": deleted["updated_at"],
    }).status_code == 200
    assert restore(client, "units", record_id, original).status_code == 409
    assert next(row for row in client.get("/api/units").json() if row["id"] == record_id)["owner_contact_ids"] == ids["owners"][:1]


def test_restore_offer_before_date_fields_were_added(history_client, monkeypatch):
    client, _, _ = history_client
    fields = main.history_service["fields"]
    current_fields = fields["offers"]
    with monkeypatch.context() as patch:
        patch.setitem(fields, "offers", "supplier contractor_id subject amount status details")
        created = client.post("/api/offers", json={"supplier": "Firma", "subject": "Historisches Angebot"})
        assert created.status_code == 201
        record_id = created.json()["id"]
        previous = history(client, "offers", record_id)[0]
        assert "offer_date" not in previous["state"]
    assert fields["offers"] == current_fields
    assert client.patch(f"/api/offers/{record_id}", json={
        "supplier": "Firma", "subject": "Neuer Stand", "offer_date": "2026-10-25", "binding_until": "2026-11-01",
    }).status_code == 200
    result = restore(client, "offers", record_id, previous)
    assert result.status_code == 200, result.text
    with main.SessionLocal() as db:
        offer = db.get(main.Offer, record_id)
        assert offer.offer_date == "" and offer.binding_until == ""
        assert offer.subject == "Historisches Angebot"
    assert client.get("/api/history/verify").json()["chain_valid"]


def test_document_versions_preserve_pinned_content_metadata_and_links(history_client):
    client, _, _ = history_client
    response = client.post("/api/documents", params={"name": "Vertrag", "document_date": "2026-10-01"},
                           files={"file": ("alt.pdf", b"%PDF-old", "application/pdf")})
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]
    original = history(client, "documents", document_id)[0]
    record_id = create_item(client, document_ids=[document_id])
    response = client.post(f"/api/documents/{document_id}/versions",
                           params={"version": "2.0", "document_date": "2026-10-25"},
                           files={"file": ("neu.pdf", b"%PDF-new", "application/pdf")})
    assert response.status_code == 201, response.text
    new_id = response.json()["id"]
    assert new_id != document_id
    assert client.get(f"/api/documents/{new_id}/download").content == b"%PDF-new"
    assert client.get(f"/api/documents/{document_id}/download").content == b"%PDF-old"
    old_file = client.get(f"/api/documents/{document_id}/versions/{original['id']}/download")
    assert old_file.status_code == 200 and old_file.content == b"%PDF-old"
    restored = restore(client, "documents", document_id, original)
    assert restored.status_code == 200
    assert restored.json()["id"] not in (document_id, new_id)
    assert client.get(f"/api/documents/{restored.json()['id']}/download").content == b"%PDF-old"
    assert client.get(f"/api/documents/{document_id}/download").content == b"%PDF-old"
    with main.SessionLocal() as db:
        assert db.get(main.WorkItem, record_id).document_ids == [document_id]
        document = db.get(main.Document, document_id)
        assert document.original_filename == "alt.pdf"
        assert str(document.document_date) == "2026-10-01"
        assert document.created_at == datetime.fromisoformat(original["state"]["created_at"]).replace(tzinfo=None)


def test_upload_requires_edit_and_restore_admin(history_client):
    client, user, _ = history_client
    record_id = create_item(client)
    original = history(client, "items", record_id)[0]
    user.role = "viewer"
    try:
        assert restore(client, "items", record_id, original).status_code == 403
        response = client.post("/api/documents/99999/versions?version=2",
                               files={"file": ("x.pdf", b"%PDF", "application/pdf")})
        assert response.status_code == 403
    finally:
        user.role = "admin"


def test_tenant_boundary_and_missing_foreign_document(history_client):
    client, _, community_id = history_client
    record_id = create_item(client)
    original = history(client, "items", record_id)[0]
    with main.SessionLocal() as db:
        other = main.CommunityRecord(name="Andere Historien-WEG", data={})
        db.add(other)
        db.commit()
        other_id = other.id
    client.headers["X-Community-ID"] = str(other_id)
    try:
        assert history(client, "items", record_id) == []
        response = client.post(f"/api/history/items/{record_id}/{original['id']}/restore",
                               json={"expected_revision_id": original["id"]})
        assert response.status_code == 404
    finally:
        client.headers["X-Community-ID"] = str(community_id)
    response = client.post("/api/documents", params={"name": "Verknüpfung"},
                           files={"file": ("ref.pdf", b"%PDF-ref", "application/pdf")})
    document_id = response.json()["id"]
    linked_id = create_item(client, document_ids=[document_id])
    linked_original = history(client, "items", linked_id)[0]
    assert client.patch(f"/api/items/{linked_id}", json={"title": "Ohne", "category": "Allgemein", "document_ids": []}).status_code == 200
    # Delete with ORM to check the history mechanism independently of legacy file cleanup.
    with main.SessionLocal() as db:
        db.delete(db.get(main.Document, document_id))
        db.commit()
    response = restore(client, "items", linked_id, linked_original)
    assert response.status_code == 409


def test_stale_restore_and_new_records_do_not_reuse_deleted_ids(history_client):
    client, _, _ = history_client
    record_id = create_item(client)
    original = history(client, "items", record_id)[0]
    assert client.patch(f"/api/items/{record_id}", json={"title": "Konkurrenz", "category": "Allgemein"}).status_code == 200
    response = client.post(f"/api/history/items/{record_id}/{original['id']}/restore",
                           json={"expected_revision_id": original["id"]})
    assert response.status_code == 409
    assert client.delete(f"/api/items/{record_id}").status_code == 204
    assert create_item(client) > record_id


def test_invalid_and_oversize_uploads_leave_no_files(history_client):
    client, _, _ = history_client
    response = client.post("/api/documents", params={"name": "Grenzen"},
                           files={"file": ("limit.pdf", b"%PDF", "application/pdf")})
    document_id = response.json()["id"]
    before = set(main.UPLOAD_DIR.iterdir())
    for filename, content, status in [("x.exe", b"bad", 400), ("x.pdf", b"", 400),
                                      ("x.pdf", b"x" * (main.MAX_UPLOAD_BYTES + 1), 413)]:
        response = client.post(f"/api/documents/{document_id}/versions?version=2",
                               files={"file": (filename, content, "application/pdf")})
        assert response.status_code == status, response.text
    assert set(main.UPLOAD_DIR.iterdir()) == before


def test_signed_chain_detects_tampering_and_external_proof_failure(history_client):
    client, _, _ = history_client
    record_id = create_item(client)
    original = history(client, "items", record_id)[0]
    table = main.history_service["revisions"]
    with main.engine.begin() as connection:
        connection.execute(table.update().where(table.c.id == original["id"]).values(actor="tampered"))
    try:
        proof = client.get("/api/history/verify").json()
        assert not proof["chain_valid"]
        assert restore(client, "items", record_id, original).status_code == 409
    finally:
        with main.engine.begin() as connection:
            connection.execute(table.update().where(table.c.id == original["id"]).values(actor=original["actor"]))
    if not client.get("/api/history/verify").json()["checkpoint_configured"]:
        return
    proof_file = PROOFS / f"{original['id']:020d}.json"
    content = proof_file.read_text(encoding="utf-8")
    proof_file.unlink()
    try:
        assert not client.get("/api/history/verify").json()["checkpoint_valid"]
    finally:
        proof_file.write_text(content, encoding="utf-8")


def test_shared_contractor_history_does_not_leak_other_tenants(history_client):
    client, user, community_id = history_client
    with main.SessionLocal() as db:
        other = main.CommunityRecord(name="Geteilte Firmen-WEG", data={})
        db.add(other)
        db.commit()
        other_id = other.id
    response = client.post("/api/contractors", json={"name": "Geteilter Betrieb", "trade": "Sonstiges",
                                                   "trades": ["Sonstiges"], "community_ids": [community_id, other_id]})
    assert response.status_code == 201, response.text
    contractor_id = response.json()["id"]
    original = history(client, "contractors", contractor_id)[0]
    user.role = "viewer"
    try:
        assert history(client, "contractors", contractor_id) == []
        response = client.get(f"/api/history/contractors/{contractor_id}")
        assert str(other_id) not in str(response.json().get("revisions"))
    finally:
        user.role = "admin"
    assert original["state"]["community_ids"] == sorted([community_id, other_id])


def test_rollback_does_not_commit_history_or_checkpoint(history_client):
    client, _, community_id = history_client
    before = client.get("/api/history/verify").json()["revision_count"]
    files = set(PROOFS.iterdir())
    with main.SessionLocal() as db:
        record = main.WorkItem(community_id=community_id, title="Rollback", category="Allgemein")
        db.add(record)
        db.flush()
        db.rollback()
    assert client.get("/api/history/verify").json()["revision_count"] == before
    assert set(PROOFS.iterdir()) == files


@pytest.mark.parametrize("area,payload,change,field,expected", [
    ("resolutions", {"number": "H-1", "title": "Beschluss", "text": "Original"}, {"text": "Neu"}, "text", "Original"),
    ("offers", {"supplier": "Firma", "subject": "Angebot", "amount": 12345}, {"amount": 99999}, "amount", 12345),
    ("inspections", {"object_name": "Haus", "inspection_type": "Heizung", "due_date": "2026-12-01", "notes": "Original"},
     {"notes": "Neu"}, "notes", "Original"),
    ("projects", {"title": "Projekt", "start_date": "2026-10-01", "end_date": "2026-12-01",
                  "tasks": [{"id": "a", "title": "Aufgabe", "due_date": "2026-11-01"}]},
     {"title": "Neues Projekt", "tasks": []}, "title", "Projekt"),
])
def test_other_business_records_restore_complete_snapshots(history_client, area, payload, change, field, expected):
    client, _, _ = history_client
    response = client.post(f"/api/{area}", json=payload)
    assert response.status_code == 201, response.text
    record_id = response.json()["id"]
    original = history(client, area, record_id)[0]
    assert client.patch(f"/api/{area}/{record_id}", json={**payload, **change}).status_code == 200
    assert restore(client, area, record_id, original).status_code == 200
    entries = history(client, area, record_id)
    assert entries[0]["state"][field] == expected
    if area == "projects":
        assert entries[0]["state"]["tasks"][0]["id"] == "a"
        assert entries[0]["state"]["end_date"] == "2026-12-01"


def test_version_commit_failure_cleans_only_new_file(history_client):
    client, _, _ = history_client
    response = client.post("/api/documents", params={"name": "Rollback Datei"},
                           files={"file": ("keep.pdf", b"%PDF-keep", "application/pdf")})
    document_id = response.json()["id"]
    before = set(main.UPLOAD_DIR.iterdir())

    def fail_commit(db):
        if db.info.get("_history_files"):
            raise RuntimeError("forced commit failure")

    event.listen(Session, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="forced commit failure"):
            client.post(f"/api/documents/{document_id}/versions?version=2",
                        files={"file": ("rollback.pdf", b"%PDF-rollback", "application/pdf")})
    finally:
        event.remove(Session, "before_commit", fail_commit)
    assert set(main.UPLOAD_DIR.iterdir()) == before
    assert client.get(f"/api/documents/{document_id}/download").content == b"%PDF-keep"


def test_document_file_tampering_is_detected(history_client):
    client, _, _ = history_client
    response = client.post("/api/documents", params={"name": "Integrität"},
                           files={"file": ("integrity.pdf", b"%PDF-original", "application/pdf")})
    document_id = response.json()["id"]
    original = history(client, "documents", document_id)[0]
    path = main.UPLOAD_DIR / original["state"]["filename"]
    path.write_bytes(b"%PDF-altered")
    try:
        assert client.get(f"/api/documents/{document_id}/versions/{original['id']}/download").status_code == 409
        assert restore(client, "documents", document_id, original).status_code == 409
    finally:
        path.write_bytes(b"%PDF-original")


def test_contractor_and_community_restore_complete_states(history_client):
    client, _, community_id = history_client
    response = client.post("/api/contractors", json={"name": "Firmenzustand", "trades": ["Sonstiges"], "phone": "0123",
                                                   "notes": "Original", "community_ids": [community_id]})
    assert response.status_code == 201, response.text
    record_id = response.json()["id"]
    original = history(client, "contractors", record_id)[0]
    response = client.patch(f"/api/contractors/{record_id}", json={"name": "Neu", "trades": ["Sonstiges"],
                                                                "community_ids": [community_id]})
    assert response.status_code == 200, response.text
    response = restore(client, "contractors", record_id, original)
    assert response.status_code == 200, response.text
    assert history(client, "contractors", record_id)[0]["state"]["phone"] == "0123"
    with main.SessionLocal() as db:
        community = db.get(main.CommunityRecord, community_id)
        community.data = {**community.data, "street": "Historienstraße"}
        db.commit()
    original_community = history(client, "communities", community_id)[0]
    with main.SessionLocal() as db:
        community = db.get(main.CommunityRecord, community_id)
        community.data = {**community.data, "street": "Andere Straße"}
        db.commit()
    response = restore(client, "communities", community_id, original_community)
    assert response.status_code == 200, response.text
    assert history(client, "communities", community_id)[0]["state"]["data"]["street"] == "Historienstraße"


def test_deleted_community_can_be_restored_from_admin_area_history(history_client):
    client, _, _ = history_client
    with main.SessionLocal() as db:
        community = main.CommunityRecord(name="Wiederherstellbare WEG", data={"street": "Archivstraße"})
        db.add(community)
        db.commit()
        community_id = community.id
    original = history(client, "communities", community_id)[0]
    with main.SessionLocal() as db:
        db.delete(db.get(main.CommunityRecord, community_id))
        db.commit()
    response = restore(client, "communities", community_id, original)
    assert response.status_code == 200, response.text
    with main.SessionLocal() as db:
        assert db.get(main.CommunityRecord, community_id).name == "Wiederherstellbare WEG"


def test_warranty_restore_validates_and_preserves_dates(history_client):
    client, _, _ = history_client
    payload = {"title": "Dachgewährleistung", "start_date": "2026-10-01", "end_date": "2031-10-01", "notes": "Vertrag"}
    response = client.post("/api/warranties", json=payload)
    assert response.status_code == 201, response.text
    record_id = response.json()["id"]
    original = history(client, "warranties", record_id)[0]
    assert client.patch(f"/api/warranties/{record_id}", json={**payload, "notes": "Neu"}).status_code == 200
    response = restore(client, "warranties", record_id, original)
    assert response.status_code == 200, response.text
    state = history(client, "warranties", record_id)[0]["state"]
    assert state["notes"] == "Vertrag"
    assert state["start_date"] == "2026-10-01"
    assert state["end_date"] == "2031-10-01"


def test_archive_history_roundtrip_deleted_versions_and_provenance(history_client):
    client, user, community_id = history_client
    response = client.post("/api/documents", params={"name": "Exporthistorie"},
                           files={"file": ("archive.pdf", b"%PDF-archive", "application/pdf")})
    source_id = response.json()["id"]
    original = history(client, "documents", source_id)[0]
    assert client.delete(f"/api/documents/{source_id}").status_code == 204
    service = main.history_service
    with main.SessionLocal() as db:
        db.info["community_id"] = community_id
        package, paths = service["export_document_versions"](db, user)
        archive = {name: path.read_bytes() for path, name in paths}
        target = main.CommunityRecord(name="Importierte Historie", data={})
        db.add(target)
        db.flush()
        target_id = target.id
        db.info["community_id"] = target_id
        imported = service["import_document_versions"](db, user, package, {}, archive.__getitem__)
        mapped_id = imported["document_id_map"][source_id]
        db.commit()
        assert db.get(main.Document, mapped_id) is None
    client.headers["X-Community-ID"] = str(target_id)
    try:
        entries = history(client, "documents", mapped_id)
        assert entries[0]["id"] < 0
        assert entries[0]["source_provenance"]["verified_original_signature"] is False
        assert any(entry["source_provenance"]["metadata"]["digest"] == original["digest"] for entry in entries)
        download = client.get(f"/api/documents/{mapped_id}/versions/{entries[0]['id']}/download")
        assert download.status_code == 200 and download.content == b"%PDF-archive"
        response = restore(client, "documents", mapped_id, entries[0])
        assert response.status_code == 200, response.text
        assert client.get(f"/api/documents/{response.json()['id']}/download").content == b"%PDF-archive"
        browse = client.get("/api/history/documents")
        assert browse.status_code == 200
        with main.SessionLocal() as db:
            db.info["community_id"] = target_id
            reexport, _ = service["export_document_versions"](db, user)
            assert any("prior_import" in v["source_metadata"] for v in reexport["versions"])
    finally:
        client.headers["X-Community-ID"] = str(community_id)


def test_archive_import_failure_is_transactional(history_client):
    client, user, community_id = history_client
    for version, content in (("1.0", b"%PDF-first"), ("2.0", b"%PDF-second")):
        uploaded = client.post("/api/documents", params={"name": "Importtest", "version": version},
                               files={"file": (f"importtest-{version}.pdf", content, "application/pdf")})
        assert uploaded.status_code == 201, uploaded.text
    service = main.history_service
    with main.SessionLocal() as db:
        db.info["community_id"] = community_id
        package, paths = service["export_document_versions"](db, user)
        archive = {name: path.read_bytes() for path, name in paths}
        before = set(main.UPLOAD_DIR.iterdir())
        before_count = db.scalar(select(main.func.count()).select_from(service["provenance"]))
        calls = []

        def invalid_reader(name):
            calls.append(name)
            return archive[name] if len(calls) == 1 else b"bad"

        from fastapi import HTTPException
        with pytest.raises(HTTPException):
            service["import_document_versions"](db, user, package, {}, invalid_reader)
        db.rollback()
        assert set(main.UPLOAD_DIR.iterdir()) == before
        assert db.scalar(select(main.func.count()).select_from(service["provenance"])) == before_count


def test_restore_supplier_labels_and_disable_stale_reminders(history_client):
    client, _, community_id = history_client
    response = client.post("/api/contractors", json={"name": "Alter Name", "trades": ["Sonstiges"],
                                                   "community_ids": [community_id]})
    contractor_id = response.json()["id"]
    original = history(client, "contractors", contractor_id)[0]
    offer = client.post("/api/offers", json={"contractor_id": contractor_id, "subject": "Umbennenung"}).json()
    warranty = client.post("/api/warranties", json={"title": "Firma", "contractor_id": contractor_id}).json()
    response = client.patch(f"/api/contractors/{contractor_id}", json={"name": "Neuer Name", "trades": ["Sonstiges"],
                                                                   "community_ids": [community_id]})
    assert response.status_code == 200
    response = restore(client, "contractors", contractor_id, original)
    assert response.status_code == 200, response.text
    with main.SessionLocal() as db:
        assert db.get(main.Offer, offer["id"]).supplier == "Alter Name"
        assert db.get(main.Warranty, warranty["id"]).supplier == "Alter Name"
        community = db.get(main.CommunityRecord, community_id)
        community.data = {**community.data, "reminders": {"enabled": True, "lead_days": 7,
                                                        "user_ids": [999999], "group_ids": [999999]}}
        db.commit()
    original = history(client, "communities", community_id)[0]
    with main.SessionLocal() as db:
        community = db.get(main.CommunityRecord, community_id)
        community.data = {**community.data, "reminders": main.ReminderInput().model_dump()}
        db.commit()
    response = restore(client, "communities", community_id, original)
    assert response.status_code == 200, response.text
    options = history(client, "communities", community_id)[0]["state"]["data"]["reminders"]
    assert options["enabled"] is False
    assert options["user_ids"] == [] and options["group_ids"] == []
