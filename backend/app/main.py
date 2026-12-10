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
ROLES = {"admin", "board", "owner", "viewer"}
AREAS = {"items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "meetings", "appointments", "units", "meters", "mail_imports"}
NAVIGATION_IDS = ["dashboard", "items", "documents", "resolutions", "offers", "inspections",
                  "contractors", "projects", "warranties", "events", "agenda", "meetings", "units", "meters", "reports", "appointments"]
DEFAULT_CATEGORIES = ["Allgemein", "Abrechnungen", "Angebote", "Beschlüsse", "Protokolle", "Verträge", "Wartung"]
DEFAULT_ITEM_CATEGORIES = ["Allgemein", "Instandhaltung", "Wartung", "Verwaltung", "Sonstiges"]
DEFAULT_ITEM_STATUSES = ["Offen", "In Bearbeitung", "Wartet auf Rückmeldung", "Erledigt"]
DEFAULT_MEETING_STATUSES = ["Offen", "Geplant", "Besprochen", "Erledigt"]
DEFAULT_TRADES = ["Hausmeister", "Heizung", "Fernwärme", "Wasser", "Abwasser", "Elektro", "Dachdecker", "Aufzug", "Gartenpflege", "Sonstiges"]
DEFAULT_COMMUNITY = {"name": "WEG Am Stadtpark", "street": "", "postal_code": "", "city": "", "country": "Deutschland"}
DEFAULT_METER_TYPES = [
    {"name": "Strom", "units": ["kWh"]},
    {"name": "Wasser", "units": ["m³"]},
    {"name": "Gas", "units": ["m³"]},
    {"name": "Wärme", "units": ["kWh", "MWh"]},
    {"name": "Fernwärme", "units": ["kWh", "MWh"]},
    {"name": "Temperatur", "units": ["°C"]},
    {"name": "Sonstiges", "units": ["Einheit"]},
]
DEFAULT_INSTALLATION_LOCATIONS = ["Waschküche", "Heizungskeller", "Stromzählerraum"]
PREVIEW_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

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


class NavigationOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    navigation_order: list[str] = Field(min_length=1, max_length=50)

    @field_validator("navigation_order")
    @classmethod
    def validate_order(cls, value):
        if len(set(value)) != len(value) or set(value) != set(NAVIGATION_IDS):
            raise ValueError("Die Navigationsreihenfolge muss alle Menüpunkte genau einmal enthalten")
        return value


class AccessRights(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    view: bool
    create: bool
    edit: bool
    delete: bool = False


class PermissionsInput(BaseModel):
    permissions: dict[str, dict[str, AccessRights]]

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, value):
        if set(value) != ROLES or any(set(areas) != AREAS for areas in value.values()):
            raise ValueError("Alle Rollen und Fachbereiche müssen angegeben werden")
        for role, areas in value.items():
            for rights in areas.values():
                if (rights.create or rights.edit or rights.delete) and not rights.view:
                    raise ValueError("Einfügen, Bearbeiten und Löschen erfordern das Ansehen-Recht")
                if role == "admin" and not (rights.view and rights.create and rights.edit and rights.delete):
                    raise ValueError("Administratorrechte können nicht eingeschränkt werden")
        return value


class CategoriesInput(BaseModel):
    categories: list[str] = Field(min_length=1, max_length=100)

    @field_validator("categories")
    @classmethod
    def validate_categories(cls, value):
        return validate_choice_list(value)


class TradesInput(BaseModel):
    trades: list[str] = Field(min_length=1, max_length=100)

    @field_validator("trades")
    @classmethod
    def validate_trades(cls, value):
        return validate_choice_list(value)


class ItemCategoriesInput(BaseModel):
    item_categories: list[str] = Field(min_length=1, max_length=100)

    @field_validator("item_categories")
    @classmethod
    def validate_categories(cls, value):
        return validate_choice_list(value)


class ItemStatusColor(BaseModel):
    background: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    text: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


def validate_status_colors(value):
    if value is not None and any(not name.strip() or name != name.strip() or len(name) > 100 for name in value):
        raise ValueError("Statusnamen müssen zwischen 1 und 100 Zeichen lang sein")
    return value


class ItemStatusFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    statuses: list[str] = Field(min_length=1, max_length=100)

    @field_validator("statuses")
    @classmethod
    def validate_statuses(cls, value):
        return validate_choice_list(value)


class ItemStatusesInput(BaseModel):
    item_statuses: list[str] = Field(min_length=1, max_length=100)
    item_status_colors: dict[str, ItemStatusColor] | None = Field(default=None, max_length=1000)
    item_filters: list[ItemStatusFilter] | None = Field(default=None, max_length=100)

    @field_validator("item_statuses")
    @classmethod
    def validate_statuses(cls, value):
        return validate_choice_list(value)

    @field_validator("item_status_colors")
    @classmethod
    def validate_color_names(cls, value):
        return validate_status_colors(value)

    @field_validator("item_filters")
    @classmethod
    def validate_filter_names(cls, value):
        if value is not None:
            names = [entry.name.casefold() for entry in value]
            if len(set(names)) != len(names):
                raise ValueError("Filternamen dürfen nicht doppelt vorkommen")
            if set(names) & {"alle vorgänge", "offene vorgänge", "überfällige vorgänge"}:
                raise ValueError("Die Namen der festen Filter sind reserviert")
        return value


class MeetingStatusesInput(BaseModel):
    meeting_statuses: list[str] = Field(min_length=1, max_length=100)
    meeting_status_colors: dict[str, ItemStatusColor] | None = Field(default=None, max_length=1000)

    @field_validator("meeting_statuses")
    @classmethod
    def validate_statuses(cls, value):
        return validate_choice_list(value)

    @field_validator("meeting_status_colors")
    @classmethod
    def validate_color_names(cls, value):
        return validate_status_colors(value)


def validate_choice_list(value: list[str]) -> list[str]:
    normalized = [entry.strip() for entry in value]
    if any(not entry or len(entry) > 100 for entry in normalized):
        raise ValueError("Einträge müssen zwischen 1 und 100 Zeichen lang sein")
    if len({entry.casefold() for entry in normalized}) != len(normalized):
        raise ValueError("Einträge dürfen nicht doppelt vorkommen")
    return normalized


class WasteTypeStyle(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    icon: Literal["Trash2", "Package", "Leaf", "Recycle", "Truck", "Shirt"]
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


def validate_waste_calendar_url(value: str) -> str:
    if value:
        resolved = value.replace("{year}", "2027")
        if "{" in resolved or "}" in resolved:
            raise ValueError("Nur der Platzhalter {year} wird unterstützt.")
        validate_feed_url(resolved)
    return value


class WasteCalendarSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="Abfallkalender", min_length=1, max_length=100)
    description: str = Field(default="Die nächsten Abholtermine Ihrer WEG", max_length=240)
    occurrences: int = Field(default=2, ge=1, le=10, strict=True)
    display: Literal["text", "icon-text", "icon"] = "icon-text"
    show_location: bool = True
    type_visibility_days: int = Field(default=30, ge=1, le=60, strict=True)
    show_types_without_pickup: bool = True
    type_styles: list["WasteTypeStyle"] = Field(default_factory=list, max_length=100)
    next_year_url: str = Field(default="", max_length=2048)
    next_year_start_days: int = Field(default=184, ge=1, le=366, strict=True)

    @field_validator("next_year_url")
    @classmethod
    def validate_next_year_url(cls, value):
        return validate_waste_calendar_url(value)

    @field_validator("type_styles")
    @classmethod
    def validate_type_styles(cls, value):
        names = [style.name.casefold() for style in value]
        if len(names) != len(set(names)):
            raise ValueError("Abfallarten dürfen nicht doppelt vorkommen.")
        return value


class WasteCalendarUpdate(WasteCalendarSettings):
    waste_calendar_url: str | None = Field(default=None, max_length=2048)

    @field_validator("waste_calendar_url")
    @classmethod
    def validate_url(cls, value):
        return validate_waste_calendar_url(value) if value is not None else value


class BuildingSpecialValueInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    type: Literal["text", "number", "date"] = "text"
    value: str = Field(default="", max_length=2000)
    unit: str = Field(default="", max_length=20)

    @model_validator(mode="after")
    def validate_value(self):
        if self.value and self.type == "number":
            try:
                number_value = Decimal(self.value)
            except InvalidOperation as exc:
                raise ValueError("Zusatzwerte vom Typ Zahl müssen eine gültige Zahl enthalten.") from exc
            if not number_value.is_finite():
                raise ValueError("Zusatzwerte vom Typ Zahl müssen eine gültige Zahl enthalten.")
        if self.value and self.type == "date":
            try:
                date.fromisoformat(self.value)
            except ValueError as exc:
                raise ValueError("Zusatzwerte vom Typ Datum müssen ein gültiges Datum enthalten.") from exc
        if self.type != "number" and self.unit:
            raise ValueError("Eine Einheit kann nur für numerische Zusatzwerte angegeben werden.")
        return self


class BuildingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    unit_ids: list[PositiveInt] = Field(default_factory=list, max_length=1000)
    special_values: list[BuildingSpecialValueInput] = Field(default_factory=list, max_length=50)

    @field_validator("unit_ids")
    @classmethod
    def unique_units(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("Eine Einheit darf einem Gebäude nur einmal zugeordnet werden.")
        return value

    @model_validator(mode="after")
    def unique_special_values(self):
        names = [entry.name.casefold() for entry in self.special_values]
        if len(names) != len(set(names)):
            raise ValueError("Zusatzwerte dürfen je Gebäude nicht doppelt vorkommen.")
        return self


class MeterTypeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    units: list[str] = Field(min_length=1, max_length=20)

    @field_validator("units")
    @classmethod
    def validate_units(cls, value):
        normalized = [unit.strip() for unit in value]
        if any(not unit or len(unit) > 20 for unit in normalized):
            raise ValueError("Zählereinheiten müssen zwischen 1 und 20 Zeichen lang sein.")
        if len({unit.casefold() for unit in normalized}) != len(normalized):
            raise ValueError("Zählereinheiten dürfen je Zählerart nicht doppelt vorkommen.")
        return normalized


class CommunityInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=180)
    short_name: str = Field(default="", max_length=60)
    meeting_appointment_marker: str = Field(default="", max_length=120)
    meeting_appointment_category: str = Field(default="", max_length=120)
    street: str = Field(default="", max_length=180)
    postal_code: str = Field(default="", max_length=20)
    city: str = Field(default="", max_length=120)
    country: str = Field(default="Deutschland", max_length=80)
    total_ownership_share: float = Field(default=0, ge=0, le=100000000, allow_inf_nan=False)
    total_usable_area: float = Field(default=0, ge=0, le=100000000, allow_inf_nan=False)
    total_land_area: float = Field(default=0, ge=0, le=100000000, allow_inf_nan=False)
    management_name: str = Field(default="", max_length=180)
    management_contact: str = Field(default="", max_length=120)
    management_street: str = Field(default="", max_length=180)
    management_postal_code: str = Field(default="", max_length=20)
    management_city: str = Field(default="", max_length=120)
    management_phone: str = Field(default="", max_length=80)
    management_mobile: str = Field(default="", max_length=80)
    management_email: str = Field(default="", max_length=255)
    management_website: str = Field(default="", max_length=2048)
    management_notes: str = ""
    buildings: list[BuildingInput] = Field(default_factory=list, max_length=100)
    meter_types: list[MeterTypeInput] = Field(
        default_factory=lambda: [MeterTypeInput(**item) for item in DEFAULT_METER_TYPES],
        min_length=1, max_length=100,
    )
    installation_locations: list[str] = Field(
        default_factory=lambda: list(DEFAULT_INSTALLATION_LOCATIONS),
        min_length=1, max_length=100,
    )
    waste_calendar_url: str = Field(default="", max_length=2048)
    waste_calendar: WasteCalendarSettings = Field(default_factory=WasteCalendarSettings)
    reminders: ReminderInput = Field(default_factory=ReminderInput)

    @model_validator(mode="after")
    def validate_buildings_and_meter_types(self):
        building_names = [building.name.casefold() for building in self.buildings]
        if len(building_names) != len(set(building_names)):
            raise ValueError("Gebäudenamen müssen eindeutig sein.")
        assigned_units = [unit_id for building in self.buildings for unit_id in building.unit_ids]
        if len(assigned_units) != len(set(assigned_units)):
            raise ValueError("Eine Einheit darf nur einem Gebäude zugeordnet werden.")
        meter_names = [meter_type.name.casefold() for meter_type in self.meter_types]
        if len(meter_names) != len(set(meter_names)):
            raise ValueError("Zählerarten müssen eindeutig sein.")
        return self

    @field_validator("installation_locations")
    @classmethod
    def validate_installation_locations(cls, value):
        normalized = [location.strip() for location in value]
        if any(not location or len(location) > 120 for location in normalized):
            raise ValueError("Einbauorte müssen zwischen 1 und 120 Zeichen lang sein.")
        if len({location.casefold() for location in normalized}) != len(normalized):
            raise ValueError("Einbauorte dürfen nicht doppelt vorkommen.")
        return normalized

    @field_validator("waste_calendar_url")
    @classmethod
    def validate_waste_calendar(cls, value):
        return validate_waste_calendar_url(value)

    @field_validator("management_email")
    @classmethod
    def validate_management_email(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value

    @field_validator("management_website")
    @classmethod
    def validate_management_website(cls, value):
        if value:
            TypeAdapter(HttpUrl).validate_python(value)
        return value


class CommunityOutput(CommunityInput):
    id: int
    active: bool = True


class CommunityStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class CommunityDeleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_name: str = Field(min_length=1, max_length=180)
    export_token: str = Field(min_length=40, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class ContractorContactInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, from_attributes=True)
    id: int | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=255)

    @field_validator("email")
    @classmethod
    def validate_contact_email(cls, value):
        return str(TypeAdapter(EmailStr).validate_python(value)) if value else value


class ContractorInput(WorkItemLinksInput):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180)
    trade: str = Field(default="", max_length=100)
    trades: list[str] = Field(default_factory=list, max_length=100)
    services: str = Field(default="", max_length=240)
    contact_person: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=80)
    mobile: str = Field(default="", max_length=80)
    website: str = Field(default="", max_length=2048)
    email: str = Field(default="", max_length=255)
    contact_email: str = Field(default="", max_length=255)
    contacts: list["ContractorContactInput"] | None = Field(default=None, max_length=100)
    street: str = Field(default="", max_length=180)
    postal_code: str = Field(default="", max_length=20)
    city: str = Field(default="", max_length=120)
    important: bool = False
    inactive: bool = False
    notes: str = ""
    community_ids: list[int] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def normalize_trades(self):
        if "trades" not in self.model_fields_set and self.trade:
            self.trades = [self.trade]
        if not self.trades:
            raise ValueError("Bitte mindestens ein Gewerk auswählen")
        self.trades = validate_choice_list(self.trades)
        self.trade = self.trades[0]
        return self

    @field_validator("website")
    @classmethod
    def validate_website(cls, value):
        if value:
            TypeAdapter(HttpUrl).validate_python(value)
        return value

    @field_validator("email", "contact_email")
    @classmethod
    def validate_email(cls, value):
        if value:
            return str(TypeAdapter(EmailStr).validate_python(value))
        return value


