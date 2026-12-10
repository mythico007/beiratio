"""Versioned WEG exchange archives; imports never overwrite existing records."""

from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import tempfile
from typing import Any, Literal
from uuid import uuid4
import zipfile

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.background import BackgroundTask

from . import main as m
from .document_limits import MAX_DOCUMENT_BYTES
from .meter_alerts import MeterAlertRuleInput
from .meter_time import meter_zone, resolve_time, time_options
from .meter_measurements import reading_difference

MAX_ARCHIVE_BYTES = 250 * 1024 * 1024
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_RECORDS = 10000
MAX_METER_PHOTO_BYTES = 10 * 1024 * 1024

AREAS = {
    "documents": (m.Document, m.DocumentInput),
    "contractors": (m.Contractor, m.ContractorInput),
    "items": (m.WorkItem, m.WorkItemInput),
    "resolutions": (m.Resolution, m.ResolutionInput),
    "offers": (m.Offer, m.OfferInput),
    "inspections": (m.Inspection, m.InspectionInput),
    "projects": (m.Project, m.ProjectInput),
    "warranties": (m.Warranty, m.WarrantyInput),
    "events": (m.EventNote, m.EventNoteInput),
    "agenda": (m.AgendaItem, m.AgendaItemInput),
    "meetings": (m.Meeting, m.MeetingInput),
    "units": (m.CommunityUnit, m.UnitInput),
    "meters": (m.Meter, m.MeterArchiveInput),
    "meter_readings": (m.MeterReading, m.MeterReadingArchiveInput),
    "meter_alert_rules": (m.MeterAlertRule, MeterAlertRuleInput),
    "contacts": (m.AddressContact, m.ContactArchiveInput),
    "appointments": (m.AppointmentActivity, m.AppointmentActivityInput),
}


class TransferRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(gt=0, strict=True)
    created_at: datetime
    data: dict[str, Any]


class TransferFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: int = Field(gt=0, strict=True)
    extension: Literal[".pdf", ".docx", ".xlsx", ".jpg", ".jpeg", ".png"]
    original_filename: str | None = Field(max_length=255)
    content_type: str = Field(min_length=1, max_length=120, pattern=r"^[^\r\n]+$")
    uploaded_by: str = Field(max_length=255)
    size: int = Field(ge=0, le=MAX_DOCUMENT_BYTES, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def path(self):
        return f"documents/{self.document_id}{self.extension}"


class TransferMeterPhoto(BaseModel):
    model_config = ConfigDict(extra="forbid")
    photo_id: int = Field(gt=0, strict=True)
    reading_id: int = Field(gt=0, strict=True)
    extension: Literal[".jpg", ".jpeg", ".png"]
    original_filename: str = Field(min_length=1, max_length=255)
    content_type: Literal["image/jpeg", "image/png"]
    size: int = Field(ge=0, le=MAX_METER_PHOTO_BYTES, strict=True)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def path(self):
        return f"meter-photos/{self.photo_id}{self.extension}"


class TransferArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["beiratio-weg"]
    version: Literal[1, 2, 3]
    meter_timezone: str | None = Field(default=None, max_length=128)
    exported_at: datetime
    community: m.CommunityInput
    records: dict[str, list[TransferRecord]]
    files: list[TransferFile] = Field(max_length=MAX_RECORDS)
    meter_photos: list[TransferMeterPhoto] = Field(default_factory=list, max_length=MAX_RECORDS)
    history: dict[str, Any] | None = None


def fail(detail):
    raise HTTPException(status_code=400, detail=detail)


def export_community(db, user):
    community = db.get(m.CommunityRecord, db.info["community_id"])
    records = {}
    files = []
    paths = []
    total = 0
    for area, (model, schema) in AREAS.items():
        rows = list(db.scalars(m.scoped_query(db, model).order_by(model.id)))
        if area == "contacts":
            rows = [row for row in rows if not row.deleted]
        records[area] = []
        for row in rows:
            data = {key: getattr(row, key) for key in schema.model_fields if key not in {"community_ids", "create_work_item", "link_changes"}}
            if area == "meetings":
                data["linked_records"] = row.linked_records or {}
            if area == "contractors":
                data["work_item_ids"] = m.contractor_data(db, user, row)["work_item_ids"]
            if area == "contractors":
                data["contacts"] = [
                    {"id": contact.id, "name": contact.name, "phone": contact.phone, "email": contact.email}
                    for contact in row.contacts
                ]
            if area == "documents":
                data.update(storage_type=row.storage_type, onedrive_drive_id=row.onedrive_drive_id,
                            onedrive_item_id=row.onedrive_item_id, onedrive_url=row.onedrive_url,
                            original_filename=row.original_filename, content_type=row.content_type,
                            uploaded_by=row.uploaded_by, size_bytes=row.size_bytes)
            records[area].append({"id": row.id, "created_at": row.created_at.isoformat(), "data": data})
        if sum(len(values) for values in records.values()) > MAX_RECORDS:
            raise HTTPException(413, "Der WEG-Export ist auf 10.000 Datensätze begrenzt.")
        if area != "documents":
            continue
        for row in rows:
            if row.storage_type == "onedrive":
                continue
            path = m.UPLOAD_DIR / row.filename
            if not path.is_file() or path.is_symlink() or path.parent.resolve() != m.UPLOAD_DIR.resolve():
                raise HTTPException(409, f"Dokumentdatei fehlt oder ist nicht lesbar: {row.name}")
            size = path.stat().st_size
            total += size
            if size > MAX_DOCUMENT_BYTES or total > MAX_ARCHIVE_BYTES - MAX_MANIFEST_BYTES:
                raise HTTPException(413, "Die Dokumentdateien überschreiten die Exportgrenze von 240 MiB.")
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            descriptor = TransferFile(
                document_id=row.id, extension=path.suffix.lower(), original_filename=row.original_filename,
                content_type=row.content_type, uploaded_by=row.uploaded_by, size=size, sha256=digest,
            )
            files.append(descriptor)
            paths.append((path, descriptor.path))
    active_contacts = {row["id"] for row in records["contacts"]}
    for row in records["units"]:
        for field in ("owner_contact_id", "tenant_contact_id"):
            multiple = f"{field}s"
            ids = row["data"][multiple] or ([row["data"][field]] if row["data"][field] else [])
            row["data"][multiple] = [value for value in ids if value in active_contacts]
            row["data"][field] = row["data"][multiple][0] if row["data"][multiple] else None
    meter_photos = []
    for reading in db.scalars(m.scoped_query(db, m.MeterReading)):
        for photo in reading.photos:
            path = m.UPLOAD_DIR / photo.filename
            extension = path.suffix.lower()
            if (extension not in {".jpg", ".jpeg", ".png"} or path.name != photo.filename
                    or not path.is_file() or path.is_symlink() or path.parent.resolve() != m.UPLOAD_DIR.resolve()):
                raise HTTPException(409, "Ein Zählerstand-Bild fehlt oder ist nicht lesbar.")
            size = path.stat().st_size
            if size > MAX_METER_PHOTO_BYTES:
                raise HTTPException(413, "Ein Zählerstand-Bild überschreitet die Exportgrenze von 10 MiB.")
            total += size
            if total > MAX_ARCHIVE_BYTES - MAX_MANIFEST_BYTES:
                raise HTTPException(413, "Dokumente und Zählerstand-Bilder überschreiten die Exportgrenze von 240 MiB.")
            with path.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            descriptor = TransferMeterPhoto(
                photo_id=photo.id, reading_id=reading.id, extension=extension,
                original_filename=photo.original_filename, content_type=photo.content_type, size=size, sha256=digest,
            )
            meter_photos.append(descriptor)
            paths.append((path, descriptor.path))
    history, archived_paths = m.history_service["export_document_versions"](db, user)
    if sum(len(values) for values in records.values()) + len(meter_photos) + len(history["versions"]) > MAX_RECORDS:
        raise HTTPException(413, "Fachdaten und archivierte Dateistände überschreiten 10.000 Einträge.")
    paths.extend(archived_paths)
    total += sum(path.stat().st_size for path, _ in archived_paths)
    if total > MAX_ARCHIVE_BYTES - MAX_MANIFEST_BYTES:
        raise HTTPException(413, "Aktuelle und archivierte Dokumentdateien überschreiten die Exportgrenze von 240 MiB.")
    details = {key: value for key, value in m.community_data(community).items() if key not in {"id", "active"}}
    details["reminders"] = m.ReminderInput().model_dump()
    manifest = TransferArchive(
        format="beiratio-weg", version=3, meter_timezone=str(meter_zone()), exported_at=datetime.now(timezone.utc),
        community=m.CommunityInput(**details),
        records=records, files=files, meter_photos=meter_photos, history=history,
    ).model_dump_json().encode("utf-8")
    if len(manifest) > MAX_MANIFEST_BYTES:
        raise HTTPException(413, "Die WEG-Metadaten überschreiten die Exportgrenze von 10 MiB.")
    temporary = tempfile.TemporaryDirectory(prefix="beiratio-export-")
    try:
        target = Path(temporary.name) / "export.zip"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", manifest)
            for path, name in paths:
                archive.write(path, name)
        if target.stat().st_size > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "Das Exportarchiv überschreitet die Grenze von 250 MiB.")
        m.record_audit(db, user, "export", "community", community.id,
                       json.dumps({area: len(rows) for area, rows in records.items()}))
        db.commit()
        return FileResponse(target, media_type="application/zip",
                            filename=f"beiratio-weg-{community.id}-{datetime.now():%Y%m%d-%H%M%S}.zip",
                            background=BackgroundTask(temporary.cleanup))
    except (OSError, ValueError, SQLAlchemyError, HTTPException):
        temporary.cleanup()
        raise


