"""Transactional record snapshots; HMAC integrity is not WORM storage.

Call register(main_module) after defining the application's models and routes.
AUDIT_SIGNING_KEY must be independent of SECRET_KEY. AUDIT_CHECKPOINT_DIR must
point to separately managed storage; files are created exclusively, never replaced.
Existing audit_logs cannot reconstruct states preceding this module's cutover.
Bulk SQL/imports bypass ORM events and must explicitly preserve/export these tables.
"""
import hashlib
import hmac
import json
import logging
import os
import shutil
import threading
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Boolean, Column, Integer, JSON, String, Table, event, func, select, update
from sqlalchemy.orm import Session
from .document_limits import MAX_DOCUMENT_BYTES, document_upload_bytes, document_size_error

logger = logging.getLogger(__name__)


class ArchivedDocumentVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_revision_id: int
    source_record_id: int = Field(gt=0)
    source_metadata: dict[str, Any]
    state: dict[str, Any]
    path: str = Field(pattern=r"^history/[a-f0-9]{64}\.(pdf|docx|xlsx|jpg|jpeg|png)$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(ge=0, le=MAX_DOCUMENT_BYTES)


class DocumentHistoryArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str = Field(default="beiratio-document-history-v1", pattern=r"^beiratio-document-history-v1$")
    versions: list[ArchivedDocumentVersion] = Field(default_factory=list, max_length=10000)
    notice: str = "Quellhistorie ist Herkunftsmetadatum, keine verifizierte lokale Signatur."

def _json(value: Any) -> str:
    def encode(item):
        if isinstance(item, datetime):
            return (item if item.tzinfo else item.replace(tzinfo=timezone.utc)).isoformat()
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, Decimal):
            return str(item)
        raise TypeError(f"Unsupported history value: {type(item).__name__}")
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=encode)