class DocumentInput(WorkItemLinksInput):
    name: str = Field(min_length=1, max_length=255)
    category: str
    version: str = Field(min_length=1, max_length=30)
    document_date: date | None = None
    notes: str = Field(default="", max_length=20000)


class CommunityOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    community_ids: list[int] = Field(max_length=1000)

    @field_validator("community_ids")
    @classmethod
    def validate_community_order(cls, value):
        if len(set(value)) != len(value) or any(community_id <= 0 for community_id in value):
            raise ValueError("Die WEG-Reihenfolge muss eindeutige, gültige IDs enthalten")
        return value


class CommunitySelectorDisplayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    community_selector_display: Literal["short", "long", "both"] = "long"


class ProjectTask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=240)
    assignee: str = Field(default="", max_length=120)
    contractor_id: int | None = Field(default=None, gt=0)
    contractor_contact_id: int | None = Field(default=None, gt=0)
    due_date: date | None = None
    done: bool = False


class DocumentLinksInput(RecordLinksInput):
    document_ids: list[int] | None = Field(default=None, max_length=100)

    @field_validator("document_ids")
    @classmethod
    def validate_document_ids(cls, value):
        if value is not None and (len(set(value)) != len(value) or any(entry <= 0 for entry in value)):
            raise ValueError("Dokumente müssen eindeutig sein und gültige IDs haben")
        return value


