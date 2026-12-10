from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import uuid
import asyncio
import contextlib
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import PyJWTError as JWTError
from pydantic import AliasChoices, BaseModel, ConfigDict, EmailStr, Field, HttpUrl, PositiveInt, TypeAdapter, ValidationError, field_validator, model_validator
from sqlalchemy import JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Table, Text, UniqueConstraint, create_engine, delete, func, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker
from sqlalchemy.exc import IntegrityError
from .calendar_feed import CalendarFeedError, calendar_events, validate_feed_url
from .messaging import ReminderInput
from .work_item_links import HasWorkItems, WorkItemLinksInput, RecordLinksInput, record_values
from .document_limits import DEFAULT_DOCUMENT_MIB, DocumentUploadSettings, document_upload_mib, document_upload_bytes, document_size_error


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./beiratio.db")
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    if os.getenv("APP_ENV") == "production":
        raise RuntimeError("SECRET_KEY must be set in production")
    local_key = Path(".beiratio-secret")
    try:
        descriptor = os.open(local_key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        SECRET_KEY = local_key.read_text(encoding="ascii").strip()
    else:
        SECRET_KEY = secrets.token_urlsafe(48)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(SECRET_KEY)
    if len(SECRET_KEY) < 32:
        raise RuntimeError("Local .beiratio-secret is invalid; restore the original key from backup")
ALGORITHM = "HS256"
TOKEN_MINUTES = int(os.getenv("TOKEN_MINUTES", "480"))
REMEMBER_ME_DAYS = int(os.getenv("REMEMBER_ME_DAYS", "30"))
if not 1 <= REMEMBER_ME_DAYS <= 3650:
    raise RuntimeError("REMEMBER_ME_DAYS must be between 1 and 3650")
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
BRANDING_LOGO = UPLOAD_DIR / "branding-logo.png"
MAX_BRANDING_LOGO_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = DEFAULT_DOCUMENT_MIB * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".jpg", ".jpeg", ".png"}
from .constants import *  # noqa: F401,F403

engine_options: dict[str, Any] = {"pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False}
engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


from .models import (
    Base, work_item_documents, resolution_documents, offer_documents,
    inspection_documents, project_documents, HasDocuments, CommunityRecord,
    CommunityDeleteExportReceipt, CommunityMember, ContractorCommunity, ContractorContact,
    CommunityOwned, User, DashboardPreference, NavigationPreference,
    ColumnPreference, WorkItem, Project, Document,
    Resolution, Offer, Inspection, Meter,
    MeterReading, MeterReadingPhoto, MeterAlertRule, Contractor, AuditLog,
    AppSetting,
)


from .schemas import *  # noqa: F401,F403


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    try:
        salt_hex, digest_hex = password_hash.split("$", 1)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 310_000)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def serialize_user(user: User) -> dict[str, Any]:
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "active": user.active,
            "community_ids": [membership.community_id for membership in user.memberships]}


security = HTTPBearer(auto_error=False)