def register(m):
    if getattr(m, "history_service", None):
        return m.history_service
    key = os.environ.get("AUDIT_SIGNING_KEY", "")
    local_key = Path(".beiratio-audit-key")
    if not key and os.environ.get("APP_ENV") != "production" and local_key.is_file():
        key = local_key.read_text(encoding="ascii").strip()
        if len(key) < 32:
            raise RuntimeError("Local .beiratio-audit-key is invalid; restore the original key from backup")
    if os.environ.get("APP_ENV") == "production" and len(key) < 32:
        raise RuntimeError("AUDIT_SIGNING_KEY must contain at least 32 characters in production")
    directory = os.environ.get("AUDIT_CHECKPOINT_DIR", "")
    if not directory and os.environ.get("APP_ENV") != "production" and local_key.is_file():
        directory = "audit-checkpoints"
    checkpoints = Path(directory).resolve() if directory else None
    if checkpoints and (checkpoints == m.UPLOAD_DIR.resolve() or m.UPLOAD_DIR.resolve() in checkpoints.parents):
        raise RuntimeError("AUDIT_CHECKPOINT_DIR must be separate from UPLOAD_DIR")
    revisions = Table(
        "record_history", m.Base.metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("area", String(40), nullable=False, index=True),
        Column("record_id", Integer, nullable=False, index=True),
        Column("community_ids", JSON, nullable=False),
        Column("state", JSON, nullable=True),
        Column("action", String(40), nullable=False),
        Column("actor", String(255), nullable=False),
        Column("created_at", String(50), nullable=False),
        Column("previous_hash", String(64), nullable=False),
        Column("digest", String(64), nullable=False),
        Column("signed", Boolean, nullable=False),
        Column("checkpoint", Boolean, nullable=False),
        sqlite_autoincrement=True,
    )
    head = Table(
        "record_history_head", m.Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("revision_id", Integer, nullable=False),
        Column("digest", String(64), nullable=False),
    )
    provenance = Table(
        "document_history_provenance", m.Base.metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("record_id", Integer, nullable=False, index=True),
        Column("community_id", Integer, nullable=False, index=True),
        Column("payload", JSON, nullable=False),
        sqlite_autoincrement=True,
    )
    fields = {
        "items": "title category status priority assignee due_date description number creation_date contractor_id contractor_contact_name contractor_contact_phone",
        "resolutions": "number title meeting_date status text work_item_numbers",
        "offers": "supplier contractor_id subject amount offer_date binding_until status details",
        "inspections": "object_name inspection_type due_date provider status notes",
        "projects": "title description status assignee implementing_contractor_id contractor_contact_name contractor_contact_phone start_date end_date tasks milestones",
        "events": "event_date title notes report_detail work_item_number",
        "agenda": "title description meeting_date status notes dated_notes",
        "meetings": "title description status priority creation_date meeting_date follow_up_date assignee result linked_records",
        "units": "number ownership_share ownership_share_denominator rented square_meters location cellar notes owner_name owner_email owner_phone owner_address tenant_name tenant_email tenant_phone tenant_address owner_contact_id tenant_contact_id owner_contact_ids tenant_contact_ids",
        "appointments": "event_key calendar_key title start end description",
        "documents": "name category version filename original_filename content_type uploaded_by document_date notes storage_type onedrive_drive_id onedrive_item_id onedrive_url",
        "contractors": "name trade trades services contact_person phone mobile website email contact_email street postal_code city important inactive notes",
        "communities": "name data",
    }
    models = {
        "items": m.WorkItem, "resolutions": m.Resolution, "offers": m.Offer,
        "inspections": m.Inspection, "projects": m.Project, "documents": m.Document,
        "contractors": m.Contractor, "communities": m.CommunityRecord,
        "events": m.EventNote,
        "agenda": m.AgendaItem,
        "meetings": m.Meeting,
        "units": m.CommunityUnit,
        "appointments": m.AppointmentActivity,
    }
    schemas = {
        "items": m.WorkItemInput, "resolutions": m.ResolutionInput, "offers": m.OfferInput,
        "inspections": m.InspectionInput, "projects": m.ProjectInput,
        "documents": m.DocumentInput, "contractors": m.ContractorInput,
        "events": m.EventNoteInput,
        "agenda": m.AgendaItemInput,
        "meetings": m.MeetingInput,
        "units": m.UnitInput,
        "appointments": m.AppointmentActivityInput,
    }
    links = {
        "items": m.work_item_documents, "resolutions": m.resolution_documents,
        "offers": m.offer_documents, "inspections": m.inspection_documents, "projects": m.project_documents,
    }
    if hasattr(m, "Warranty"):
        fields["warranties"] = "title object_name supplier contractor_id start_date end_date status notes assignee"
        models["warranties"] = m.Warranty
        schemas["warranties"] = m.WarrantyInput
        links["warranties"] = m.warranty_documents
    for area, model in models.items():
        if issubclass(model, m.HasWorkItems):
            fields[area] += " work_item_ids"
    lock = threading.RLock()
    health = {"last_checkpoint_error": None}

    def tenant_ids(area, state):
        if area == "contractors":
            return state["community_ids"]
        return [state["id"] if area == "communities" else state["community_id"]]

    def snapshot(db, area, obj=None, old_id=None):
        model = models[area]
        names = ["id", *fields[area].split()]
        if area != "communities":
            names.append("created_at")
        if area not in {"communities", "contractors"}:
            names.append("community_id")
        if old_id is not None:
            row = db.connection().execute(select(model.__table__).where(model.id == old_id)).mappings().first()
            if row is None:
                return None
            state = {name: row[name] for name in names}
            if area in links:
                table = links[area]
                state["document_ids"] = sorted(db.connection().scalars(select(table.c.document_id).where(table.c.record_id == old_id)))
            if area == "contractors":
                table = m.ContractorCommunity.__table__
                state["community_ids"] = sorted(db.connection().scalars(select(table.c.community_id).where(table.c.contractor_id == old_id)))
        else:
            state = {name: getattr(obj, name) for name in names}
            if area in links:
                state["document_ids"] = sorted(obj.document_ids)
            if area == "contractors":
                state["community_ids"] = sorted(obj.community_ids)
        if area == "documents":
            name = state["filename"]
            path = (m.UPLOAD_DIR / name).resolve()
            safe = path.parent == m.UPLOAD_DIR.resolve() and "/" not in name and "\\" not in name
            state["content_sha256"] = (
                hashlib.sha256(path.read_bytes()).hexdigest()
                if state["storage_type"] != "onedrive" and safe and path.is_file() else None
            )
        if area == "communities":
            state["data"] = {
                name: value for name, value in state["data"].items()
                if name in m.CommunityInput.model_fields or name == "active"
            }
        return json.loads(_json(state))

    def relevant(db):
        return db.get_bind() is m.engine

    def before_flush(db, *_):
        if not relevant(db):
            return
        pending = []
        seen = set()
        candidates = list(db.new) + list(db.dirty) + list(db.deleted)
        if any(isinstance(obj, tuple(models.values())) for obj in candidates):
            db.connection().execute(update(head).where(head.c.id == 1).values(digest=head.c.digest))
        # Membership edits must also snapshot their contractor.
        for member in candidates[:]:
            if isinstance(member, m.ContractorCommunity) and member.contractor_id:
                contractor = db.get(m.Contractor, member.contractor_id)
                if contractor:
                    candidates.append(contractor)
        for obj in candidates:
            area = next((name for name, model in models.items() if isinstance(obj, model)), None)
            if not area or id(obj) in seen:
                continue
            seen.add(id(obj))
            is_new = obj in db.new
            if is_new and obj.id is None:
                # SQLite's default rowid allocator reuses the highest deleted ID.
                # Reserve monotonically increasing identities from both stores.
                live_max = db.connection().scalar(select(func.max(models[area].id))) or 0
                history_max = db.connection().scalar(select(func.max(revisions.c.record_id)).where(revisions.c.area == area)) or 0
                if area == "documents":
                    history_max = max(history_max, db.connection().scalar(select(func.max(provenance.c.record_id))) or 0)
                reserved = db.info.setdefault("_history_reserved_ids", {})
                obj.id = max(live_max, history_max, reserved.get(area, 0)) + 1
                reserved[area] = obj.id
            old = None if is_new else snapshot(db, area, old_id=obj.id)
            pending.append((area, obj, old, obj in db.deleted))
        if pending:
            db.info.setdefault("_history_flushing", []).extend(pending)

    def after_flush(db, *_):
        if not relevant(db):
            return
        for area, obj, old, deleted in db.info.pop("_history_flushing", []):
            new = None if deleted else snapshot(db, area, obj=obj)
            if old != new:
                db.info.setdefault("_history_changes", []).append((area, obj.id, old, new))

    def digest(payload):
        data = _json(payload).encode("utf-8")
        return hmac.new(key.encode(), data, hashlib.sha256).hexdigest() if key else hashlib.sha256(data).hexdigest()

    def payload(row):
        return {name: row[name] for name in revisions.c.keys() if name != "digest"}

    def append(db, area, record_id, state, tenants, action, last, actor):
        connection = db.connection()
        current = connection.execute(select(head).where(head.c.id == 1)).mappings().first()
        previous = current["digest"] if current else ""
        next_id = current["revision_id"] + 1 if current else 1
        row = {
            "id": next_id, "area": area, "record_id": record_id, "state": state,
            "community_ids": sorted(tenants), "action": action, "actor": actor,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "previous_hash": previous, "signed": bool(key), "checkpoint": last,
        }
        row["digest"] = digest(row)
        connection.execute(revisions.insert().values(**row))
        values = {"revision_id": next_id, "digest": row["digest"]}
        if current:
            connection.execute(update(head).where(head.c.id == 1).values(**values))
        else:
            connection.execute(head.insert().values(id=1, **values))
        if last:
            db.info["_history_proof"] = {"id": next_id, "digest": row["digest"], "signed": bool(key)}

    def before_commit(db):
        if not relevant(db):
            return
        db.flush()
        changes = db.info.pop("_history_changes", [])
        imported = db.info.pop("_history_imports", [])
        if not changes and not imported:
            return
        # Lock the durable head before deriving sequence IDs. SQLite serializes
        # writers; other databases take a row lock on this UPDATE.
        with lock:
            db.connection().execute(update(head).where(head.c.id == 1).values(digest=head.c.digest))
            entries = []
            if db.connection().scalar(select(head.c.id).where(head.c.id == 1)) is None:
                entries.append(("_cutover", 0, {"notice": "Vorherige Audit-Einträge enthalten keine vollständig rekonstruierbaren Zustände."}, [], "cutover"))
            for area, record_id, old, new in changes:
                if old:
                    entries.append((area, record_id, old, tenant_ids(area, old), "before"))
                entries.append((area, record_id, new, tenant_ids(area, new or old), "delete" if new is None else "create" if old is None else "update"))
            entries.extend(imported)
            for index, entry in enumerate(entries):
                append(db, *entry, index == len(entries) - 1, db.info.get("_history_actor", "system"))

    def write_checkpoint(proof):
        if not checkpoints:
            health["last_checkpoint_error"] = "AUDIT_CHECKPOINT_DIR ist nicht konfiguriert."
            logger.error("Audit checkpoint not written: AUDIT_CHECKPOINT_DIR is not configured")
            return
        try:
            # Deliberately do not create a missing external mount directory.
            destination = checkpoints / f"{proof['id']:020d}.json"
            with destination.open("x", encoding="utf-8") as output:
                output.write(_json(proof))
                output.flush()
                os.fsync(output.fileno())
            health["last_checkpoint_error"] = None
        except OSError as exc:
            health["last_checkpoint_error"] = f"Externer Prüfpunkt konnte nicht geschrieben werden: {type(exc).__name__}"
            logger.error("External audit checkpoint write failed after commit: %s", type(exc).__name__)

    def after_commit(db):
        if relevant(db):
            proof = db.info.pop("_history_proof", None)
            if proof:
                write_checkpoint(proof)
            db.info.pop("_history_files", None)
            db.info.pop("_history_actor", None)
            db.info.pop("_history_reserved_ids", None)

    def rollback(db, *_):
        if relevant(db):
            for path in db.info.pop("_history_files", []):
                path.unlink(missing_ok=True)
            for name in ("_history_changes", "_history_flushing", "_history_proof", "_history_actor", "_history_imports"):
                db.info.pop(name, None)
            db.info.pop("_history_reserved_ids", None)

    event.listen(Session, "before_flush", before_flush)
    event.listen(Session, "after_flush_postexec", after_flush)
    event.listen(Session, "before_commit", before_commit)
    event.listen(Session, "after_commit", after_commit)
    event.listen(Session, "after_rollback", rollback)
    original_audit = m.record_audit

    def record_audit(db, actor, *args, **kwargs):
        db.info["_history_actor"] = actor.email
        return original_audit(db, actor, *args, **kwargs)

    m.record_audit = record_audit
    original_seed = m.seed_database

    def seed_database():
        original_seed()
        # Capture the state at installation, not a fictional reconstruction from
        # old text-only audit logs. Also covers records introduced by old backups.
        with m.SessionLocal() as db:
            changes = []
            for area, model in models.items():
                known = set(db.scalars(select(revisions.c.record_id).where(revisions.c.area == area)))
                for obj in db.scalars(select(model)):
                    if obj.id not in known:
                        changes.append((area, obj.id, None, snapshot(db, area, obj=obj)))
            if changes:
                db.info["_history_changes"] = changes
                db.info["_history_actor"] = "system:cutover-baseline"
                db.commit()

    m.seed_database = seed_database

    def verify(db):
        previous = ""
        chain_valid = True
        proof_valid = bool(checkpoints)
        count = 0
        errors = []
        for row in db.execute(select(revisions).order_by(revisions.c.id)).mappings():
            count += 1
            expected = digest(payload(row))
            if row["id"] != count or row["previous_hash"] != previous or row["signed"] != bool(key) or not hmac.compare_digest(row["digest"], expected):
                chain_valid = False
                if len(errors) < 10:
                    errors.append(f"Ungültige Historienkette bei Revision {row['id']}.")
            previous = row["digest"]
            if row["checkpoint"] and checkpoints:
                try:
                    proof = json.loads((checkpoints / f"{row['id']:020d}.json").read_text(encoding="utf-8"))
                    if proof != {"id": row["id"], "digest": row["digest"], "signed": row["signed"]}:
                        raise ValueError("proof mismatch")
                except (OSError, ValueError):
                    proof_valid = False
                    if len(errors) < 10:
                        errors.append(f"Externer Prüfpunkt für Revision {row['id']} fehlt oder ist ungültig.")
        current = db.execute(select(head).where(head.c.id == 1)).mappings().first()
        if current and (current["revision_id"] != count or current["digest"] != previous):
            chain_valid = False
        if count and not current:
            chain_valid = False
        # A retained external head reveals database truncation, including an empty DB.
        if checkpoints:
            try:
                for proof_file in checkpoints.glob("*.json"):
                    if proof_file.stem.isdigit() and int(proof_file.stem) > count:
                        proof_valid = False
                        errors.append("Externer Prüfpunkt belegt eine verkürzte Datenbankhistorie.")
                        break
                if not checkpoints.is_dir():
                    proof_valid = False
            except OSError:
                proof_valid = False
        if chain_valid:
            imported_ids = set(db.scalars(select(provenance.c.id)))
            anchor_ids = set(db.scalars(select(revisions.c.record_id).where(revisions.c.area == "_document_import")))
            if imported_ids != anchor_ids:
                chain_valid = False
                errors.append("Importierte Dokumentherkunft oder ihr lokaler Signaturanker fehlt.")
            for item in db.execute(select(provenance)).mappings():
                anchor = db.execute(select(revisions.c.state).where(
                    revisions.c.area == "_document_import", revisions.c.record_id == item["id"],
                )).scalar()
                expected = hashlib.sha256(_json(item["payload"]).encode()).hexdigest()
                if not anchor or anchor.get("provenance_sha256") != expected:
                    chain_valid = False
                    errors.append("Importierte Dokumentherkunft stimmt nicht mit dem lokalen Signaturanker überein.")
                    break
        return {
            "chain_valid": chain_valid, "signed": bool(key), "checkpoint_configured": bool(checkpoints),
            "checkpoint_valid": proof_valid, "revision_count": count, "errors": errors,
            "last_checkpoint_error": health["last_checkpoint_error"], "worm": False,
            "notice": "HMAC-Prüfung und externe Prüfpunkte, kein WORM-Speicher. Vor dem Historien-Stichtag sind Zustände nicht rekonstruierbar.",
        }

    def access(db, user, area):
        if area not in models:
            raise HTTPException(404, "Unbekannter Fachbereich")
        if area == "communities":
            if user.role != "admin":
                raise HTTPException(403, "Nur Administratoren dürfen WEG-Historien lesen")
        elif not m.has_permission(db, user, area, "view"):
            raise HTTPException(403, "Keine Berechtigung für diese Historie")

    def visible(db, user, row):
        if row["area"] == "communities" and user.role == "admin":
            return
        if db.info["community_id"] not in row["community_ids"]:
            raise HTTPException(404, "Revision in dieser WEG nicht gefunden")
        accessible = {c.id for c in m.accessible_communities(db, user)}
        if not set(row["community_ids"]).issubset(accessible):
            raise HTTPException(403, "Geteilte Firmenhistorie erfordert Zugriff auf alle betroffenen WEGs")
        if row["area"] == "contractors":
            existing = db.get(m.Contractor, row["record_id"])
            if existing and not set(existing.community_ids).issubset(accessible):
                raise HTTPException(403, "Firma ist mit weiteren WEGs geteilt")
        if row["area"] == "appointments":
            state = row["state"]
            record = m.AppointmentActivity(**{key: value for key, value in state.items()
                                             if key in {"calendar_key"}}) if state else db.get(m.AppointmentActivity, row["record_id"])
            if record is None or not m.can_view_appointment_activity(db, user, record):
                raise HTTPException(403, "Keine Berechtigung für diesen Kalender")

    def revision(db, user, area, record_id, revision_id):
        access(db, user, area)
        if area == "documents" and revision_id < 0:
            imported = db.execute(select(provenance).where(
                provenance.c.id == -revision_id, provenance.c.record_id == record_id,
            )).mappings().first()
            if not imported:
                raise HTTPException(404, "Importierte Revision nicht gefunden")
            anchor = db.execute(select(revisions).where(
                revisions.c.area == "_document_import", revisions.c.record_id == imported["id"],
            )).mappings().first()
            checksum = hashlib.sha256(_json(imported["payload"]).encode()).hexdigest()
            if not anchor or anchor["state"].get("provenance_sha256") != checksum:
                raise HTTPException(409, "Importierte Herkunftsmetadaten sind nicht gültig")
            row = {
                **dict(anchor), "id": revision_id, "area": "documents", "record_id": record_id,
                "state": imported["payload"]["state"], "action": "import",
                "source_provenance": imported["payload"]["source"],
            }
            visible(db, user, row)
            return row
        row = db.execute(select(revisions).where(
            revisions.c.id == revision_id, revisions.c.area == area, revisions.c.record_id == record_id,
        )).mappings().first()
        if not row:
            raise HTTPException(404, "Revision nicht gefunden")
        visible(db, user, row)
        return row

    def safe_file(filename):
        if not filename or Path(filename).name != filename or "/" in filename or "\\" in filename:
            raise HTTPException(409, "Ungültiger archivierter Dateiname")
        path = (m.UPLOAD_DIR / filename).resolve()
        if path.parent != m.UPLOAD_DIR.resolve() or not path.is_file():
            raise HTTPException(409, "Archivierte Datei ist nicht verfügbar")
        return path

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

    service = {
        "revisions": revisions, "head": head, "verify": verify,
        "fields": fields, "models": models, "snapshot": snapshot,
        "provenance": provenance, "export_document_versions": export_document_versions,
        "validate_document_versions": validate_document_versions,
        "import_document_versions": import_document_versions,
    }
    m.history_service = service
    return service