def validate_archive(archive, legacy_meter_timezone=""):
    entries = archive.infolist()
    names = [entry.filename for entry in entries]
    if len(names) != len(set(names)) or len(names) > MAX_RECORDS + 1:
        fail("Das ZIP enthält doppelte oder zu viele Einträge.")
    if any(entry.flag_bits & 1 or entry.is_dir() or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
           for entry in entries):
        fail("Verschlüsselte ZIPs, Verzeichnisse oder dieses Kompressionsverfahren werden nicht unterstützt.")
    if sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES:
        fail("Der entpackte Inhalt darf höchstens 250 MiB umfassen.")
    if "manifest.json" not in names or archive.getinfo("manifest.json").file_size > MAX_MANIFEST_BYTES:
        fail("manifest.json fehlt oder überschreitet 10 MiB.")
    snapshot = TransferArchive.model_validate_json(archive.read("manifest.json"))
    source_zone = snapshot.meter_timezone or legacy_meter_timezone.strip()
    if snapshot.version >= 3 and not snapshot.meter_timezone:
        fail("Die Messzeit-Zeitzone fehlt im WEG-Archiv.")
    if snapshot.records.get("meter_readings") and not source_zone:
        raise HTTPException(409, "Dieses ältere Archiv enthält Messwerte ohne Zeitzonenangabe. Bitte die ursprüngliche Messzeit-Zeitzone ausdrücklich bestätigen.")
    if source_zone and source_zone != str(meter_zone()):
        raise HTTPException(409, f"Die Messzeit-Zeitzone des Archivs ({source_zone}) stimmt nicht mit der Zielzeitzone ({meter_zone()}) überein. Import abgebrochen.")
    if "warranties" not in snapshot.records:
        snapshot.records["warranties"] = []
    if "events" not in snapshot.records:
        snapshot.records["events"] = []
    if "agenda" not in snapshot.records:
        snapshot.records["agenda"] = []
    if "meetings" not in snapshot.records:
        snapshot.records["meetings"] = []
    if "appointments" not in snapshot.records:
        snapshot.records["appointments"] = []
    if "units" not in snapshot.records:
        snapshot.records["units"] = []
    if "meters" not in snapshot.records:
        snapshot.records["meters"] = []
    if "meter_readings" not in snapshot.records:
        snapshot.records["meter_readings"] = []
    if "meter_alert_rules" not in snapshot.records:
        snapshot.records["meter_alert_rules"] = []
    if "contacts" not in snapshot.records:
        snapshot.records["contacts"] = []
    if (set(snapshot.records) != set(AREAS)
            or sum(map(len, snapshot.records.values())) + len(snapshot.meter_photos) > MAX_RECORDS):
        fail("Die Fachbereiche sind unvollständig oder es sind zu viele Datensätze enthalten.")
    for area, (_, schema) in AREAS.items():
        rows = snapshot.records[area]
        if len({row.id for row in rows}) != len(rows):
            fail(f"Doppelte Datensatznummern im Bereich {area}.")
        expected = set(schema.model_fields) - {"community_ids", "create_work_item", "link_changes"}
        optional = set()
        if area == "documents":
            optional = {"storage_type", "onedrive_drive_id", "onedrive_item_id", "onedrive_url",
                        "original_filename", "content_type", "uploaded_by", "size_bytes"}
        if area == "meetings":
            optional = {"linked_records", "community_id", "appointment_id"}
        for row in rows:
            if "work_item_ids" in schema.model_fields:
                row.data = {"work_item_ids": [], **row.data}
            if area == "items":
                row.data = {"number": None, "creation_date": row.created_at.date().isoformat(),
                            "contractor_id": None, "contractor_contact_id": None,
                            "contractor_contact_name": "", "contractor_contact_phone": "", **row.data}
            if area == "events":
                row.data = {"work_item_number": None, "contractor_id": None, "contractor_contact_id": None, **row.data}
            if area == "agenda":
                row.data = {"dated_notes": [], **row.data}
            if area == "resolutions":
                row.data = {"work_item_numbers": [], **row.data}
            if area == "contractors":
                row.data = {"contact_email": "", "contacts": None, **row.data}
            if area in ("offers", "warranties"):
                row.data = {"contractor_contact_id": None, **row.data}
            if area == "inspections":
                row.data = {"contractor_id": None, "contractor_contact_id": None, **row.data}
            if area == "projects":
                row.data = {"implementing_contact_id": None, **row.data}
            if area == "units":
                row.data = {"owner_contact_ids": None, "tenant_contact_ids": None, **row.data}
            if area == "meters":
                legacy_location = row.data.pop("location", None)
                row.data = {
                    "building": "", "is_active": True, "replaces_meter_id": None,
                    "replacement_date": None, "replaced_at": None, "temperature_stale_hours": 24, **row.data,
                }
                if "installation_location" not in row.data and legacy_location is not None:
                    row.data["installation_location"] = legacy_location
            if area == "meter_readings":
                row.data = {"is_replacement_reading": False, "reading_time": "00:00:00", "reading_fold": None,
                            "rollover_modulus": None, **row.data}
            if not expected.issubset(row.data) or set(row.data) - expected - optional:
                fail(f"Unbekannte oder fehlende Datenfelder im Bereich {area}.")
            data = schema.model_validate({key: value for key, value in row.data.items() if key != "linked_records"}).model_dump(
                mode="json", exclude={"community_ids", "create_work_item", "link_changes"})
            if area == "meter_readings" and data["reading_fold"] is None:
                options = time_options(m.date.fromisoformat(data["reading_date"]), m.time.fromisoformat(data["reading_time"]))
                data["reading_fold"] = options[-1]["fold"] if options else -1
            if area == "meetings":
                data["linked_records"] = row.data.get("linked_records", {})
            if area == "documents":
                data.update({key: row.data.get(key) for key in optional})
                data["storage_type"] = data["storage_type"] or "local"
                if data["size_bytes"] is not None and (type(data["size_bytes"]) is not int or data["size_bytes"] < 0):
                    fail("Dokumentengröße muss eine nicht-negative Bytezahl sein.")
                if data["storage_type"] not in {"local", "onedrive"}:
                    fail("Unbekannter Dokumentenspeicher.")
                if data["storage_type"] == "onedrive" and not all(
                    isinstance(data[key], str) and data[key] for key in ("onedrive_drive_id", "onedrive_item_id", "onedrive_url")
                ):
                    fail("OneDrive-Dokument enthält unvollständige Verknüpfungsdaten.")
            row.data = data
    document_ids = {row.id for row in snapshot.records["documents"]}
    item_ids = {row.id for row in snapshot.records["items"]}
    allowed_meeting_areas = {"documents", "contractors", "projects", "warranties", "offers",
                             "inspections", "resolutions", "events", "agenda", "appointments"}
    for row in snapshot.records["meetings"]:
        links = row.data["linked_records"]
        if not isinstance(links, dict) or set(links) - allowed_meeting_areas:
            fail("Ungültige Besprechungsverknüpfungen.")
        count = 0
        for area, ids in links.items():
            if (not isinstance(ids, list) or any(type(value) is not int or value <= 0 for value in ids)
                    or len(ids) != len(set(ids)) or not set(ids).issubset({entry.id for entry in snapshot.records[area]})):
                fail("Eine Besprechungsverknüpfung verweist auf einen fehlenden Eintrag.")
            count += len(ids)
        if count > 100:
            fail("Zu viele Besprechungsverknüpfungen.")
    for area, rows in snapshot.records.items():
        for row in rows:
            if not set(row.data.get("work_item_ids") or []).issubset(item_ids):
                fail("Eine Vorgangsverknüpfung verweist auf einen fehlenden Vorgang.")
    contractor_ids = {row.id for row in snapshot.records["contractors"]}
    unit_ids = {row.id for row in snapshot.records["units"]}
    if any(not set(building.unit_ids).issubset(unit_ids) for building in snapshot.community.buildings):
        fail("Ein Gebäude verweist auf eine fehlende Einheit.")
    meter_ids = {row.id for row in snapshot.records["meters"]}
    meter_reading_ids = {row.id for row in snapshot.records["meter_readings"]}
    reading_dates = set()
    meter_rows = {row.id: row for row in snapshot.records["meters"]}
    replacement_previous_ids = set()
    replacement_readings = {
        (row.data["meter_id"], row.data["reading_date"]): row.data
        for row in snapshot.records["meter_readings"] if row.data["is_replacement_reading"]
    }
    for row in snapshot.records["meters"]:
        data = row.data
        previous_id = data["replaces_meter_id"]
        if previous_id is None:
            if data["replacement_date"] is not None:
                fail("Ein Zähler ohne Vorgänger darf kein Wechseldatum enthalten.")
            continue
        previous = meter_rows.get(previous_id)
        if (previous is None or previous_id == row.id or previous_id in replacement_previous_ids
                or data["replacement_date"] is None or previous.data["is_active"]
                or previous.data["replaced_at"] != data["replacement_date"]
                or previous.data["meter_type"].casefold() != data["meter_type"].casefold()
                or previous.data["unit"].casefold() != data["unit"].casefold()):
            fail("Ein Zählerwechsel ist unvollständig oder verweist auf einen ungültigen Vorgänger.")
        replacement_previous_ids.add(previous_id)
        date_key = data["replacement_date"]
        old_boundary = replacement_readings.get((previous_id, date_key))
        new_boundary = replacement_readings.get((row.id, date_key))
        if old_boundary is None or new_boundary is None:
            fail("Zu einem Zählerwechsel fehlen End- oder Startstand.")
    for row in snapshot.records["meters"]:
        has_successor = row.id in replacement_previous_ids
        if (has_successor != (row.data["replaced_at"] is not None)
                or row.data["is_active"] == has_successor):
            fail("Der Aktiv-Status eines Zählers passt nicht zu seiner Wechselhistorie.")
    for row in snapshot.records["meter_readings"]:
        data = row.data
        if data["meter_id"] not in meter_ids:
            fail("Eine Zählerablesung verweist auf einen fehlenden Zähler.")
        key = (data["meter_id"], data["reading_date"], data.get("reading_time", "00:00:00"), data["reading_fold"])
        if key in reading_dates:
            fail("Ein Zähler enthält mehrere Ablesungen am selben Datum.")
        reading_dates.add(key)
    readings_by_meter = {}
    for row in snapshot.records["meter_readings"]:
        readings_by_meter.setdefault(row.data["meter_id"], []).append(row)
    for meter_id, rows in readings_by_meter.items():
        if not any(row.data["rollover_modulus"] is not None for row in rows):
            continue
        meter = meter_rows[meter_id].data
        if meter["unit"] == "°C" or "temperatur" in meter["meter_type"].casefold():
            fail("Ein Temperaturfühler darf keinen Zählerüberlauf enthalten.")
        try:
            rows.sort(key=lambda row: resolve_time(m.date.fromisoformat(row.data["reading_date"]),
                m.time.fromisoformat(row.data["reading_time"]), row.data["reading_fold"])["instant"])
            previous = None
            for row in rows:
                data = row.data
                if data["rollover_modulus"] is not None:
                    if previous is None:
                        fail("Ein Zählerüberlauf im Archiv benötigt einen vorherigen Stand.")
                    reading_difference(previous, data["value"], data["rollover_modulus"])
                previous = data["value"]
        except ValueError as error:
            fail(f"Ungültiger Zählerüberlauf im Archiv: {error}")
    for row in snapshot.records["meter_alert_rules"]:
        if row.data.get("meter_id") is not None and row.data["meter_id"] not in meter_ids:
            fail("Eine Zählerüberwachungs-Regel verweist auf einen fehlenden Zähler.")
    if (len({photo.photo_id for photo in snapshot.meter_photos}) != len(snapshot.meter_photos)
            or any(photo.reading_id not in meter_reading_ids for photo in snapshot.meter_photos)):
        fail("Zählerstand-Bilder verweisen auf eine fehlende Ablesung oder enthalten doppelte IDs.")
    if any(
        {"image/jpeg": {".jpg", ".jpeg"}, "image/png": {".png"}}[photo.content_type].isdisjoint({photo.extension})
        for photo in snapshot.meter_photos
    ):
        fail("Der Dateityp eines Zählerstand-Bildes stimmt nicht mit seiner Endung überein.")
    address_kinds = {row.id: row.data["kind"] for row in snapshot.records["contacts"]}
    for row in snapshot.records["units"]:
        for field, kind in (("owner_contact_id", "owners"), ("tenant_contact_id", "tenants")):
            ids = row.data.get(f"{field}s")
            if ids is None:
                ids = [row.data[field]] if row.data.get(field) is not None else []
            if any(address_kinds.get(contact_id) != kind for contact_id in ids):
                fail("Eine Einheit verweist auf einen fehlenden Kontakt oder das falsche Adressbuch.")
    from . import vcard
    for row in snapshot.records["contacts"]:
        try:
            row.data["vcard"] = vcard.normalize(row.data["vcard"])
        except ValueError as error:
            fail(str(error))
        if row.data.get("unit_id") is not None and (
            row.data["unit_id"] not in unit_ids or row.data["kind"] == "contractors"
        ):
            fail("Ein Kontakt verweist auf eine fehlende oder unzulässige Einheit.")
        if row.data.get("contractor_id") is not None and (
            row.data["contractor_id"] not in contractor_ids or row.data["kind"] != "contractors"
        ):
            fail("Ein Kontakt verweist auf eine fehlende oder unzulässige Firma.")
    contact_owners = {
        contact["id"]: row.id
        for row in snapshot.records["contractors"]
        for contact in (row.data.get("contacts") or [])
        if contact.get("id") is not None
    }
    local_document_ids = {row.id for row in snapshot.records["documents"] if row.data["storage_type"] == "local"}
    if {file.document_id for file in snapshot.files} != local_document_ids or len(snapshot.files) != len(local_document_ids):
        fail("Dokumentdateien und Dokumentdaten stimmen nicht überein.")
    historical = m.history_service["validate_document_versions"](snapshot.history) if snapshot.history is not None else None
    if historical and sum(map(len, snapshot.records.values())) + len(snapshot.meter_photos) + len(historical.versions) > MAX_RECORDS:
        fail("Fachdaten und archivierte Dateistände überschreiten 10.000 Einträge.")
    history_paths = {version.path for version in historical.versions} if historical else set()
    if set(names) != {"manifest.json", *(file.path for file in snapshot.files),
                      *(photo.path for photo in snapshot.meter_photos), *history_paths}:
        fail("Das ZIP enthält unerwartete oder fehlende Dateien.")
    for area in ("items", "resolutions", "offers", "inspections", "warranties", "projects"):
        for row in snapshot.records[area]:
            if not set(row.data["document_ids"] or []).issubset(document_ids):
                fail("Eine Dokumentverknüpfung verweist auf ein fehlendes Dokument.")
            if area in ("items", "offers", "warranties", "inspections", "events") and row.data.get("contractor_id") is not None and row.data["contractor_id"] not in contractor_ids:
                fail("Ein Angebot verweist auf eine fehlende Firma.")
    for area in ("items", "offers", "warranties", "inspections", "events"):
        for row in snapshot.records[area]:
            contact_id = row.data.get("contractor_contact_id")
            if contact_id is not None and contact_owners.get(contact_id) != row.data.get("contractor_id"):
                fail("Ein Datensatz verweist auf einen Ansprechpartner einer anderen oder fehlenden Firma.")
    for row in snapshot.records["projects"]:
        links = [(row.data.get("implementing_contractor_id"), row.data.get("implementing_contact_id"))]
        links.extend((entry.get("contractor_id"), entry.get("contractor_contact_id"))
                     for entry in row.data["tasks"] + row.data["milestones"])
        if any(contact_id is not None and contact_owners.get(contact_id) != contractor_id
               for contractor_id, contact_id in links):
            fail("Ein Projekt verweist auf einen Ansprechpartner einer anderen oder fehlenden Firma.")
    numbers = [row.data["number"] for row in snapshot.records["items"] if row.data["number"]]
    if len(set(numbers)) != len(numbers):
        fail("Das Archiv enthält doppelte Vorgangsnummern.")
    if any(row.data["work_item_number"] and row.data["work_item_number"] not in numbers for row in snapshot.records["events"]):
        fail("Eine Ereignisnotiz verweist auf einen fehlenden Vorgang.")
    if any(not set(row.data["work_item_numbers"]).issubset(numbers) for row in snapshot.records["resolutions"]):
        fail("Ein Beschluss verweist auf einen fehlenden Vorgang.")
    for file in snapshot.files:
        info = archive.getinfo(file.path)
        if info.file_size != file.size or hashlib.sha256(archive.read(info)).hexdigest() != file.sha256:
            fail("Die Größe oder Prüfsumme einer Dokumentdatei stimmt nicht überein.")
    for photo in snapshot.meter_photos:
        info = archive.getinfo(photo.path)
        if info.file_size != photo.size or hashlib.sha256(archive.read(info)).hexdigest() != photo.sha256:
            fail("Ein Zählerstand-Bild ist beschädigt oder unvollständig.")
    if historical:
        for version in historical.versions:
            info = archive.getinfo(version.path)
            if info.file_size != version.size or hashlib.sha256(archive.read(info)).hexdigest() != version.sha256:
                fail("Eine archivierte Dateiversion ist beschädigt oder unvollständig.")
    return snapshot