def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if not credentials:
        raise HTTPException(status_code=401, detail="Anmeldung erforderlich")
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload["sub"])
    except (JWTError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Sitzung ungültig oder abgelaufen")
    user = db.get(User, user_id)
    if not user or not user.active or payload.get("version", 0) != user.token_version:
        raise HTTPException(status_code=401, detail="Benutzer nicht verfügbar")
    enforce_mfa_session(db, user, payload, request)
    return user


def accessible_communities(db: Session, user: User):
    query = select(CommunityRecord)
    if user.role != "admin":
        query = query.where(CommunityRecord.id.in_([membership.community_id for membership in user.memberships]))
    communities = list(db.scalars(query.order_by(CommunityRecord.name, CommunityRecord.id)))
    if user.role != "admin":
        communities = [community for community in communities if (community.data or {}).get("active", True) is not False]
    configured_order = read_setting(db, "community_order", [])
    positions = {community_id: index for index, community_id in enumerate(configured_order)}
    return sorted(communities, key=lambda community: (
        positions.get(community.id, len(positions)), community.name.casefold(), community.id,
    ))


def get_scoped_db(
    db: Session = Depends(get_db), user: User = Depends(current_user),
    x_community_id: int | None = Header(default=None),
):
    communities = accessible_communities(db, user)
    community_id = x_community_id if x_community_id is not None else (communities[0].id if communities else None)
    if community_id is None or community_id not in {community.id for community in communities}:
        raise HTTPException(status_code=403, detail="Kein Zugriff auf diese WEG")
    db.info["community_id"] = community_id
    return db


def scoped_query(db: Session, model):
    community_id = db.info["community_id"]
    if model is Contractor:
        return select(Contractor).where(Contractor.id.in_(
            select(ContractorCommunity.contractor_id).where(ContractorCommunity.community_id == community_id)
        ))
    return select(model).where(model.community_id == community_id)


def scoped_record(db: Session, model, record_id: int):
    return db.scalar(scoped_query(db, model).where(model.id == record_id))


def scoped_count(db: Session, model):
    return db.scalar(select(func.count()).select_from(scoped_query(db, model).subquery()))


def community_data(community: CommunityRecord, *, include_active: bool = False):
    stored = community.data or {}
    details = {key: value for key, value in stored.items() if value is not None and key in CommunityInput.model_fields}
    result = {**CommunityInput(name=community.name).model_dump(), **details,
              "name": community.name, "id": community.id}
    result["waste_calendar"] = WasteCalendarSettings(**stored.get("waste_calendar", {})).model_dump()
    if include_active:
        result["active"] = stored.get("active", True) is not False
    return result


def validate_community_buildings(db: Session, community_id: int, buildings: list[BuildingInput]):
    unit_ids = {unit_id for building in buildings for unit_id in building.unit_ids}
    if not unit_ids:
        return
    known_ids = set(db.scalars(
        select(CommunityUnit.id).where(CommunityUnit.community_id == community_id, CommunityUnit.id.in_(unit_ids))
    ))
    if known_ids != unit_ids:
        raise HTTPException(status_code=422, detail="Gebäude dürfen nur Einheiten der aktuellen WEG enthalten.")


def meter_pair_is_configured(meter_types: list[MeterTypeInput | dict], meter_type: str, unit: str):
    return any(
        entry["name"].casefold() == meter_type.casefold()
        and any(value.casefold() == unit.casefold() for value in entry["units"])
        for entry in (item.model_dump() if isinstance(item, MeterTypeInput) else item for item in meter_types)
    )


def validate_existing_meter_types(db: Session, community_id: int, meter_types: list[MeterTypeInput]):
    for meter in db.scalars(scoped_query(db, Meter)):
        if not meter_pair_is_configured(meter_types, meter.meter_type, meter.unit):
            raise HTTPException(
                status_code=409,
                detail=f"Die Zählerart oder Einheit von „{meter.name}“ wird noch verwendet und kann nicht entfernt werden.",
            )


def validate_community_ids(db: Session, community_ids: list[int]):
    if len(set(community_ids)) != len(community_ids) or any(value <= 0 for value in community_ids):
        raise HTTPException(status_code=400, detail="Ungültige WEG-Zuordnung")
    known = set(db.scalars(select(CommunityRecord.id).where(CommunityRecord.id.in_(community_ids))))
    if known != set(community_ids):
        raise HTTPException(status_code=400, detail="Mindestens eine WEG existiert nicht")


def require_roles(*roles: str):
    def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diese Aktion")
        return user
    return dependency


def default_permissions() -> dict[str, dict[str, dict[str, bool]]]:
    return {
        role: {area: ({"view": role == "admin", "create": role == "admin", "edit": role == "admin", "delete": role == "admin"}
                      if area == "mail_imports" else
                      {"view": True, "create": role in {"admin", "board"}, "edit": role in {"admin", "board"}, "delete": role == "admin"}) for area in AREAS}
        for role in ROLES
    }


def read_setting(db: Session, key: str, default: Any) -> Any:
    setting = db.get(AppSetting, key)
    return json.loads(setting.value) if setting else default


def has_permission(db: Session, user: User, area: str, action: str) -> bool:
    if user.role == "admin":
        return True
    return read_setting(db, "permissions", default_permissions())[user.role][area][action]


def require_permission(area: str, action: str):
    def dependency(db: Session = Depends(get_scoped_db), user: User = Depends(current_user)) -> User:
        if not has_permission(db, user, area, action):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diese Aktion")
        return user
    return dependency


def save_setting(db: Session, user: User, key: str, value: Any, *, commit: bool = True):
    setting = db.get(AppSetting, key)
    defaults = {"categories": DEFAULT_CATEGORIES, "item_categories": DEFAULT_ITEM_CATEGORIES,
                "item_statuses": DEFAULT_ITEM_STATUSES, "item_status_colors": {}, "item_filters": [],
                "meeting_statuses": DEFAULT_MEETING_STATUSES,
                "meeting_status_colors": {},
                "trades": DEFAULT_TRADES, "community": DEFAULT_COMMUNITY,
                "permissions": default_permissions(), "password_policy": {}, "mfa_policy": {},
                "document_upload": {"max_document_mib": DEFAULT_DOCUMENT_MIB},
                "mail_provider": os.getenv("MAIL_PROVIDER", "smtp"), "community_order": [],
                "community_selector_display": "long"}
    before = json.loads(setting.value) if setting else defaults[key]
    if setting is None:
        setting = AppSetting(key=key, value=json.dumps(value, ensure_ascii=False))
        db.add(setting)
    else:
        setting.value = json.dumps(value, ensure_ascii=False)
    record_audit(db, user, "update", "settings", 0, json.dumps({"key": key, "before": before, "after": value}, ensure_ascii=False))
    if commit:
        db.commit()


def validate_document_category(db: Session, category: str):
    if category not in read_setting(db, "categories", DEFAULT_CATEGORIES):
        raise HTTPException(status_code=400, detail="Bitte eine gültige Dokumentkategorie auswählen")


def record_audit(db: Session, actor: User, action: str, entity: str, entity_id: int, details: str = ""):
    if entity == "contractor":
        contractor = db.get(Contractor, entity_id)
        for community_id in contractor.community_ids:
            db.add(AuditLog(actor=actor.email, action=action, entity=entity, entity_id=entity_id,
                            details=details, community_id=community_id))
        return
    db.add(AuditLog(actor=actor.email, action=action, entity=entity, entity_id=entity_id, details=details,
                    community_id=db.info.get("community_id") if entity not in {"settings", "user"} else None))


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed_database()
    from .messaging import scheduler
    from .onedrive import cache_scheduler
    from .appointments import sync_scheduler
    task = asyncio.create_task(scheduler(sys.modules[__name__]))
    cache_task = asyncio.create_task(cache_scheduler(sys.modules[__name__]))
    calendar_task = asyncio.create_task(sync_scheduler(sys.modules[__name__]))
    try:
        yield
    finally:
        task.cancel()
        cache_task.cancel()
        calendar_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        with contextlib.suppress(asyncio.CancelledError):
            await cache_task
        with contextlib.suppress(asyncio.CancelledError):
            await calendar_task


app = FastAPI(title="WEG-Board API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Community-ID"],
)