class ProjectInput(WorkItemLinksInput, DocumentLinksInput):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=20000)
    status: Literal["Geplant", "In Umsetzung", "Pausiert", "Abgeschlossen"] = "Geplant"
    assignee: str = Field(default="", max_length=120)
    implementing_contractor_id: int | None = Field(default=None, gt=0)
    implementing_contact_id: int | None = Field(default=None, gt=0)
    contractor_contact_name: str = Field(default="", max_length=120)
    contractor_contact_phone: str = Field(default="", max_length=60)
    start_date: date | None = None
    end_date: date | None = None
    tasks: list[ProjectTask] = Field(default_factory=list, max_length=200)
    milestones: list[ProjectTask] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_project(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Das Projektende darf nicht vor dem Beginn liegen")
        entries = self.tasks + self.milestones
        if len({entry.id for entry in entries}) != len(entries):
            raise ValueError("Aufgaben und Meilensteine benötigen eindeutige IDs")
        return self


class ProjectOutput(ProjectInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    document_ids: list[int]


class LoginInput(BaseModel):
    email: EmailStr
    password: str
    remember_me: bool = False


class PasswordInput(BaseModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=1024)


class UserInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    role: str = "viewer"
    password: str = Field(min_length=12)
    community_ids: list[int] = Field(default_factory=list)


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    role: str | None = None
    active: bool | None = None
    community_ids: list[int] | None = None
    password: str | None = Field(default=None, min_length=12, max_length=1024)


class WorkItemInput(DocumentLinksInput):
    title: str
    category: str
    status: str = "Offen"
    priority: str = "Mittel"
    assignee: str = ""
    due_date: str = ""
    description: str = ""
    number: str | None = Field(default=None, max_length=80)
    creation_date: date = Field(default_factory=date.today)
    contractor_id: int | None = Field(default=None, gt=0)
    contractor_contact_id: int | None = Field(default=None, gt=0)
    contractor_contact_name: str = Field(default="", max_length=120)
    contractor_contact_phone: str = Field(default="", max_length=60)

    @field_validator("number")
    @classmethod
    def normalize_number(cls, value):
        return value.strip() or None if value is not None else None


class ResolutionInput(WorkItemLinksInput, DocumentLinksInput):
    number: str
    title: str
    meeting_date: str = ""
    status: str = "Beschlossen"
    text: str = ""
    work_item_numbers: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("work_item_numbers")
    @classmethod
    def validate_numbers(cls, values):
        numbers = [value.strip() for value in values]
        if any(not value or len(value) > 80 for value in numbers) or len(set(numbers)) != len(numbers):
            raise ValueError("Ungültige oder doppelte Vorgangsnummern")
        return numbers


class OfferInput(WorkItemLinksInput, DocumentLinksInput):
    supplier: str = ""
    contractor_id: int | None = Field(default=None, gt=0)
    contractor_contact_id: int | None = Field(default=None, gt=0)
    subject: str
    amount: int = 0
    offer_date: str = ""
    binding_until: str = ""
    status: str = "Prüfung"
    details: str = ""

    @field_validator("offer_date", "binding_until")
    @classmethod
    def validate_offer_date(cls, value):
        if value and date.fromisoformat(value).isoformat() != value:
            raise ValueError("Datum muss im Format JJJJ-MM-TT angegeben werden")
        return value

    @model_validator(mode="after")
    def validate_binding_period(self):
        if self.offer_date and self.binding_until and self.binding_until < self.offer_date:
            raise ValueError("Die Bindefrist darf nicht vor dem Angebotsdatum liegen")
        return self


class InspectionInput(WorkItemLinksInput, DocumentLinksInput):
    object_name: str
    inspection_type: str
    due_date: str
    provider: str = ""
    contractor_id: int | None = Field(default=None, gt=0)
    contractor_contact_id: int | None = Field(default=None, gt=0)
    status: str = "Geplant"
    notes: str = ""


class OutputModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOutput(OutputModel):
    id: int
    name: str
    email: str
    role: str
    active: bool
    community_ids: list[int]


class WorkItemOutput(OutputModel):
    id: int
    title: str
    category: str
    status: str
    priority: str
    assignee: str
    due_date: str
    description: str
    document_ids: list[int]
    number: str | None
    creation_date: date
    contractor_id: int | None
    contractor_contact_id: int | None
    contractor_contact_name: str
    contractor_contact_phone: str
    updated_at: datetime


class ResolutionOutput(OutputModel):
    work_item_ids: list[int]
    id: int
    number: str
    title: str
    meeting_date: str
    status: str
    text: str
    work_item_numbers: list[str]
    document_ids: list[int]


class OfferOutput(OutputModel):
    work_item_ids: list[int]
    id: int
    supplier: str
    contractor_id: int | None
    contractor_contact_id: int | None
    subject: str
    amount: int
    offer_date: str
    binding_until: str
    status: str
    details: str
    document_ids: list[int]


class InspectionOutput(OutputModel):
    work_item_ids: list[int]
    id: int
    object_name: str
    inspection_type: str
    due_date: str
    provider: str
    contractor_id: int | None
    contractor_contact_id: int | None
    status: str
    notes: str
    document_ids: list[int]


class ContractorOutput(ContractorInput, OutputModel):
    id: int
    editable: bool = True
    carddav_sync_errors: list[str] = Field(default_factory=list)


CONTRACTOR_CARD_FIELDS = {
    "contacts", "name", "trade", "trades", "services", "phone", "mobile", "email",
    "contact_person", "contact_email", "website", "street", "postal_code", "city",
    "important", "inactive", "notes",
}


def contractor_card_data_changed(body: ContractorInput) -> bool:
    return body.contacts is not None or not body.model_fields_set.isdisjoint(CONTRACTOR_CARD_FIELDS)


class DocumentOutput(OutputModel):
    work_item_ids: list[int]
    id: int
    name: str
    category: str
    version: str
    filename: str
    original_filename: str | None
    content_type: str
    storage_type: str
    size_bytes: int | None = None
    onedrive_url: str | None
    cached_at: datetime | None
    uploaded_by: str
    document_date: date | None
    notes: str
    created_at: datetime
    latest_document_id: int | None = None
    latest_version: str | None = None
    version_count: int = 1
    is_latest: bool = True


class AuditOutput(OutputModel):
    id: int
    actor: str
    action: str
    entity: str
    entity_id: int
    details: str
    created_at: datetime


class MeterInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180)
    meter_number: str | None = Field(default=None, max_length=120)
    meter_type: str = Field(min_length=1, max_length=80)
    building: str = Field(default="", max_length=120)
    installation_location: str = Field(
        default="", max_length=240,
        validation_alias=AliasChoices("installation_location", "location"),
    )
    unit: str = Field(default="kWh", min_length=1, max_length=20)
    temperature_stale_hours: int = Field(default=24, ge=1, le=87600)

    @field_validator("meter_number")
    @classmethod
    def normalize_meter_number(cls, value):
        return value or None


class MeterArchiveInput(MeterInput):
    is_active: bool = True
    replaces_meter_id: PositiveInt | None = None
    replacement_date: date | None = None
    replaced_at: date | None = None


class MeterReplacementInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    new_meter_number: str = Field(min_length=1, max_length=120)
    replacement_date: date
    replacement_time: time = time.min
    replacement_fold: int | None = Field(default=None, ge=0, le=1)
    old_end_value: Decimal = Field(ge=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    old_rollover_modulus: Decimal | None = Field(default=None, gt=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    new_start_value: Decimal = Field(ge=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    confirm_existing_reading: bool = False
    expected_reading_id: PositiveInt | None = None
    expected_reading_value: Decimal | None = None
    expected_reading_rollover_modulus: Decimal | None = None
    confirm_decrease: bool = False

    @field_validator("replacement_time")
    @classmethod
    def validate_replacement_time(cls, value):
        if value.tzinfo is not None:
            raise ValueError("Die Wechseluhrzeit muss ohne Zeitzonenoffset angegeben werden.")
        return value


class MeterReadingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reading_date: date
    reading_time: time = time.min
    reading_fold: int | None = Field(default=None, ge=0, le=1)
    value: Decimal = Field(le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    rollover_modulus: Decimal | None = Field(default=None, gt=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)

    @field_validator("reading_time")
    @classmethod
    def validate_reading_time(cls, value):
        if value.tzinfo is not None:
            raise ValueError("Die Messuhrzeit muss ohne Zeitzonenoffset angegeben werden.")
        return value


class MeterReadingArchiveInput(MeterReadingInput):
    reading_fold: int | None = Field(default=None, ge=-1, le=1)
    meter_id: int = Field(gt=0)
    created_by: str = Field(max_length=255)
    is_replacement_reading: bool = False


class MeterReadingUpdate(MeterReadingInput):
    expected_date: date
    expected_time: time
    expected_fold: int | None = None
    expected_value: Decimal
    expected_rollover_modulus: Decimal | None = None
    confirm_decrease: bool = False


class MeterBoundaryExpected(MeterReadingInput):
    id: PositiveInt
    reading_fold: int | None = Field(default=None, ge=-1, le=1)


class MeterReplacementCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replacement_date: date
    replacement_time: time
    replacement_fold: int | None = Field(default=None, ge=0, le=1)
    old_end_value: Decimal = Field(ge=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    old_rollover_modulus: Decimal | None = Field(default=None, gt=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    new_start_value: Decimal = Field(ge=0, le=Decimal("9999999999999.999"), max_digits=16, decimal_places=3)
    expected_end: MeterBoundaryExpected
    expected_start: MeterBoundaryExpected
    confirm_decrease: bool = False

    @field_validator("replacement_time")
    @classmethod
    def validate_replacement_time(cls, value):
        if value.tzinfo is not None:
            raise ValueError("Die Wechseluhrzeit muss ohne Zeitzonenoffset angegeben werden.")
        return value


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


def contractor_data(db: Session, user: User, contractor: Contractor):
    data = ContractorOutput.model_validate(contractor).model_dump()
    accessible_ids = {community.id for community in accessible_communities(db, user)}
    data["community_ids"] = [value for value in contractor.community_ids if value in accessible_ids]
    data["editable"] = set(contractor.community_ids).issubset(accessible_ids)
    scoped_ids = set(db.scalars(scoped_query(db, WorkItem).with_only_columns(WorkItem.id)))
    data["work_item_ids"] = [value for value in (contractor.work_item_ids or []) if value in scoped_ids]
    return data


def unlisted_legacy_contractor_contact(contractor: Contractor):
    name, phone, email = (getattr(contractor, field).strip() for field in ("contact_person", "mobile", "contact_email"))
    def normalize_phone(value):
        return "".join(char for char in value if char in "0123456789+*#,;")

    if not (name or phone or email) or any(
        (not name or contact.name.strip().lower() == name.lower())
        and (not phone or normalize_phone(contact.phone) == normalize_phone(phone))
        and (not email or contact.email.strip().lower() == email.lower())
        for contact in contractor.contacts
    ):
        return None
    return ContractorContact(name=name or "Ansprechpartner", phone=phone, email=email)


def set_contractor_contacts(db: Session, contractor: Contractor, body: ContractorInput):
    if body.contacts is not None:
        existing = {contact.id: contact for contact in contractor.contacts}
        retained = []
        for contact in body.contacts:
            record = existing.pop(contact.id, None) if contact.id is not None else None
            if contact.id is not None and record is None:
                raise HTTPException(status_code=400, detail="Ein Ansprechpartner gehört nicht zu dieser Firma")
            if record is None:
                record = ContractorContact(name=contact.name, phone=contact.phone, email=contact.email)
            else:
                record.name, record.phone, record.email = contact.name, contact.phone, contact.email
            retained.append(record)
        removed_ids = set(existing)
        if removed_ids and contractor_contact_is_used(db, removed_ids):
            raise HTTPException(status_code=409, detail="Ein Ansprechpartner ist noch einem Vorgang oder Termin zugeordnet")
        contractor.contacts = retained
    else:
        legacy_fields = {"contact_person": "name", "mobile": "phone", "contact_email": "email"}
        if contractor.contacts:
            legacy_contact = unlisted_legacy_contractor_contact(contractor)
            if legacy_contact:
                contractor.contacts = [*contractor.contacts, legacy_contact]
            first = contractor.contacts[0]
            for legacy, field in legacy_fields.items():
                if legacy in body.model_fields_set:
                    value = getattr(body, legacy)
                    setattr(first, field, (value or "Ansprechpartner") if field == "name" else value)
        else:
            values = {
                field: getattr(body, legacy) if legacy in body.model_fields_set else getattr(contractor, legacy)
                for legacy, field in legacy_fields.items()
            }
            if any(values.values()):
                contractor.contacts = [ContractorContact(
                    name=values["name"] or "Ansprechpartner", phone=values["phone"], email=values["email"],
                )]
    first = contractor.contacts[0] if contractor.contacts else None
    contractor.contact_person = first.name if first else ""
    contractor.mobile = first.phone if first else ""
    contractor.contact_email = first.email if first else ""


def contractor_contact_is_used(db: Session, contact_ids: set[int]) -> bool:
    for model in (WorkItem, Offer, Inspection, EventNote, Warranty):
        if db.scalar(select(model.id).where(model.contractor_contact_id.in_(contact_ids)).limit(1)) is not None:
            return True
    if db.scalar(select(Project.id).where(Project.implementing_contact_id.in_(contact_ids)).limit(1)) is not None:
        return True
    return any(
        task.get("contractor_contact_id") in contact_ids
        for project in db.scalars(select(Project))
        for task in project.tasks + project.milestones
    )


def validate_contractor_contact(
    db: Session, user: User, contractor_id: int | None, contact_id: int | None,
    existing_contractor_id: int | None = None, existing_contact_id: int | None = None,
):
    if contact_id is None:
        return
    if contractor_id is None:
        raise HTTPException(status_code=400, detail="Für den Ansprechpartner muss eine Firma ausgewählt werden")
    unchanged = contractor_id == existing_contractor_id and contact_id == existing_contact_id
    if not has_permission(db, user, "contractors", "view") and not unchanged:
        raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
    contractor = scoped_record(db, Contractor, contractor_id)
    contact = db.get(ContractorContact, contact_id)
    if not contractor or not contact or contact.contractor_id != contractor.id:
        raise HTTPException(status_code=400, detail="Der Ansprechpartner gehört nicht zur ausgewählten Firma")


def validate_company_assignment(
    db: Session, user: User, contractor_id: int | None, contact_id: int | None,
    existing_contractor_id: int | None = None, existing_contact_id: int | None = None,
):
    if contractor_id is not None:
        unchanged = contractor_id == existing_contractor_id
        if not has_permission(db, user, "contractors", "view") and not unchanged:
            raise HTTPException(status_code=403, detail="Keine Berechtigung für Handwerker & Firmen")
        if not scoped_record(db, Contractor, contractor_id):
            raise HTTPException(status_code=400, detail="Die ausgewählte Firma ist dieser WEG nicht zugeordnet")
    validate_contractor_contact(db, user, contractor_id, contact_id, existing_contractor_id, existing_contact_id)


def contractor_assignments(db: Session, user: User, body: ContractorInput, existing: Contractor | None = None):
    accessible_ids = {community.id for community in accessible_communities(db, user)}
    if existing and not set(existing.community_ids).issubset(accessible_ids):
        raise HTTPException(status_code=403, detail="Diese Firma ist mit weiteren WEGs geteilt. Änderungen erfordern Zugriff auf alle zugeordneten WEGs oder einen Administrator.")
    ids = body.community_ids if body.community_ids is not None else (existing.community_ids if existing else [db.info["community_id"]])
    validate_community_ids(db, ids)
    if not set(ids).issubset(accessible_ids) or db.info["community_id"] not in ids:
        raise HTTPException(status_code=403, detail="WEG-Zuordnung nicht erlaubt; die aktuelle WEG muss enthalten sein")
    if existing:
        linked_ids = set(db.scalars(select(Offer.community_id).where(Offer.contractor_id == existing.id)))
        if existing.work_item_ids:
            linked_ids.update(db.scalars(select(WorkItem.community_id).where(WorkItem.id.in_(existing.work_item_ids))))
        linked_ids.update(db.scalars(select(Warranty.community_id).where(Warranty.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(WorkItem.community_id).where(WorkItem.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(Inspection.community_id).where(Inspection.contractor_id == existing.id)))
        linked_ids.update(db.scalars(select(EventNote.community_id).where(EventNote.contractor_id == existing.id)))
        linked_ids.update(meeting.community_id for meeting in db.scalars(select(Meeting))
                          if existing.id in (meeting.linked_records or {}).get("contractors", []))
        for project in db.scalars(select(Project)):
            if project.implementing_contractor_id == existing.id or any(
                task.get("contractor_id") == existing.id for task in project.tasks + project.milestones
            ):
                linked_ids.add(project.community_id)
        if not linked_ids.issubset(ids):
            raise HTTPException(status_code=409, detail="WEG-Zuordnung kann wegen verknüpfter Angebote, Gewährleistungen, Prüfungen, Ereignisse, Vorgänge oder Projekte nicht entfernt werden")
    return ids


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


def migrate_meter_schema():
    inspector = inspect(engine)
    meter_columns = {column["name"]: column for column in inspector.get_columns("meters")}
    reading_columns = {column["name"] for column in inspector.get_columns("meter_readings")}
    reading_unique = {tuple(entry["column_names"]) for entry in inspector.get_unique_constraints("meter_readings")}
    meter_needs_rebuild = not meter_columns["meter_number"]["nullable"]
    reading_needs_rebuild = (
        "reading_time" not in reading_columns
        or ("meter_id", "reading_date", "reading_time", "reading_fold") not in reading_unique
    )
    if engine.dialect.name == "sqlite":
        if not meter_needs_rebuild and not reading_needs_rebuild:
            with engine.begin() as connection:
                connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
            return
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            cursor.execute("PRAGMA foreign_keys=OFF")
            cursor.execute("BEGIN")
            if meter_needs_rebuild:
                cursor.execute("""
                    CREATE TABLE meters_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        name VARCHAR(180) NOT NULL,
                        meter_number VARCHAR(120),
                        meter_type VARCHAR(80) NOT NULL,
                        building VARCHAR(120) NOT NULL,
                        location VARCHAR(240) NOT NULL,
                        unit VARCHAR(20) NOT NULL,
                        temperature_stale_hours INTEGER NOT NULL DEFAULT 24,
                        is_active BOOLEAN NOT NULL,
                        replaces_meter_id INTEGER,
                        replacement_date DATE,
                        replaced_at DATE,
                        created_at DATETIME NOT NULL,
                        community_id INTEGER NOT NULL,
                        CONSTRAINT uq_meter_community_number UNIQUE (community_id, meter_number),
                        CONSTRAINT uq_meter_replacement_previous UNIQUE (replaces_meter_id),
                        FOREIGN KEY(replaces_meter_id) REFERENCES meters (id) ON DELETE RESTRICT,
                        FOREIGN KEY(community_id) REFERENCES communities (id)
                    )
                """)
                cursor.execute("""
                    INSERT INTO meters_new
                    SELECT id, name, NULLIF(meter_number, ''), meter_type, building, location, unit, temperature_stale_hours,
                        is_active, replaces_meter_id, replacement_date, replaced_at, created_at, community_id
                    FROM meters
                """)
                cursor.execute("DROP TABLE meters")
                cursor.execute("ALTER TABLE meters_new RENAME TO meters")
                cursor.execute("CREATE INDEX ix_meters_community_id ON meters (community_id)")
            if reading_needs_rebuild:
                time_value = "reading_time" if "reading_time" in reading_columns else "'00:00:00'"
                fold_value = "reading_fold" if "reading_fold" in reading_columns else "-1"
                cursor.execute("""
                    CREATE TABLE meter_readings_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        meter_id INTEGER NOT NULL,
                        community_id INTEGER NOT NULL,
                        reading_date DATE NOT NULL,
                        reading_time TIME NOT NULL,
                        reading_fold INTEGER NOT NULL,
                        value NUMERIC(16, 3) NOT NULL,
                        rollover_modulus NUMERIC(16, 3),
                        created_by VARCHAR(255) NOT NULL,
                        is_replacement_reading BOOLEAN NOT NULL,
                        created_at DATETIME NOT NULL,
                        CONSTRAINT uq_meter_reading_timestamp_fold UNIQUE (meter_id, reading_date, reading_time, reading_fold),
                        FOREIGN KEY(meter_id) REFERENCES meters (id) ON DELETE CASCADE,
                        FOREIGN KEY(community_id) REFERENCES communities (id)
                    )
                """)
                cursor.execute(f"""
                    INSERT INTO meter_readings_new
                    SELECT id, meter_id, community_id, reading_date, {time_value}, {fold_value}, value, rollover_modulus, created_by,
                        is_replacement_reading, created_at
                    FROM meter_readings
                """)
                cursor.execute("DROP TABLE meter_readings")
                cursor.execute("ALTER TABLE meter_readings_new RENAME TO meter_readings")
                cursor.execute("CREATE INDEX ix_meter_readings_meter_id ON meter_readings (meter_id)")
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            try:
                raw.cursor().execute("PRAGMA foreign_keys=ON")
            finally:
                raw.close()
        with engine.begin() as connection:
            connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
        return

    with engine.begin() as connection:
        if meter_needs_rebuild:
            connection.execute(text("ALTER TABLE meters ALTER COLUMN meter_number DROP NOT NULL"))
        connection.execute(text("UPDATE meters SET meter_number = NULL WHERE meter_number = ''"))
        if reading_needs_rebuild:
            if "reading_time" not in reading_columns:
                connection.execute(text("ALTER TABLE meter_readings ADD COLUMN reading_time TIME NOT NULL DEFAULT '00:00:00'"))
            if ("meter_id", "reading_date") in reading_unique:
                connection.execute(text("ALTER TABLE meter_readings DROP CONSTRAINT uq_meter_reading_date"))
            if ("meter_id", "reading_date", "reading_time") in reading_unique:
                connection.execute(text("ALTER TABLE meter_readings DROP CONSTRAINT uq_meter_reading_timestamp"))
            connection.execute(text(
                "ALTER TABLE meter_readings ADD CONSTRAINT uq_meter_reading_timestamp_fold "
                "UNIQUE (meter_id, reading_date, reading_time, reading_fold)"
            ))


def seed_database():
    Base.metadata.create_all(bind=engine)
    from .work_item_links import linked_models
    for model in linked_models(sys.modules[__name__]).values():
        if "work_item_ids" not in {column["name"] for column in inspect(engine).get_columns(model.__tablename__)}:
            with engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE {model.__tablename__} ADD COLUMN work_item_ids JSON"))
                connection.execute(text(f"UPDATE {model.__tablename__} SET work_item_ids = '[]'"))
    for table_name, columns in {
        "community_units": {
            "owner_contact_ids": "JSON NOT NULL DEFAULT '[]'", "tenant_contact_ids": "JSON NOT NULL DEFAULT '[]'",
            "ownership_share_denominator": "NUMERIC(16, 4)",
            "cellar": "VARCHAR(180) NOT NULL DEFAULT ''", "notes": "TEXT NOT NULL DEFAULT ''",
            "owner_contact_id": "INTEGER REFERENCES address_contacts(id) ON DELETE SET NULL",
            "tenant_contact_id": "INTEGER REFERENCES address_contacts(id) ON DELETE SET NULL",
            "owner_address": "TEXT NOT NULL DEFAULT ''", "tenant_address": "TEXT NOT NULL DEFAULT ''",
        },
        "work_items": {"contractor_contact_id": "INTEGER"},
        "projects": {"implementing_contact_id": "INTEGER"},
        "meters": {
            "building": "VARCHAR(120) NOT NULL DEFAULT ''",
            "is_active": "BOOLEAN NOT NULL DEFAULT TRUE",
            "replaces_meter_id": "INTEGER REFERENCES meters(id) ON DELETE RESTRICT",
            "replacement_date": "DATE",
            "replaced_at": "DATE",
            "temperature_stale_hours": "INTEGER NOT NULL DEFAULT 24",
        },
        "meter_readings": {
            "is_replacement_reading": "BOOLEAN NOT NULL DEFAULT FALSE",
            "reading_time": "TIME NOT NULL DEFAULT '00:00:00'",
            "reading_fold": "INTEGER NOT NULL DEFAULT -1",
            "rollover_modulus": "NUMERIC(16, 3)",
        },
        "offers": {"contractor_contact_id": "INTEGER"},
        "warranties": {"contractor_contact_id": "INTEGER"},
        "inspections": {"contractor_id": "INTEGER", "contractor_contact_id": "INTEGER"},
        "event_notes": {"contractor_id": "INTEGER", "contractor_contact_id": "INTEGER"},
        "meeting_topics": {"appointment_id": "VARCHAR(2048)"},
        "mail_imports": {
            "graph_id": "VARCHAR(512) NOT NULL DEFAULT ''",
            "source_protocol": "VARCHAR(10) NOT NULL DEFAULT 'graph'",
            "attachments": "JSON NOT NULL DEFAULT '[]'",
            "attachment_document_ids": "JSON NOT NULL DEFAULT '[]'",
        },
    }.items():
        existing_columns = {column["name"] for column in inspect(engine).get_columns(table_name)}
        with engine.begin() as connection:
            for column, definition in columns.items():
                if column not in existing_columns:
                    connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column} {definition}"))
    migrate_meter_schema()
    from .meter_time import time_options
    with SessionLocal() as db:
        for reading in db.scalars(select(MeterReading).where(MeterReading.reading_fold == -1)):
            options = time_options(reading.reading_date, reading.reading_time)
            if options:
                reading.reading_fold = options[-1]["fold"]
        db.commit()
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_meter_replacement_previous ON meters (replaces_meter_id)"
        ))
    with SessionLocal() as db:
        for unit in db.scalars(select(CommunityUnit)):
            for prefix in ("owner", "tenant"):
                primary = getattr(unit, f"{prefix}_contact_id")
                if primary is not None and not getattr(unit, f"{prefix}_contact_ids"):
                    setattr(unit, f"{prefix}_contact_ids", [primary])
        db.commit()
    item_columns = {column["name"] for column in inspect(engine).get_columns("work_items")}
    with engine.begin() as connection:
        for column, definition in (
            ("number", "VARCHAR(80)"), ("creation_date", "DATE"), ("contractor_id", "INTEGER"),
            ("contractor_contact_name", "VARCHAR(120) NOT NULL DEFAULT ''"),
            ("contractor_contact_phone", "VARCHAR(60) NOT NULL DEFAULT ''"),
        ):
            if column not in item_columns:
                connection.execute(text(f"ALTER TABLE work_items ADD COLUMN {column} {definition}"))
        if "updated_at" not in item_columns:
            updated_at_type = WorkItem.__table__.c.updated_at.type.compile(dialect=engine.dialect)
            connection.execute(text(f"ALTER TABLE work_items ADD COLUMN updated_at {updated_at_type}"))
            connection.execute(text("UPDATE work_items SET updated_at = created_at WHERE updated_at IS NULL"))
        for row in connection.execute(text("SELECT id, created_at FROM work_items WHERE creation_date IS NULL")):
            connection.execute(text("UPDATE work_items SET creation_date = :day WHERE id = :id"),
                               {"day": str(row.created_at)[:10], "id": row.id})
        connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_work_item_number ON work_items (number)"))
    if "work_item_number" not in {column["name"] for column in inspect(engine).get_columns("event_notes")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE event_notes ADD COLUMN work_item_number VARCHAR(80)"))
    if "report_detail" not in {column["name"] for column in inspect(engine).get_columns("event_notes")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE event_notes ADD COLUMN report_detail VARCHAR(32) NOT NULL DEFAULT 'ausführlich'"))
    if "dated_notes" not in {column["name"] for column in inspect(engine).get_columns("agenda_items")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE agenda_items ADD COLUMN dated_notes JSON NOT NULL DEFAULT '[]'"))
    if "token_version" not in {column["name"] for column in inspect(engine).get_columns("users")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"))
    for table_name in ("work_items", "documents", "resolutions", "offers", "inspections", "audit_logs"):
        if "community_id" not in {column["name"] for column in inspect(engine).get_columns(table_name)}:
            with engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN community_id INTEGER REFERENCES communities(id)"))
    if "document_date" not in {column["name"] for column in inspect(engine).get_columns("documents")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN document_date DATE"))
    if "original_filename" not in {column["name"] for column in inspect(engine).get_columns("documents")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN original_filename VARCHAR(255)"))
    if "notes" not in {column["name"] for column in inspect(engine).get_columns("documents")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE documents ADD COLUMN notes TEXT NOT NULL DEFAULT ''"))
    document_columns = {column["name"] for column in inspect(engine).get_columns("documents")}
    with engine.begin() as connection:
        for column, definition in (
            ("storage_type", "VARCHAR(20) NOT NULL DEFAULT 'local'"),
            ("onedrive_drive_id", "VARCHAR(255)"),
            ("onedrive_item_id", "VARCHAR(255)"),
            ("onedrive_url", "VARCHAR(2048)"),
            ("cached_at", Document.__table__.c.cached_at.type.compile(dialect=engine.dialect)),
            ("size_bytes", "INTEGER"),
        ):
            if column not in document_columns:
                connection.execute(text(f"ALTER TABLE documents ADD COLUMN {column} {definition}"))
    if "implementing_contractor_id" not in {column["name"] for column in inspect(engine).get_columns("projects")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE projects ADD COLUMN implementing_contractor_id INTEGER"))
    project_columns = {column["name"] for column in inspect(engine).get_columns("projects")}
    with engine.begin() as connection:
        for column, size in (("contractor_contact_name", 120), ("contractor_contact_phone", 60)):
            if column not in project_columns:
                connection.execute(text(f"ALTER TABLE projects ADD COLUMN {column} VARCHAR({size}) NOT NULL DEFAULT ''"))
    if "contractor_id" not in {column["name"] for column in inspect(engine).get_columns("offers")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE offers ADD COLUMN contractor_id INTEGER REFERENCES contractors(id)"))
    offer_columns = {column["name"] for column in inspect(engine).get_columns("offers")}
    with engine.begin() as connection:
        for column in ("offer_date", "binding_until"):
            if column not in offer_columns:
                connection.execute(text(f"ALTER TABLE offers ADD COLUMN {column} VARCHAR(10) NOT NULL DEFAULT ''"))
    contractor_columns = {column["name"] for column in inspect(engine).get_columns("contractors")}
    with engine.begin() as connection:
        if "contact_email" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN contact_email VARCHAR(255) NOT NULL DEFAULT ''"))
        if "updated_at" not in contractor_columns:
            datetime_type = Contractor.__table__.c.updated_at.type.compile(dialect=engine.dialect)
            connection.execute(text(f"ALTER TABLE contractors ADD COLUMN updated_at {datetime_type}"))
            connection.execute(text("UPDATE contractors SET updated_at = created_at WHERE updated_at IS NULL"))
    if "work_item_numbers" not in {column["name"] for column in inspect(engine).get_columns("resolutions")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE resolutions ADD COLUMN work_item_numbers JSON"))
            connection.execute(text("UPDATE resolutions SET work_item_numbers = '[]' WHERE work_item_numbers IS NULL"))
    with engine.begin() as connection:
        if "trades" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN trades JSON"))
        if "mobile" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN mobile VARCHAR(80) NOT NULL DEFAULT ''"))
        if "website" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN website VARCHAR(2048) NOT NULL DEFAULT ''"))
        if "inactive" not in contractor_columns:
            connection.execute(text("ALTER TABLE contractors ADD COLUMN inactive BOOLEAN NOT NULL DEFAULT FALSE"))
    with SessionLocal() as db:
        for contractor in db.scalars(select(Contractor)):
            legacy_contact = unlisted_legacy_contractor_contact(contractor)
            if legacy_contact:
                contractor.contacts = [*contractor.contacts, legacy_contact]
        db.commit()
    db = SessionLocal()
    try:
        first_community = db.scalar(select(CommunityRecord).order_by(CommunityRecord.id))
        if not first_community:
            legacy = read_setting(db, "community", DEFAULT_COMMUNITY)
            details = CommunityInput(**legacy).model_dump()
            first_community = CommunityRecord(name=details["name"], data=details)
            db.add(first_community)
            db.flush()
        migration = db.get(AppSetting, "multiweg_migrated")
        if not migration:
            for model in (WorkItem, Document, Resolution, Offer, Inspection, AuditLog):
                db.execute(model.__table__.update().where(model.community_id.is_(None)).values(community_id=first_community.id))
            for user in db.scalars(select(User)):
                db.add(CommunityMember(user_id=user.id, community_id=first_community.id))
            for contractor in db.scalars(select(Contractor)):
                db.add(ContractorCommunity(contractor_id=contractor.id, community_id=first_community.id))
            db.add(AppSetting(key="multiweg_migrated", value="true"))
        db.commit()
        for contractor in db.scalars(select(Contractor)):
            if contractor.trades is None:
                contractor.trades = [contractor.trade]
        db.commit()
        for community in db.scalars(select(CommunityRecord)):
            data = community_data(community)
            meter_types = [dict(item) for item in data["meter_types"]]
            if not any(item["name"].casefold() == "temperatur" for item in meter_types):
                meter_types.append({"name": "Temperatur", "units": ["°C"]})
            installation_locations = list(data["installation_locations"])
            for meter in db.scalars(select(Meter).where(Meter.community_id == community.id)):
                configured = next((item for item in meter_types if item["name"].casefold() == meter.meter_type.casefold()), None)
                if configured is None:
                    meter_types.append({"name": meter.meter_type, "units": [meter.unit]})
                elif not any(unit.casefold() == meter.unit.casefold() for unit in configured["units"]):
                    configured["units"].append(meter.unit)
                if meter.installation_location and not any(
                    location.casefold() == meter.installation_location.casefold() for location in installation_locations
                ):
                    installation_locations.append(meter.installation_location)
            if ("buildings" not in community.data or "meter_types" not in community.data
                    or community.data["meter_types"] != meter_types
                    or "installation_locations" not in community.data
                    or community.data["installation_locations"] != installation_locations):
                community.data = {
                    **community.data, "buildings": data["buildings"], "meter_types": meter_types,
                    "installation_locations": installation_locations,
                }
        db.commit()
        permission_setting = db.get(AppSetting, "permissions")
        if permission_setting:
            permissions = json.loads(permission_setting.value)
            for role in ROLES:
                for area in AREAS:
                    if area not in permissions[role]:
                        permissions[role][area] = default_permissions()[role][area]
                for rights in permissions[role].values():
                    rights.setdefault("delete", role == "admin")
            permission_setting.value = json.dumps(permissions)
            db.commit()
        if db.scalar(select(User.id).limit(1)):
            return
        password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
        if not password:
            if os.getenv("APP_ENV") == "production":
                raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD is required to initialize the first administrator")
            password = "Beirat-Start-2026!"
        if len(password) < 12:
            raise RuntimeError("BOOTSTRAP_ADMIN_PASSWORD must contain at least 12 characters")
        admin = User(
            name="WEG Administrator",
            email=os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com").lower(),
            password_hash=hash_password(password),
            role="admin",
        )
        db.add(admin)
        db.flush()
        db.add_all([
            WorkItem(community_id=first_community.id, title="Angebot für Dachreparatur prüfen", category="Instandhaltung", status="In Bearbeitung", priority="Hoch", assignee="WEG Administrator", due_date="2026-11-15", description="Zwei Angebote liegen vor und müssen verglichen werden."),
            WorkItem(community_id=first_community.id, title="Heizungswartung terminieren", category="Wartung", status="Offen", priority="Mittel", assignee="WEG Administrator", due_date="2026-12-02", description="Termin mit dem Fachbetrieb abstimmen."),
            Resolution(community_id=first_community.id, number="2026-01", title="Beauftragung Dachreparatur", meeting_date="2026-09-15", status="Beschlossen", text="Die Gemeinschaft beschließt, die Dachreparatur gemäß geprüftem Angebot zu beauftragen."),
            Offer(community_id=first_community.id, supplier="Muster Dachbau GmbH", subject="Dachreparatur Haus A", amount=845000, status="Prüfung", details="Gerüst, Abdichtung und Ausbesserung."),
            Inspection(community_id=first_community.id, object_name="Haus A", inspection_type="Heizungsanlage", due_date="2026-12-02", provider="Muster Haustechnik GmbH", status="Geplant", notes="Jährliche Wartung."),
        ])
        db.commit()
    finally:
        db.close()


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


COLUMN_TABLE_KEYS = {f"collection-{area}" for area in (
    "meetings", "agenda", "units", "events", "warranties", "items", "documents",
    "resolutions", "offers", "inspections", "contractors", "users",
)} | {"meetings-overview", "activity-log", "mail-deliveries", "security-events",
     "mail-imports", "permissions", "contact-conflicts", "units-workspace"}


class ColumnOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: list[str] = Field(max_length=50)

    @field_validator("order")
    @classmethod
    def validate_order(cls, value):
        if len(set(value)) != len(value) or any(not item.strip() or len(item) > 160 for item in value):
            raise ValueError("Spalten müssen eindeutig und nicht leer sein.")
        return value


def validate_column_table(table_key: str):
    if table_key not in COLUMN_TABLE_KEYS:
        raise HTTPException(status_code=404, detail="Unbekannte Liste")


class DashboardAppointmentOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=30, ge=1, le=365)
    limit: int = Field(default=5, ge=1, le=50)
    calendar_ids: list[str] | None = Field(default=None, max_length=10)

    @field_validator("calendar_ids")
    @classmethod
    def validate_calendar_ids(cls, value):
        if value is not None and (len(value) != len(set(value)) or any(
                not 1 <= len(entry) <= 64 or not all(character.isascii() and (character.isalnum() or character == "-")
                                                   for character in entry) for entry in value)):
            raise ValueError("Kalenderkennungen müssen gültig und ohne Duplikate sein.")
        return value


DASHBOARD_STATS = ("open", "overdue", "inspections", "documents", "projects")
DASHBOARD_PANELS = ("recent", "shortcuts", "waste", "deadlines", "contacts", "appointments")
DASHBOARD_TILES = {*DASHBOARD_STATS, *DASHBOARD_PANELS, "item_trend"}


class DashboardTileSize(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    columns: Literal[3, 4, 6, 12]
    min_height: Literal[0, 240, 400] = 0


class DashboardLayoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stat_order: list[Literal["open", "overdue", "inspections", "documents", "projects"]] = Field(
        default_factory=lambda: ["open", "overdue", "inspections", "documents", "projects"], max_length=5)
    panel_order: list[Literal["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"]] = Field(
        default_factory=lambda: ["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"], max_length=6)
    hidden: list[Literal["open", "overdue", "inspections", "documents", "projects",
                         "recent", "shortcuts", "waste", "deadlines", "contacts", "appointments", "item_trend"]] = Field(default_factory=list, max_length=12)
    initially_open: list[Literal["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"]] = Field(
        default_factory=lambda: ["shortcuts", "waste", "appointments"], max_length=6)
    contact_order: list[int] = Field(default_factory=list, max_length=1000)
    appointments: DashboardAppointmentOptions = Field(default_factory=DashboardAppointmentOptions)
    tile_order: list[str] | None = Field(default=None, max_length=12)
    tile_sizes: dict[str, DashboardTileSize] = Field(default_factory=dict, max_length=12)

    @field_validator("panel_order", mode="before")
    @classmethod
    def upgrade_panel_order(cls, value):
        if isinstance(value, list) and len(value) == 5 and set(value) == {"recent", "shortcuts", "waste", "deadlines", "contacts"}:
            return [*value, "appointments"]
        return value

    @model_validator(mode="after")
    def validate_layout(self):
        if (len(set(self.stat_order)) != 5 or len(set(self.panel_order)) != 6
                or len(set(self.hidden)) != len(self.hidden) or len(set(self.contact_order)) != len(self.contact_order)
                or len(set(self.initially_open)) != len(self.initially_open)
                or any(contact_id <= 0 for contact_id in self.contact_order)):
            raise ValueError("Kachelreihenfolgen müssen vollständig und ohne Duplikate sein")
        if self.tile_order is None:
            object.__setattr__(self, "tile_order", [*self.stat_order, *self.panel_order, "item_trend"])
        if len(self.tile_order) != len(DASHBOARD_TILES) or set(self.tile_order) != DASHBOARD_TILES:
            raise ValueError("Die Kachelreihenfolge muss alle Kacheln genau einmal enthalten")
        if set(self.tile_sizes) - DASHBOARD_TILES:
            raise ValueError("Unbekannte Kachelgröße")
        return self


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


def meter_reading_output(readings: list[MeterReading]):
    from .meter_time import time_options
    from .meter_measurements import reading_difference
    def key(row):
        options = time_options(row.reading_date, row.reading_time)
        option = next((entry for entry in options if entry["fold"] == row.reading_fold), None)
        return (option["instant"] if option else datetime.max.replace(tzinfo=timezone.utc), row.id)
    ordered = sorted(readings, key=key)
    result = []
    previous_value = None
    for reading in ordered:
        value = Decimal(reading.value)
        try:
            difference = reading_difference(previous_value, value, reading.rollover_modulus)
        except ValueError:
            difference = None
        offset = next((option["offset"] for option in time_options(reading.reading_date, reading.reading_time)
                       if option["fold"] == reading.reading_fold), None)
        result.append({
            "id": reading.id,
            "meter_id": reading.meter_id,
            "reading_date": reading.reading_date,
            "reading_time": reading.reading_time,
            "reading_fold": reading.reading_fold,
            "reading_ambiguous": len(time_options(reading.reading_date, reading.reading_time)) > 1,
            "reading_offset": offset,
            "value": value,
            "rollover_modulus": reading.rollover_modulus,
            "previous_value": previous_value if offset is not None else None,
            "difference": difference if offset is not None else None,
            "created_by": reading.created_by,
            "is_replacement_reading": reading.is_replacement_reading,
            "photos": [{"id": photo.id, "original_filename": photo.original_filename} for photo in reading.photos],
        })
        previous_value = value if result[-1]["reading_offset"] is not None else previous_value
    return list(reversed(result))


def meter_output(meter: Meter):
    from .meter_time import time_options
    ordered = meter_reading_output(meter.readings)
    latest = next((entry for entry in ordered if entry["reading_offset"] is not None), None)
    current_time = datetime.now(timezone.utc)
    temperature_status, temperature_age_hours = None, None
    if meter.unit == "°C" or "temperatur" in meter.meter_type.casefold():
        past = next((entry for entry in ordered if any(
            option["fold"] == entry["reading_fold"] and option["instant"] <= current_time
            for option in time_options(entry["reading_date"], entry["reading_time"]))), None)
        latest = past
        if past:
            instant = next(option["instant"] for option in time_options(past["reading_date"], past["reading_time"])
                           if option["fold"] == past["reading_fold"])
            temperature_age_hours = (current_time - instant).total_seconds() / 3600
            temperature_status = "stale" if temperature_age_hours >= meter.temperature_stale_hours else "fresh"
        else:
            temperature_status = "no_data"
    return {
        "id": meter.id,
        "name": meter.name,
        "meter_number": meter.meter_number,
        "meter_type": meter.meter_type,
        "building": meter.building,
        "installation_location": meter.installation_location,
        "location": meter.installation_location,
        "unit": meter.unit,
        "temperature_stale_hours": meter.temperature_stale_hours,
        "temperature_status": temperature_status,
        "temperature_age_hours": temperature_age_hours,
        "is_active": meter.is_active,
        "replaces_meter_id": meter.replaces_meter_id,
        "replacement_date": meter.replacement_date,
        "replaced_at": meter.replaced_at,
        "latest_reading": latest["value"] if latest else None,
        "latest_reading_date": latest["reading_date"] if latest else None,
        "latest_reading_time": latest["reading_time"] if latest else None,
        "latest_reading_fold": latest["reading_fold"] if latest else None,
        "latest_reading_offset": latest["reading_offset"] if latest else None,
        "latest_reading_ambiguous": latest["reading_ambiguous"] if latest else False,
    }


def stale_temperature_count(db):
    return sum(meter_output(meter)["temperature_status"] == "stale"
               for meter in db.scalars(scoped_query(db, Meter).where(Meter.is_active.is_(True)))
               if meter.unit == "°C" or "temperatur" in meter.meter_type.casefold())


def validate_meter_configuration(db: Session, body: MeterInput):
    community = db.get(CommunityRecord, db.info["community_id"])
    details = community_data(community)
    configured = details["meter_types"]
    if not meter_pair_is_configured(configured, body.meter_type, body.unit):
        raise HTTPException(
            status_code=422,
            detail="Diese Zählerart und Einheit sind in den WEG-Stammdaten nicht konfiguriert.",
        )
    building_names = [building["name"] for building in details["buildings"]]
    if building_names and (
        not body.building
        or not any(name.casefold() == body.building.casefold() for name in building_names)
    ):
        raise HTTPException(status_code=422, detail="Bitte ein Gebäude aus den WEG-Stammdaten auswählen.")
    if body.building and not any(name.casefold() == body.building.casefold() for name in building_names):
        raise HTTPException(status_code=422, detail="Das ausgewählte Gebäude ist nicht in den WEG-Stammdaten konfiguriert.")
    if not any(location.casefold() == body.installation_location.casefold()
               for location in details["installation_locations"]):
        raise HTTPException(status_code=422, detail="Bitte einen Einbauort aus den WEG-Stammdaten auswählen.")


def validate_existing_meter_buildings(db: Session, community_id: int, buildings: list[BuildingInput]):
    configured_names = {building.name.casefold() for building in buildings}
    for meter in db.scalars(scoped_query(db, Meter)):
        if meter.building and meter.building.casefold() not in configured_names:
            raise HTTPException(
                status_code=409,
                detail=f"Das Gebäude von „{meter.name}“ wird noch verwendet und kann nicht entfernt oder umbenannt werden.",
            )


def validate_existing_meter_installation_locations(db: Session, locations: list[str]):
    configured_locations = {location.casefold() for location in locations}
    for meter in db.scalars(scoped_query(db, Meter)):
        if meter.installation_location and meter.installation_location.casefold() not in configured_locations:
            raise HTTPException(
                status_code=409,
                detail=f"Der Einbauort von „{meter.name}“ wird noch verwendet und kann nicht entfernt werden.",
            )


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
