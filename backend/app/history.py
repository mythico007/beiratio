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
import threading
from types import SimpleNamespace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Column, Integer, JSON, String, Table, event, func, select, update
from sqlalchemy.orm import Session
from .document_limits import MAX_DOCUMENT_BYTES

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

    from . import history_routes
    routes = history_routes.register_routes(m, SimpleNamespace(access=access, checkpoints=checkpoints, digest=digest, fields=fields, head=head, key=key, links=links, models=models, payload=payload, provenance=provenance, revision=revision, revisions=revisions, rollback=rollback, safe_file=safe_file, schemas=schemas, snapshot=snapshot, tenant_ids=tenant_ids, verify=verify, visible=visible))
    export_document_versions = routes["export_document_versions"]
    validate_document_versions = routes["validate_document_versions"]
    import_document_versions = routes["import_document_versions"]

    service = {
        "revisions": revisions, "head": head, "verify": verify,
        "fields": fields, "models": models, "snapshot": snapshot,
        "provenance": provenance, "export_document_versions": export_document_versions,
        "validate_document_versions": validate_document_versions,
        "import_document_versions": import_document_versions,
    }
    m.history_service = service
    return service