def validate_project_contractors(db: Session, user: User, body: ProjectInput, existing: Project | None = None):
    selected_ids = {body.implementing_contractor_id}
    selected_ids.update(entry.contractor_id for entry in body.tasks + body.milestones)
    selected_ids.discard(None)
    if not has_permission(db, user, "contractors", "view"):
        existing_ids, existing_contacts = set(), set()
        if existing:
            existing_ids.add(existing.implementing_contractor_id)
            existing_contacts.add(existing.implementing_contact_id)
            for task in existing.tasks + existing.milestones:
                existing_ids.add(task.get("contractor_id"))
                existing_contacts.add(task.get("contractor_contact_id"))
        existing_ids.discard(None)
        existing_contacts.discard(None)
        body_contact_ids = {body.implementing_contact_id}
        body_contact_ids.update(entry.contractor_contact_id for entry in body.tasks + body.milestones)
        body_contact_ids.discard(None)
        if not existing or not selected_ids.issubset(existing_ids) or not body_contact_ids.issubset(existing_contacts):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
        contact_links = [(body.implementing_contractor_id, body.implementing_contact_id)]
        contact_links.extend((entry.contractor_id, entry.contractor_contact_id) for entry in body.tasks + body.milestones)
        for contractor_id, contact_id in contact_links:
            if contact_id is not None:
                contact = db.get(ContractorContact, contact_id)
                if contact is None or contact.contractor_id != contractor_id:
                    raise HTTPException(status_code=400, detail="Der Ansprechpartner gehört nicht zur ausgewählten Firma")
        return
    if body.implementing_contact_id is not None:
        validate_contractor_contact(db, user, body.implementing_contractor_id, body.implementing_contact_id)
    for task in body.tasks + body.milestones:
        validate_contractor_contact(db, user, task.contractor_id, task.contractor_contact_id)
    if not selected_ids:
        return
    known_ids = {contractor.id for contractor in db.scalars(scoped_query(db, Contractor).where(Contractor.id.in_(selected_ids)))}
    if known_ids != selected_ids:
        raise HTTPException(status_code=400, detail="Mindestens eine ausgewählte Firma ist dieser WEG nicht zugeordnet")


