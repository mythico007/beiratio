"""History browsing, restore and document-version routes, split out of history.py."""
import hashlib
import json
import logging
import shutil
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from .document_limits import document_upload_bytes, document_size_error
from .history import ArchivedDocumentVersion, DocumentHistoryArchive, _json  # noqa: E402

logger = logging.getLogger(__name__)


def register_routes(m, h):
    access = h.access
    checkpoints = h.checkpoints
    fields = h.fields
    head = h.head
    key = h.key
    links = h.links
    models = h.models
    provenance = h.provenance
    revision = h.revision
    revisions = h.revisions
    safe_file = h.safe_file
    schemas = h.schemas
    snapshot = h.snapshot
    tenant_ids = h.tenant_ids
    verify = h.verify
    visible = h.visible

    @m.app.get("/api/history/verify")
    def verification(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        return verify(db)

    @m.app.get("/api/history/{area}")
    def browse_history(area: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                       db: Session = Depends(m.get_scoped_db), user=Depends(m.current_user)):
        access(db, user, area)
        rows = db.execute(select(revisions).where(revisions.c.area == area).order_by(revisions.c.id.desc())).mappings()
        result = []
        for row in rows:
            try:
                visible(db, user, row)
            except HTTPException:
                continue
            result.append(dict(row))
        if area == "documents":
            for row in db.execute(select(provenance).where(provenance.c.community_id == db.info["community_id"])).mappings():
                try:
                    result.append(revision(db, user, area, row["record_id"], -row["id"]))
                except HTTPException:
                    continue
            result.sort(key=lambda row: row["id"] if row["id"] > 0 else 0, reverse=True)
        return {"revisions": result[offset:offset + limit], "has_more": len(result) > offset + limit,
                "signed": bool(key), "checkpoint_configured": bool(checkpoints),
                "notice": "Frühere Audit-Einträge sind nicht vollständig rekonstruierbar. Kein WORM-Speicher."}

    @m.app.get("/api/history/{area}/{record_id}")
    def record_history(area: str, record_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                       db: Session = Depends(m.get_scoped_db), user=Depends(m.current_user)):
        access(db, user, area)
        rows = db.execute(select(revisions).where(
            revisions.c.area == area, revisions.c.record_id == record_id,
        ).order_by(revisions.c.id.desc())).mappings()
        result = []
        for row in rows:
            try:
                visible(db, user, row)
            except HTTPException:
                continue
            result.append(dict(row))
        if area == "documents":
            for row in db.execute(select(provenance).where(provenance.c.record_id == record_id).order_by(provenance.c.id.desc())).mappings():
                try:
                    result.append(revision(db, user, area, record_id, -row["id"]))
                except HTTPException:
                    continue
        return {"revisions": result[offset:offset + limit], "has_more": len(result) > offset + limit,
                "signed": bool(key), "checkpoint_configured": bool(checkpoints),
                "notice": "Vor dem Historien-Stichtag sind Zustände nicht rekonstruierbar. Kein WORM-Speicher."}

    class RestoreInput(BaseModel):
        expected_revision_id: int

    def restore_state(db, user, area, row):
        state = row["state"]
        if state is None:
            raise HTTPException(409, "Löschmarkierungen können nicht wiederhergestellt werden; wählen Sie den vorherigen Zustand")
        if area == "documents":
            state = {"storage_type": "local", "onedrive_drive_id": None,
                     "onedrive_item_id": None, "onedrive_url": None, **state}
        if area == "offers":
            state = {"offer_date": "", "binding_until": "", **state}
        if area == "items":
            state = {"number": None, "creation_date": state["created_at"][:10], "contractor_id": None,
                     "contractor_contact_name": "", "contractor_contact_phone": "", **state}
        if area == "events":
            state = {"work_item_number": None, "report_detail": "ausführlich", **state}
        if area == "agenda":
            state = {"dated_notes": [], **state}
        if area == "resolutions":
            state = {"work_item_numbers": [], **state}
        if area == "contractors":
            state = {"contact_email": "", **state}
        if area == "units":
            state = {"ownership_share_denominator": None, "cellar": "", "notes": "", "owner_address": "", "tenant_address": "",
                     "owner_contact_id": None, "tenant_contact_id": None, **state}
            for prefix in ("owner", "tenant"):
                if state.get(f"{prefix}_contact_ids") is None:
                    primary = state[f"{prefix}_contact_id"]
                    state[f"{prefix}_contact_ids"] = [primary] if primary is not None else []
        record_id = row["record_id"]
        if area == "projects":
            state = {"document_ids": [], **state}
        model = models[area]
        if issubclass(model, m.HasWorkItems):
            state = {"work_item_ids": [], **state}
        allowed = {"id", *fields[area].split()}
        if area != "communities":
            allowed.add("created_at")
        if area not in {"communities", "contractors"}:
            allowed.add("community_id")
        if area in links:
            allowed.add("document_ids")
        if area == "contractors":
            allowed.add("community_ids")
        if area == "documents":
            allowed.add("content_sha256")
        if set(state) != allowed or state["id"] != record_id:
            raise HTTPException(409, "Unvollständiges oder inkompatibles Historienformat")
        if area != "communities":
            m.validate_community_ids(db, tenant_ids(area, state))
        existing = db.get(model, record_id)
        if existing:
            current_tenants = tenant_ids(area, snapshot(db, area, obj=existing))
            if area != "communities" and db.info["community_id"] not in current_tenants:
                raise HTTPException(409, "Die ID ist bereits in einer anderen WEG vergeben")
        try:
            if area in schemas:
                schema = schemas[area]
                schema.model_validate({name: value for name, value in state.items() if name in schema.model_fields})
            if area == "communities":
                data = {name: value for name, value in state["data"].items()
                        if name in m.CommunityInput.model_fields}
                m.CommunityInput.model_validate({**data, "name": state["name"]})
            created = datetime.fromisoformat(state["created_at"]) if "created_at" in state else None
        except (ValidationError, TypeError, ValueError) as exc:
            raise HTTPException(409, "Historischer Zustand ist mit dem aktuellen Schema nicht vereinbar") from exc
        documents = None
        if area in links:
            documents = [db.get(m.Document, value) for value in state["document_ids"]]
            if any(doc is None or doc.community_id != state["community_id"] for doc in documents):
                raise HTTPException(409, "Verknüpfte Dokumente fehlen oder gehören zu einer anderen WEG")
        if area in {"items", "offers", "warranties"} and state["contractor_id"] is not None:
            contractor = db.get(m.Contractor, state["contractor_id"])
            if contractor is None or state["community_id"] not in contractor.community_ids:
                raise HTTPException(409, "Verknüpfte Firma fehlt oder gehört zu einer anderen WEG")
        if area == "items":
            m.validate_work_item(db, user, m.WorkItemInput.model_validate(state), existing)
        if area == "units":
            for field, kind in (("owner_contact_ids", "owners"), ("tenant_contact_ids", "tenants")):
                if state[field[:-1]] != (state[field][0] if state[field] else None):
                    raise HTTPException(409, "Inkonsistente Kontaktzuordnung im Historienstand.")
                for contact_id in state[field]:
                    contact = db.get(m.AddressContact, contact_id)
                    if contact is None or contact.community_id != state["community_id"] or contact.kind != kind or contact.deleted:
                        raise HTTPException(409, "Verknüpfter Adressbuchkontakt fehlt oder gehört zu einer anderen WEG.")
        if area == "resolutions":
            m.validate_resolution_links(db, user, m.ResolutionInput.model_validate(state), existing)
        if area == "events" and state["work_item_number"]:
            linked = db.scalar(m.scoped_query(db, m.WorkItem).where(m.WorkItem.number == state["work_item_number"]))
            if linked is None:
                raise HTTPException(409, "Der verknüpfte Vorgang fehlt in dieser WEG.")
        if issubclass(model, m.HasWorkItems):
            linked_items = [db.get(m.WorkItem, value) for value in state["work_item_ids"]]
            communities = tenant_ids(area, state)
            if any(item is None or item.community_id not in communities for item in linked_items):
                raise HTTPException(409, "Verknüpfte Vorgänge fehlen oder gehören zu einer anderen WEG")
        if area == "meetings":
            from .record_links import models as linked_models, visible
            available = linked_models(m)
            meeting_links = state["linked_records"]
            if not isinstance(meeting_links, dict):
                raise HTTPException(409, "Ungültige Besprechungsverknüpfungen im Historienstand")
            count = 0
            for target_area, ids in meeting_links.items():
                if target_area not in available or target_area in {"meetings", "items"} or not isinstance(ids, list):
                    raise HTTPException(409, "Ungültige Besprechungsverknüpfung im Historienstand")
                if any(type(value) is not int or value <= 0 for value in ids) or len(ids) != len(set(ids)):
                    raise HTTPException(409, "Ungültige Besprechungsverknüpfung im Historienstand")
                count += len(ids)
                for target_id in ids:
                    target = db.get(available[target_area], target_id)
                    belongs = (target is not None and
                               (state["community_id"] in target.community_ids if target_area == "contractors"
                                else target.community_id == state["community_id"]))
                    if not belongs or not visible(m, db, user, target_area, target):
                        raise HTTPException(409, "Verknüpfter Eintrag fehlt oder ist nicht sichtbar")
            if count > 100:
                raise HTTPException(409, "Zu viele Besprechungsverknüpfungen im Historienstand")
        if area == "appointments" and existing and not m.can_view_appointment_activity(db, user, existing):
            raise HTTPException(403, "Keine Berechtigung für diesen Kalender")
        if area == "documents":
            if state["storage_type"] == "onedrive":
                if not all(state[name] for name in ("onedrive_drive_id", "onedrive_item_id", "onedrive_url")):
                    raise HTTPException(409, "OneDrive-Verknüpfung ist unvollständig")
            else:
                path = safe_file(state["filename"])
                if hashlib.sha256(path.read_bytes()).hexdigest() != state["content_sha256"]:
                    raise HTTPException(409, "Archivierter Dateiinhalt stimmt nicht mit der Revision überein")
        if area == "contractors":
            body = m.ContractorInput.model_validate(state)
            m.contractor_assignments(db, user, body, existing)
            meeting_communities = {meeting.community_id for meeting in db.scalars(select(m.Meeting))
                                   if record_id in (meeting.linked_records or {}).get("contractors", [])}
            if not meeting_communities.issubset(state["community_ids"]):
                raise HTTPException(409, "WEG-Zuordnung kann wegen verknüpfter Besprechungspunkte nicht entfernt werden")
            if existing and hasattr(m, "Warranty"):
                linked = set(db.scalars(select(m.Warranty.community_id).where(m.Warranty.contractor_id == existing.id)))
                if not linked.issubset(state["community_ids"]):
                    raise HTTPException(409, "WEG-Zuordnung kann wegen verknüpfter Gewährleistungen nicht entfernt werden")
        # Optional integration validator must raise on any additional cross-area
        # references (e.g. warranties) before the first mutation takes place.
        validator = getattr(m, "validate_history_restore", None)
        if validator:
            validator(db, user, area, state, existing)
        obj = model() if area == "documents" else existing or model(id=record_id)
        if area == "communities" and "reminders" in state["data"]:
            state = json.loads(_json(state))
            options = m.ReminderInput.model_validate(state["data"]["reminders"])
            members = set(db.scalars(select(m.User.id).where(
                m.User.active.is_(True),
                (m.User.role == "admin") | m.User.id.in_(select(m.CommunityMember.user_id).where(
                    m.CommunityMember.community_id == record_id)),
            )))
            groups = set(db.scalars(select(m.UserGroup.id).where(m.UserGroup.community_id == record_id))) if hasattr(m, "UserGroup") else set()
            options.user_ids = [value for value in options.user_ids if value in members]
            options.group_ids = [value for value in options.group_ids if value in groups]
            # Restoring old business data must not restart unattended delivery.
            options.enabled = False
            state["data"]["reminders"] = options.model_dump()
        for name in fields[area].split():
            value = state[name]
            if (name in {"start_date", "end_date", "document_date", "event_date", "creation_date"}
                    or area == "meetings" and name in {"meeting_date", "follow_up_date"}) and value:
                value = date.fromisoformat(value)
            setattr(obj, name, value)
        if area == "items":
            obj.updated_at = datetime.now(timezone.utc)
        if area == "documents":
            if existing:
                obj.name, obj.category = existing.name, existing.category
            obj.cached_at = None
            obj.created_at = datetime.now(timezone.utc)
            destination = m.UPLOAD_DIR / f"{uuid.uuid4().hex}{Path(obj.filename).suffix}"
            if obj.storage_type != "onedrive":
                db.info.setdefault("_history_files", []).append(destination)
                source = safe_file(obj.filename)
                obj.size_bytes = source.stat().st_size
                shutil.copyfile(source, destination)
            obj.filename = destination.name
        if created is not None and area != "documents":
            obj.created_at = created
        if area not in {"communities", "contractors"}:
            obj.community_id = state["community_id"]
        if documents is not None:
            obj.documents = documents
        if area == "contractors":
            obj.memberships = [m.ContractorCommunity(community_id=value) for value in state["community_ids"]]
            for linked_model in (m.Offer, getattr(m, "Warranty", None)):
                if linked_model:
                    for linked in db.scalars(select(linked_model).where(linked_model.contractor_id == record_id)):
                        linked.supplier = state["name"]
        db.add(obj)
        db.info["_history_actor"] = user.email
        db.commit()
        return {"id": obj.id, "restored_revision_id": row["id"], "verification": verify(db)}

    @m.app.post("/api/history/{area}/{record_id}/{revision_id}/restore")
    def restore(area: str, record_id: int, revision_id: int, body: RestoreInput,
                db: Session = Depends(m.get_scoped_db), user=Depends(m.require_roles("admin"))):
        db.connection().execute(update(head).where(head.c.id == 1).values(digest=head.c.digest))
        row = revision(db, user, area, record_id, revision_id)
        entries = record_history(area, record_id, 0, 1, db, user)["revisions"]
        latest = entries[0]["id"] if entries else None
        if latest != body.expected_revision_id:
            raise HTTPException(409, "Datensatz wurde inzwischen geändert; Historie neu laden")
        proof = verify(db)
        if not proof["chain_valid"] or (proof["checkpoint_configured"] and not proof["checkpoint_valid"]):
            raise HTTPException(409, "Historienkette oder externe Prüfpunkte sind nicht gültig; Wiederherstellung gesperrt")
        return restore_state(db, user, area, row)

    @m.app.get("/api/documents/{document_id}/versions")
    def document_versions(document_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                          db: Session = Depends(m.get_scoped_db), user=Depends(m.current_user)):
        return record_history("documents", document_id, offset, limit, db, user)

    @m.app.get("/api/documents/{document_id}/versions/{revision_id}/download")
    def version_download(document_id: int, revision_id: int, preview: bool = False,
                         db: Session = Depends(m.get_scoped_db), user=Depends(m.current_user)):
        row = revision(db, user, "documents", document_id, revision_id)
        state = row["state"]
        if not state:
            raise HTTPException(404, "Diese Revision enthält keine Datei")
        if state.get("storage_type") == "onedrive":
            raise HTTPException(404, "OneDrive-Dateien werden bei aktueller Anzeige geladen und nicht als Version archiviert")
        path = safe_file(state["filename"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != state["content_sha256"]:
            raise HTTPException(409, "Archivierter Dateiinhalt stimmt nicht mit der Revision überein")
        media_type = m.PREVIEW_TYPES.get(path.suffix.lower())
        if preview and not media_type:
            raise HTTPException(415, "Keine Browser-Vorschau für diesen Dateityp")
        return FileResponse(
            path, media_type=media_type or "application/octet-stream",
            filename=state["original_filename"] or state["name"] + path.suffix,
            content_disposition_type="inline" if preview else "attachment",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @m.app.post("/api/documents/{document_id}/versions", status_code=201)
    async def upload_version(document_id: int, version: str = Query(..., min_length=1, max_length=30),
                             document_date: date | None = None, file: UploadFile = File(...),
                             db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("documents", "edit"))):
        obj = m.scoped_record(db, m.Document, document_id)
        if not obj:
            raise HTTPException(404, "Dokument nicht gefunden")
        extension = Path(file.filename or "").suffix.lower()
        if extension not in m.ALLOWED_EXTENSIONS:
            raise HTTPException(400, "Dateityp nicht unterstützt")
        destination = m.UPLOAD_DIR / f"{uuid.uuid4().hex}{extension}"
        limit_bytes = document_upload_bytes(db)
        try:
            size = 0
            with destination.open("xb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit_bytes:
                        raise HTTPException(413, document_size_error(limit_bytes))
                    output.write(chunk)
            if size == 0:
                raise HTTPException(400, "Leere Datei ist nicht zulässig")
            db.info.setdefault("_history_files", []).append(destination)
            obj = m.Document(
                community_id=obj.community_id, name=obj.name, category=obj.category, notes=obj.notes,
            )
            db.add(obj)
            obj.filename = destination.name
            obj.original_filename = Path((file.filename or "").replace("\\", "/")).name[:255]
            obj.content_type = m.PREVIEW_TYPES.get(extension, "application/octet-stream")
            obj.storage_type = "local"
            obj.onedrive_drive_id = None
            obj.onedrive_item_id = None
            obj.onedrive_url = None
            obj.cached_at = None
            obj.size_bytes = size
            obj.version = version
            obj.document_date = document_date
            obj.uploaded_by = user.email
            obj.created_at = datetime.now(timezone.utc)
            db.info["_history_actor"] = user.email
            db.commit()
        except Exception:
            db.rollback()
            destination.unlink(missing_ok=True)
            raise
        finally:
            await file.close()
        return {"id": obj.id, "version": obj.version, "verification": verify(db)}

    def export_document_versions(db, user):
        """Return (JSON-compatible package, [(physical_path, archive_path)]).

        Includes deleted documents. Source chains are provenance, not a claim
        that the original database or signing key has been independently trusted.
        """
        access(db, user, "documents")
        versions = []
        paths = {}
        total = 0
        rows = db.execute(select(revisions).where(revisions.c.area == "documents").order_by(revisions.c.id)).mappings()
        for row in rows:
            if not row["state"]:
                continue
            try:
                visible(db, user, row)
            except HTTPException:
                continue
            state = row["state"]
            if state.get("storage_type") == "onedrive":
                continue
            path = safe_file(state["filename"])
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if checksum != state["content_sha256"]:
                raise HTTPException(409, "Archivierter Dateiinhalt wurde verändert")
            archive_path = f"history/{checksum}{path.suffix.lower()}"
            if archive_path not in paths:
                total += path.stat().st_size
                if total > 240 * 1024 * 1024:
                    raise HTTPException(413, "Dokumenthistorie überschreitet die Exportgrenze")
                paths[archive_path] = path
            versions.append(ArchivedDocumentVersion(
                source_revision_id=row["id"], source_record_id=row["record_id"],
                source_metadata={name: row[name] for name in ("actor", "action", "created_at", "digest", "previous_hash", "signed")},
                state=state, path=archive_path, sha256=checksum, size=path.stat().st_size,
            ))
            if len(versions) > 10000:
                raise HTTPException(413, "Dokumenthistorie überschreitet 10.000 Versionen")
        # Keep prior import provenance across a subsequent WEG export.
        for row in db.execute(select(provenance).where(provenance.c.community_id == db.info["community_id"])).mappings():
            imported = revision(db, user, "documents", row["record_id"], -row["id"])
            state = imported["state"]
            if state.get("storage_type") == "onedrive":
                continue
            path = safe_file(state["filename"])
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            if checksum != state["content_sha256"]:
                raise HTTPException(409, "Importierte Archivdatei wurde verändert")
            archive_path = f"history/{checksum}{path.suffix.lower()}"
            if archive_path not in paths:
                total += path.stat().st_size
                paths[archive_path] = path
            versions.append(ArchivedDocumentVersion(
                source_revision_id=-row["id"], source_record_id=row["record_id"],
                source_metadata={"prior_import": imported["source_provenance"], "local_anchor": imported["digest"]},
                state=state, path=archive_path, sha256=checksum, size=path.stat().st_size,
            ))
            if len(versions) > 10000 or total > 240 * 1024 * 1024:
                raise HTTPException(413, "Dokumenthistorie überschreitet die Exportgrenze")
        if total > 240 * 1024 * 1024 or len(versions) > 10000:
            raise HTTPException(413, "Dokumenthistorie überschreitet die Exportgrenze")
        package = DocumentHistoryArchive(versions=versions).model_dump(mode="json")
        return package, [(path, name) for name, path in paths.items()]

    def validate_document_versions(package):
        """Validate metadata before opening/writing files; returns parsed package."""
        try:
            parsed = DocumentHistoryArchive.model_validate(package)
            expected = {"id", "community_id", "created_at", "content_sha256", *fields["documents"].split()}
            paths = {}
            for version in parsed.versions:
                state = version.state
                state.setdefault("storage_type", "local")
                state.setdefault("onedrive_drive_id", None)
                state.setdefault("onedrive_item_id", None)
                state.setdefault("onedrive_url", None)
                state.setdefault("work_item_ids", [])
                if set(state) != expected or state["id"] != version.source_record_id:
                    raise ValueError("invalid document snapshot")
                if type(state["community_id"]) is not int or state["community_id"] <= 0:
                    raise ValueError("invalid community")
                if any(not isinstance(state[name], str) for name in ("filename", "created_at", "content_type", "uploaded_by")):
                    raise ValueError("invalid metadata type")
                if state["original_filename"] is not None and not isinstance(state["original_filename"], str):
                    raise ValueError("invalid original filename")
                if "\r" in state["content_type"] or "\n" in state["content_type"]:
                    raise ValueError("invalid content type")
                m.DocumentInput.model_validate({name: state[name] for name in m.DocumentInput.model_fields if name in state})
                datetime.fromisoformat(state["created_at"])
                if state["content_sha256"] != version.sha256 or not version.path.startswith(f"history/{version.sha256}."):
                    raise ValueError("invalid file digest")
                extension = Path(version.path).suffix.lower()
                if extension not in m.ALLOWED_EXTENSIONS or Path(state["filename"]).suffix.lower() != extension:
                    raise ValueError("invalid file extension")
                if any(len(str(state[name] or "")) > limit for name, limit in
                       (("filename", 80), ("original_filename", 255), ("content_type", 120), ("uploaded_by", 255))):
                    raise ValueError("invalid metadata length")
                if version.path in paths and paths[version.path] != (version.sha256, version.size):
                    raise ValueError("conflicting archive descriptor")
                paths[version.path] = (version.sha256, version.size)
            if sum(size for _, size in paths.values()) > 240 * 1024 * 1024:
                raise ValueError("archive too large")
            return parsed
        except (ValidationError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(400, "Ungültige Dokumenthistorie im Import") from exc

    def import_document_versions(db, user, package, document_id_map, read_file, work_item_id_map=None):
        """Stage provenance atomically in caller transaction; never commits.

        read_file(archive_path) returns bytes from the already validated ZIP.
        document_id_map is old->new IDs; missing/deleted source IDs receive reserved
        local IDs, returned in the map, without creating current Document records.
        Parent must rollback on failure; new files are removed by rollback events.
        """
        parsed = validate_document_versions(package)
        if user.role != "admin":
            raise HTTPException(403, "Nur Administratoren dürfen Dokumenthistorien importieren")
        db.connection().execute(update(head).where(head.c.id == 1).values(digest=head.c.digest))
        m.validate_community_ids(db, [db.info["community_id"]])
        mapping = dict(document_id_map)
        for old, new in mapping.items():
            obj = db.get(m.Document, new)
            if obj is None or obj.community_id != db.info["community_id"]:
                raise HTTPException(400, "Dokumentzuordnung gehört nicht zur Import-WEG")
        maximum = max(
            db.scalar(select(func.max(m.Document.id))) or 0,
            db.scalar(select(func.max(revisions.c.record_id)).where(revisions.c.area == "documents")) or 0,
            db.scalar(select(func.max(provenance.c.record_id))) or 0,
        )
        files = {}
        count = 0
        try:
            for version in parsed.versions:
                if version.source_record_id not in mapping:
                    maximum += 1
                    mapping[version.source_record_id] = maximum
                if version.path not in files:
                    content = read_file(version.path)
                    if not isinstance(content, bytes) or len(content) != version.size or hashlib.sha256(content).hexdigest() != version.sha256:
                        raise HTTPException(400, "Archivierte Dokumentdatei stimmt nicht mit der Prüfsumme überein")
                    destination = m.UPLOAD_DIR / f"{uuid.uuid4().hex}{Path(version.path).suffix}"
                    db.info.setdefault("_history_files", []).append(destination)
                    with destination.open("xb") as output:
                        output.write(content)
                    files[version.path] = destination.name
                state = {**version.state, "id": mapping[version.source_record_id],
                         "community_id": db.info["community_id"], "filename": files[version.path]}
                if work_item_id_map is not None:
                    state["work_item_ids"] = [work_item_id_map[value] for value in state.get("work_item_ids", [])
                                              if value in work_item_id_map]
                imported_payload = {
                    "state": state,
                    "source": {"record_id": version.source_record_id, "revision_id": version.source_revision_id,
                               "metadata": version.source_metadata, "original_state": version.state,
                               "verified_original_signature": False},
                }
                result = db.connection().execute(provenance.insert().values(
                    record_id=state["id"], community_id=db.info["community_id"], payload=imported_payload,
                ))
                provenance_id = result.inserted_primary_key[0]
                checksum = hashlib.sha256(_json(imported_payload).encode()).hexdigest()
                db.info.setdefault("_history_imports", []).append((
                    "_document_import", provenance_id, {"provenance_sha256": checksum},
                    [db.info["community_id"]], "import-provenance",
                ))
                count += 1
            db.info["_history_actor"] = user.email
            return {"document_id_map": mapping, "versions_imported": count,
                    "notice": "Importierte Herkunftsangaben; ursprüngliche Signaturen wurden nicht verifiziert."}
        except Exception:
            # Transaction ownership remains with data_transfer; do not commit or
            # roll back unrelated parent work here.
            raise

    return {"export_document_versions": export_document_versions, "validate_document_versions": validate_document_versions, "import_document_versions": import_document_versions}