def import_community(upload: UploadFile, name: str, db, user, legacy_meter_timezone=""):
    name = name.strip()
    if not name or len(name) > 180:
        fail("Der Name der neuen WEG muss zwischen 1 und 180 Zeichen lang sein.")
    written = []
    try:
        with tempfile.TemporaryFile() as incoming:
            total = 0
            while chunk := upload.file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise HTTPException(413, "Das Importarchiv darf höchstens 250 MiB groß sein.")
                incoming.write(chunk)
            incoming.seek(0)
            with zipfile.ZipFile(incoming) as archive:
                snapshot = validate_archive(archive, legacy_meter_timezone)
                numbers = [row.data["number"] for row in snapshot.records["items"] if row.data["number"]]
                if numbers and db.scalar(m.select(m.WorkItem.id).where(m.WorkItem.number.in_(numbers)).limit(1)) is not None:
                    raise HTTPException(409, "Mindestens eine Vorgangsnummer wird bereits verwendet. Import abgebrochen.")
                details = snapshot.community.model_dump()
                details["name"] = name
                details["reminders"] = m.ReminderInput().model_dump()
                for row in snapshot.records["meters"]:
                    location = row.data["installation_location"]
                    if location and not any(
                        configured.casefold() == location.casefold()
                        for configured in details["installation_locations"]
                    ):
                        details["installation_locations"].append(location)
                community = m.CommunityRecord(name=name, data=details)
                db.add(community)
                db.flush()
                documents = {}
                contractors = {}
                contractor_contacts = {}
                items = {}
                units = {}
                meters = {}
                pending_meter_replacements = []
                meter_readings = {}
                address_contacts = {}
                pending_unit_contacts = []
                pending_links = []
                record_ids = {area: {} for area in AREAS}
                pending_meeting_links = []
                descriptors = {file.document_id: file for file in snapshot.files}
                photos_by_reading = {}
                for descriptor in snapshot.meter_photos:
                    photos_by_reading.setdefault(descriptor.reading_id, []).append(descriptor)
                for area, (model, _) in AREAS.items():
                    for row in snapshot.records[area]:
                        data = dict(row.data)
                        meeting_links = data.pop("linked_records", {}) if area == "meetings" else None
                        work_item_ids = data.pop("work_item_ids", []) or []
                        contacts = data.pop("contacts", None) if area == "contractors" else None
                        linked = data.pop("document_ids", []) or []
                        if area == "meters":
                            meter_archive = m.MeterArchiveInput(**data)
                            data = meter_archive.model_dump()
                            pending_meter_replacements.append((row.id, data["replaces_meter_id"]))
                            data["replaces_meter_id"] = None
                        if area == "items":
                            data["creation_date"] = m.WorkItemInput(**data).creation_date
                        if area == "projects":
                            project = m.ProjectInput(**data)
                            data["start_date"] = project.start_date
                            data["end_date"] = project.end_date
                            if project.implementing_contractor_id is not None:
                                data["implementing_contractor_id"] = contractors[project.implementing_contractor_id].id
                            if project.implementing_contact_id is not None:
                                data["implementing_contact_id"] = contractor_contacts[project.implementing_contact_id].id
                            data["tasks"] = [
                                {**task.model_dump(mode="json"),
                                 "contractor_id": contractors[task.contractor_id].id if task.contractor_id else None,
                                 "contractor_contact_id": contractor_contacts[task.contractor_contact_id].id if task.contractor_contact_id else None}
                                for task in project.tasks
                            ]
                            data["milestones"] = [
                                {**task.model_dump(mode="json"),
                                 "contractor_id": contractors[task.contractor_id].id if task.contractor_id else None,
                                 "contractor_contact_id": contractor_contacts[task.contractor_contact_id].id if task.contractor_contact_id else None}
                                for task in project.milestones
                            ]
                        if area == "warranties":
                            warranty = m.WarrantyInput(**data)
                            data["start_date"], data["end_date"] = warranty.start_date, warranty.end_date
                        if area == "events":
                            data["event_date"] = m.EventNoteInput(**data).event_date
                        if area == "agenda":
                            data["meeting_date"] = m.AgendaItemInput(**data).meeting_date
                        if area == "meetings":
                            meeting = m.MeetingInput(**data)
                            for field in ("creation_date", "meeting_date", "follow_up_date"):
                                data[field] = getattr(meeting, field)
                        if area == "units":
                            data = m.UnitInput(**data).model_dump()
                            assignment = []
                            for prefix in ("owner", "tenant"):
                                primary = data.pop(f"{prefix}_contact_id")
                                ids = data.pop(f"{prefix}_contact_ids")
                                assignment.append(ids if ids is not None else ([primary] if primary is not None else []))
                            pending_unit_contacts.append((row.id, *assignment))
                        if area == "meter_readings":
                            meter = meters[data["meter_id"]]
                            data["meter_id"] = meter.id
                            reading = m.MeterReadingArchiveInput(**data)
                            if reading.value < 0 and meter.unit != "°C" and "temperatur" not in meter.meter_type.casefold():
                                fail("Negative Messwerte sind nur für Temperaturfühler zulässig.")
                            data["reading_date"] = reading.reading_date
                            data["reading_time"] = reading.reading_time
                            data["reading_fold"] = reading.reading_fold
                            data["value"] = reading.value
                            data["rollover_modulus"] = reading.rollover_modulus
                        if area == "meter_alert_rules":
                            rule = MeterAlertRuleInput(**data)
                            data = rule.model_dump()
                            if rule.meter_id is not None:
                                data["meter_id"] = meters[rule.meter_id].id
                        if area == "contacts":
                            from . import vcard
                            data["vcard"] = vcard.normalize(data["vcard"])
                            data["uid"] = vcard.first(data["vcard"], "UID")
                            if data.get("unit_id") is not None:
                                data["unit_id"] = units[data["unit_id"]].id
                            if data.get("contractor_id") is not None:
                                data["contractor_id"] = contractors[data["contractor_id"]].id
                        if area == "documents":
                            if data["storage_type"] == "onedrive":
                                extension = Path(data["original_filename"] or data["name"]).suffix.lower()
                                if extension not in m.ALLOWED_EXTENSIONS:
                                    fail("OneDrive-Dokument hat einen nicht unterstützten Dateityp.")
                                data.update(filename=uuid4().hex + extension,
                                            original_filename=data["original_filename"] or data["name"] + extension,
                                            content_type=data["content_type"] or "application/octet-stream",
                                            uploaded_by=data["uploaded_by"] or "OneDrive")
                                data["cached_at"] = None
                            else:
                                descriptor = descriptors[row.id]
                                stored = uuid4().hex + descriptor.extension
                                path = m.UPLOAD_DIR / stored
                                with path.open("xb") as handle:
                                    written.append(path)
                                    handle.write(archive.read(descriptor.path))
                                data.update(filename=stored, original_filename=descriptor.original_filename,
                                            content_type=descriptor.content_type, uploaded_by=descriptor.uploaded_by,
                                            size_bytes=descriptor.size)
                            document = m.DocumentInput(**row.data)
                            data["document_date"] = document.document_date
                            data["notes"] = document.notes
                        if area in ("items", "offers", "warranties", "inspections", "events") and data.get("contractor_id") is not None:
                            data["contractor_id"] = contractors[data["contractor_id"]].id
                        if data.get("contractor_contact_id") is not None:
                            data["contractor_contact_id"] = contractor_contacts[data["contractor_contact_id"]].id
                        record = model(**data, created_at=row.created_at)
                        if area == "contractors":
                            record.memberships = [m.ContractorCommunity(community_id=community.id)]
                            record.contacts = [
                                m.ContractorContact(name=contact["name"], phone=contact["phone"], email=contact["email"])
                                for contact in (contacts or [])
                            ]
                        else:
                            record.community_id = community.id
                        if area in ("items", "resolutions", "offers", "inspections", "warranties", "projects"):
                            record.documents = [documents[old_id] for old_id in linked]
                        db.add(record)
                        db.flush()
                        record_ids[area][row.id] = record.id
                        if area == "meetings":
                            pending_meeting_links.append((record, meeting_links))
                        if isinstance(record, m.HasWorkItems):
                            pending_links.append((record, work_item_ids))
                        if area == "items":
                            items[row.id] = record
                        if area == "units":
                            units[row.id] = record
                        if area == "meters":
                            meters[row.id] = record
                        if area == "meter_readings":
                            meter_readings[row.id] = record
                            for descriptor in photos_by_reading.get(row.id, []):
                                stored = uuid4().hex + descriptor.extension
                                path = m.UPLOAD_DIR / stored
                                with path.open("xb") as handle:
                                    written.append(path)
                                    handle.write(archive.read(descriptor.path))
                                record.photos.append(m.MeterReadingPhoto(
                                    filename=stored, original_filename=descriptor.original_filename,
                                    content_type=descriptor.content_type,
                                ))
                        if area == "contacts":
                            address_contacts[row.id] = record
                        if area == "documents":
                            documents[row.id] = record
                        if area == "contractors":
                            contractors[row.id] = record
                            db.flush()
                            for old_contact, new_contact in zip(contacts or [], record.contacts):
                                if old_contact.get("id") is not None:
                                    contractor_contacts[old_contact["id"]] = new_contact
                for new_meter_id, previous_meter_id in pending_meter_replacements:
                    if previous_meter_id is not None:
                        meters[new_meter_id].replaces_meter_id = meters[previous_meter_id].id
                for unit_id, owner_ids, tenant_ids in pending_unit_contacts:
                    for prefix, ids in (("owner", owner_ids), ("tenant", tenant_ids)):
                        if ids:
                            m.set_unit_contacts(units[unit_id], prefix, [address_contacts[value] for value in ids])
                community.data = {
                    **community.data,
                    "buildings": [
                        {**building.model_dump(), "unit_ids": [units[unit_id].id for unit_id in building.unit_ids]}
                        for building in snapshot.community.buildings
                    ],
                }
                for record, work_item_ids in pending_links:
                    record.work_item_ids = [items[value].id for value in work_item_ids]
                for record, links in pending_meeting_links:
                    record.linked_records = {area: [record_ids[area][value] for value in ids]
                                             for area, ids in links.items()}
                db.info["community_id"] = community.id
                if snapshot.history is not None:
                    m.history_service["import_document_versions"](
                        db, user, snapshot.history, {old_id: document.id for old_id, document in documents.items()},
                        archive.read,
                        work_item_id_map={old_id: item.id for old_id, item in items.items()},
                    )
                m.record_audit(db, user, "import", "community", community.id, json.dumps({
                    "source_name": snapshot.community.name,
                    "records": {area: len(rows) for area, rows in snapshot.records.items()},
                }, ensure_ascii=False))
                db.commit()
                return m.community_data(community)
    except (HTTPException, OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError, SQLAlchemyError) as error:
        db.rollback()
        for path in written:
            path.unlink(missing_ok=True)
        if isinstance(error, HTTPException):
            raise
        if isinstance(error, (ValidationError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError)):
            raise HTTPException(400, "Ungültiges oder beschädigtes Beiratio-WEG-Archiv (Formatversion 1, 2 oder 3 erforderlich).") from error
        logging.getLogger(__name__).exception("WEG-Import fehlgeschlagen")
        raise HTTPException(500, "Import fehlgeschlagen. Es wurden keine Daten übernommen; bitte Serverprotokoll und Speicherplatz prüfen.") from error