def matches_item_filter(item: WorkItem, filter_name: str, today: str) -> bool:
    open_item = item.status.lower() not in {"erledigt", "abgeschlossen"}
    return filter_name == "all" or (open_item and (filter_name == "open" or bool(item.due_date and item.due_date < today)))


def matches_inspection_filter(item: Inspection, filter_name: str, today: str) -> bool:
    return filter_name == "all" or bool(item.due_date and item.due_date >= today and item.status.lower() != "erledigt")


def validate_work_item(db, user, body, existing=None):
    if body.number and db.scalar(select(WorkItem.id).where(
        WorkItem.number == body.number, WorkItem.id != (existing.id if existing else 0),
    )) is not None:
        raise HTTPException(409, "Die Vorgangsnummer wird bereits verwendet.")
    if existing and existing.number and existing.number != body.number:
        if resolution_links_number(db, existing.number):
            raise HTTPException(409, "Vorgangsnummer ist mit Beschlüssen verknüpft. Bitte zuerst die Zuordnung entfernen.")
        if db.scalar(select(EventNote.id).where(EventNote.work_item_number == existing.number).limit(1)):
            raise HTTPException(409, "Vorgangsnummer ist mit Ereignisnotizen verknüpft. Bitte zuerst die Zuordnung entfernen.")
    if body.contractor_id is not None and (not existing or body.contractor_id != existing.contractor_id):
        if not has_permission(db, user, "contractors", "view"):
            raise HTTPException(403, "Keine Berechtigung für Handwerker & Firmen")
        if not scoped_record(db, Contractor, body.contractor_id):
            raise HTTPException(400, "Die Firma ist dieser WEG nicht zugeordnet.")
    validate_contractor_contact(
        db, user, body.contractor_id, body.contractor_contact_id,
        existing.contractor_id if existing else None,
        existing.contractor_contact_id if existing else None,
    )


def resolution_links_number(db, number):
    return any(number in (record.work_item_numbers or []) for record in db.scalars(select(Resolution)))


def validate_resolution_links(db, user, body, existing=None):
    added = set(body.work_item_numbers) - set(existing.work_item_numbers if existing else [])
    if added and not has_permission(db, user, "items", "view"):
        raise HTTPException(403, "Keine Berechtigung für Vorgänge")
    known = set(db.scalars(scoped_query(db, WorkItem).with_only_columns(WorkItem.number)))
    if not set(body.work_item_numbers).issubset(known):
        raise HTTPException(400, "Mindestens eine Vorgangsnummer wurde in dieser WEG nicht gefunden.")


def document_family(document):
    return document.name.strip().casefold(), document.category.strip().casefold()


def document_catalog(db, include_versions=False):
    documents = list(db.scalars(scoped_query(db, Document).order_by(
        func.coalesce(Document.document_date, func.date(Document.created_at)).desc(),
        Document.created_at.desc(), Document.id.desc(),
    )))
    groups = {}
    for document in documents:
        groups.setdefault(document_family(document), []).append(document)
    result = []
    for document in documents:
        family = groups[document_family(document)]
        latest = family[0]
        if include_versions or document.id == latest.id:
            size_bytes = document.size_bytes
            if size_bytes is None:
                filename = Path(document.filename)
                path = UPLOAD_DIR / filename
                if (filename.name == document.filename and "/" not in document.filename and "\\" not in document.filename
                        and path.is_file() and not path.is_symlink() and path.resolve().parent == UPLOAD_DIR.resolve()):
                    size_bytes = path.stat().st_size
            result.append({**DocumentOutput.model_validate(document).model_dump(), "size_bytes": size_bytes,
                           "latest_document_id": latest.id, "latest_version": latest.version,
                           "version_count": len(family), "is_latest": document.id == latest.id})
    return result


