from __future__ import annotations
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Literal
from fastapi import HTTPException
from pydantic import AliasChoices, BaseModel, ConfigDict, EmailStr, Field, HttpUrl, PositiveInt, TypeAdapter, field_validator, model_validator
from .calendar_feed import validate_feed_url
from .messaging import ReminderInput
from .work_item_links import WorkItemLinksInput, RecordLinksInput
from .constants import AREAS, DEFAULT_INSTALLATION_LOCATIONS, DEFAULT_METER_TYPES, NAVIGATION_IDS, ROLES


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