def set_document_links(db: Session, user: User, record: HasDocuments, document_ids: list[int] | None):
    if document_ids is None:
        return
    existing_ids = set(record.document_ids)
    if set(document_ids) == existing_ids:
        return
    if not has_permission(db, user, "documents", "view"):
        raise HTTPException(status_code=403, detail="Dokumentverknüpfungen erfordern das Ansehen-Recht für Dokumente")
    documents = list(db.scalars(scoped_query(db, Document).where(Document.id.in_(document_ids))))
    if len(documents) != len(document_ids):
        raise HTTPException(status_code=400, detail="Mindestens ein Dokument wurde in dieser WEG nicht gefunden")
    record.documents = documents


def apply_record_update(db: Session, user: User, model, record_id: int, body: BaseModel, entity: str,
                        existing_record=None):
    record = existing_record or scoped_record(db, model, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    changes = record_values(body, {"community_ids", "contacts"} if model is Contractor else set())
    if isinstance(body, WorkItemLinksInput) and body.work_item_ids is None:
        for field in ("work_item_numbers", "work_item_number"):
            if field not in body.model_fields_set:
                changes.pop(field, None)
    if isinstance(body, DocumentLinksInput) and body.document_ids is None:
        changes.pop("document_ids")
    before = {key: getattr(record, key) for key in changes}
    if model is Contractor:
        set_contractor_contacts(db, record, body)
        for field in ("contact_person", "mobile", "contact_email"):
            changes[field] = getattr(record, field)
    if isinstance(body, WorkItemLinksInput):
        area = next(area for area, linked_model in work_item_link_models().items() if linked_model is model)
        set_work_item_links(db, user, record, body, area)
        if body.work_item_ids is not None:
            if model is Resolution:
                changes["work_item_numbers"] = []
            if model is EventNote:
                changes["work_item_number"] = None
    if "document_ids" in changes:
        set_document_links(db, user, record, changes["document_ids"])
    for key, value in changes.items():
        if key != "document_ids":
            setattr(record, key, value)
    if isinstance(record, WorkItem):
        record.updated_at = datetime.now(timezone.utc)
    if isinstance(body, RecordLinksInput):
        area = next(area for area, linked_model in {"items": WorkItem, **work_item_link_models()}.items() if linked_model is model)
        apply_record_link_changes(db, user, record, area, body.link_changes)
    if model is Contractor and contractor_card_data_changed(body):
        upsert_contractor_contacts(db, user, record)
    record_audit(db, user, "update", entity, record.id, json.dumps({"before": before, "after": changes}, ensure_ascii=False, default=str))
    db.commit()
    db.refresh(record)
    return record


def prepare_offer(db, user, body: OfferInput, existing_contractor_id: int | None = None,
                  existing_contact_id: int | None = None):
    if body.contractor_id is not None:
        if body.contractor_id != existing_contractor_id and not has_permission(db, user, "contractors", "view"):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
        contractor = scoped_record(db, Contractor, body.contractor_id)
        if not contractor:
            raise HTTPException(status_code=400, detail="Die ausgewählte Firma ist dieser WEG nicht zugeordnet")
        body.supplier = contractor.name
    elif not body.supplier.strip():
        raise HTTPException(status_code=400, detail="Bitte Dienstleister eingeben oder eine Firma verknüpfen")
    validate_contractor_contact(db, user, body.contractor_id, body.contractor_contact_id,
                                existing_contractor_id, existing_contact_id)


def validate_trade(db: Session, trade: str):
    if trade not in read_setting(db, "trades", DEFAULT_TRADES):
        raise HTTPException(status_code=400, detail="Bitte ein gültiges Gewerk auswählen")


def delete_record(db: Session, user: User, model, record_id: int, entity: str):
    record = scoped_record(db, model, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    from .record_links import models as record_link_models
    area = next((name for name, candidate in record_link_models(sys.modules[__name__]).items() if candidate is model), None)
    if area and area not in {"meetings", "items"}:
        if any(record.id in (meeting.linked_records or {}).get(area, [])
               for meeting in db.scalars(select(Meeting))):
            raise HTTPException(409, "Eintrag ist mit einem Besprechungspunkt verknüpft. Bitte zuerst die Verknüpfung entfernen.")
    if model is Document:
        for links in (work_item_documents, resolution_documents, offer_documents, inspection_documents, warranty_documents, project_documents):
            if db.scalar(select(links.c.record_id).where(links.c.document_id == record.id).limit(1)) is not None:
                raise HTTPException(status_code=409, detail="Dokument ist noch verknüpft. Bitte zuerst die Verknüpfungen in Vorgängen, Angeboten, Beschlüssen, Wartungen oder Gewährleistungen entfernen.")
    if model is Contractor:
        if not set(record.community_ids).issubset({community.id for community in accessible_communities(db, user)}):
            raise HTTPException(status_code=403, detail="Löschen erfordert Zugriff auf alle zugeordneten WEGs")
        if (db.scalar(select(Offer.id).where(Offer.contractor_id == record.id).limit(1)) is not None
                or db.scalar(select(WorkItem.id).where(WorkItem.contractor_id == record.id).limit(1)) is not None
                or db.scalar(select(Warranty.id).where(Warranty.contractor_id == record.id).limit(1)) is not None
                or db.scalar(select(Inspection.id).where(Inspection.contractor_id == record.id).limit(1)) is not None
                or db.scalar(select(EventNote.id).where(EventNote.contractor_id == record.id).limit(1)) is not None):
            raise HTTPException(status_code=409, detail="Firma ist noch mit Vorgängen, Angeboten, Gewährleistungen, Prüfungen oder Ereignissen verknüpft. Bitte zuerst die Verknüpfungen entfernen.")
    label = next((getattr(record, key) for key in ("name", "title", "subject", "inspection_type") if hasattr(record, key)), str(record.id))
    details = {"name": label}
    if isinstance(record, HasDocuments):
        details["document_ids"] = record.document_ids
    record_audit(db, user, "delete", entity, record.id, json.dumps(details, ensure_ascii=False))
    try:
        db.delete(record)
        db.flush()
        db.commit()
    except Exception:
        db.rollback()
        raise


def _delete_community_records(db: Session, community_id: int, user: User):
    deletion_order = [
        "community_delete_export_receipts", "carddav_configurations", "appointment_activities",
        "meeting_topics", "agenda_items", "event_notes", "warranties", "inspections", "offers",
        "resolutions", "projects", "mail_imports", "work_items", "meter_alert_rules", "meter_readings", "meters", "address_contacts",
        "community_units", "documents", "report_templates", "docx_report_templates", "user_groups",
        "reminder_deliveries", "dashboard_preferences", "navigation_preferences", "audit_logs",
    ]
    excluded = {"communities", "community_members", "contractor_communities"}
    scoped_models = {
        mapper.local_table.name: mapper.class_
        for mapper in Base.registry.mappers
        if "community_id" in mapper.local_table.c and mapper.local_table.name not in excluded
    }
    unhandled = set(scoped_models) - set(deletion_order)
    if unhandled:
        raise RuntimeError(f"WEG-Löschung kennt folgende abhängige Tabellen nicht: {', '.join(sorted(unhandled))}")

    owned_rows = {
        name: list(db.scalars(select(model).where(model.community_id == community_id)))
        for name, model in scoped_models.items()
    }
    document_filenames = [row.filename for row in owned_rows["documents"]]
    reading_ids = [row.id for row in owned_rows["meter_readings"]]
    photo_filenames = list(db.scalars(
        select(MeterReadingPhoto.filename).where(MeterReadingPhoto.reading_id.in_(reading_ids))
    )) if reading_ids else []
    meter_ids = [row.id for row in owned_rows["meters"]]
    if meter_ids and db.scalar(select(Meter.id).where(
        Meter.community_id != community_id, Meter.replaces_meter_id.in_(meter_ids),
    ).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="Ein Zähler dieser WEG wird noch in einer anderen WEG als Vorgänger verwendet.")

    for meter in owned_rows["meters"]:
        meter.replaces_meter_id = None
    for unit in owned_rows["community_units"]:
        unit.owner_contact_id = None
        unit.tenant_contact_id = None
    for contact in owned_rows["address_contacts"]:
        contact.unit_id = None
    db.flush()

    for table_name in deletion_order:
        for record in owned_rows[table_name]:
            db.delete(record)
    for membership in db.scalars(select(CommunityMember).where(CommunityMember.community_id == community_id)):
        db.delete(membership)
    db.flush()

    affected_contractor_ids = list(db.scalars(select(ContractorCommunity.contractor_id).where(
        ContractorCommunity.community_id == community_id,
    )))
    for membership in list(db.scalars(select(ContractorCommunity).where(
        ContractorCommunity.community_id == community_id,
    ))):
        contractor = db.get(Contractor, membership.contractor_id)
        if contractor is not None and membership in contractor.memberships:
            contractor.memberships.remove(membership)
        else:
            db.delete(membership)
    db.flush()

    for contractor_id in set(affected_contractor_ids):
        contractor = db.get(Contractor, contractor_id)
        if contractor is None or contractor.community_ids:
            continue
        referenced = False
        for mapper in Base.registry.mappers:
            model = mapper.class_
            if model is Contractor:
                continue
            for field in ("contractor_id", "implementing_contractor_id"):
                if field in mapper.local_table.c and db.scalar(
                    select(1).select_from(model).where(getattr(model, field) == contractor_id).limit(1)
                ) is not None:
                    referenced = True
                    break
            if referenced:
                break
        if not referenced:
            contact_ids = list(db.scalars(select(ContractorContact.id).where(
                ContractorContact.contractor_id == contractor_id,
            )))
            if contact_ids:
                for mapper in Base.registry.mappers:
                    model = mapper.class_
                    if model is Contractor:
                        continue
                    if "contractor_contact_id" in mapper.local_table.c and db.scalar(
                        select(1).select_from(model).where(model.contractor_contact_id.in_(contact_ids)).limit(1)
                    ) is not None:
                        referenced = True
                        break
        if not referenced:
            db.delete(contractor)
    db.flush()

    community = db.get(CommunityRecord, community_id)
    if community is None:
        raise HTTPException(status_code=404, detail="WEG nicht gefunden")
    setting = db.get(AppSetting, "community_order")
    if setting is not None:
        remaining_ids = list(db.scalars(select(CommunityRecord.id).where(
            CommunityRecord.id != community_id,
        ).order_by(CommunityRecord.name, CommunityRecord.id)))
        previous_order = json.loads(setting.value)
        ordered_ids = [entry for entry in previous_order if entry in remaining_ids]
        ordered_ids.extend(entry for entry in remaining_ids if entry not in ordered_ids)
        setting.value = json.dumps(ordered_ids, ensure_ascii=False)

    db.info["community_id"] = None
    record_audit(db, user, "delete", "community", community.id, community.name)
    db.delete(community)
    db.commit()
    return document_filenames + photo_filenames


def work_item_link_models():
    from .work_item_links import linked_models
    return linked_models(sys.modules[__name__])


def set_work_item_links(db, user, record, body, area):
    from .work_item_links import set_links
    set_links(sys.modules[__name__], db, user, record, body, area)


from .contractor_helpers import *  # noqa: E402,F401,F403
from .meter_helpers import *  # noqa: E402,F401,F403
from .bootstrap import migrate_meter_schema, seed_database  # noqa: E402
from .routes import session, projects, records, meters, documents, users, settings  # noqa: F401  (registers routes)
from . import messaging, account_security, reporting, events, agenda, meetings, history

messaging.register(sys.modules[__name__])
account_security.register(sys.modules[__name__])
from . import record_links
record_links.register(sys.modules[__name__])
reporting.register(sys.modules[__name__])
events.register(sys.modules[__name__])
from . import appointments
appointments.register(sys.modules[__name__])
agenda.register(sys.modules[__name__])
meetings.register(sys.modules[__name__])
from . import unit_management
unit_management.register(sys.modules[__name__])
history.register(sys.modules[__name__])
from . import onedrive

onedrive.register(sys.modules[__name__])
