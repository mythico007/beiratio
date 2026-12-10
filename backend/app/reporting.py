"""WEG-scoped warranties and explicitly allowlisted, configurable reports."""

from datetime import date, datetime, timedelta, timezone
import base64
from decimal import Decimal
from io import BytesIO
import json
import logging
from pathlib import Path
import shutil
import subprocess
import uuid
import zipfile
import zlib
from typing import Any, Literal

from fastapi import Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, JSON, String, Table, Text, and_, cast, func, literal, or_, select
from sqlalchemy.orm import Mapped, Session, aliased, lazyload, mapped_column, relationship
from sqlalchemy.exc import SQLAlchemyError


MAX_ROWS = 5000
MAX_CHARACTERS = 1_000_000
MAX_DOCX_TEMPLATE_BYTES = 10 * 1024 * 1024
STATUSES = ("Offen", "Gemeldet", "In Bearbeitung", "Erledigt")

# Labels and types are also the complete export/security boundary: never inspect ORM attributes.
CATALOG = {
    "meters": ("Zählerstände", "MeterReading", {
        "name": ("Zählername", "text"), "meter_number": ("Zählernummer", "text"),
        "meter_type": ("Zählerart", "text"), "building": ("Gebäude", "text"),
        "installation_location": ("Einbauort", "text"), "unit": ("Einheit", "text"),
        "reading_date": ("Messdatum", "date"), "reading_time": ("Uhrzeit", "text"), "reading_offset": ("Zeitzonenoffset", "text"), "value": ("Messwert", "text"),
        "previous_value": ("Vorheriger Zählerstand", "text"), "difference": ("Verbrauch", "text"),
        "rollover_modulus": ("Zählumfang bei Überlauf", "text"),
        "created_by": ("Erfasst von", "text"), "is_replacement_reading": ("Zählerwechsel-Ablesung", "text"),
    }),
    "meetings": ("Besprechungsplaner", "Meeting", {
        "title": ("Titel", "text"), "description": ("Text", "text"),
        "status": ("Status", "text"), "priority": ("Priorität", "text"),
        "creation_date": ("Eintragungsdatum", "date"), "meeting_date": ("Besprechungsdatum", "date"),
        "follow_up_date": ("Wiedervorlage", "date"), "assignee": ("Verantwortlich", "text"),
        "result": ("Besprechungsergebnis", "text"), "created_at": ("Erstellt", "date"),
    }),
    "agenda": ("Versammlungsplanung", "AgendaItem", {
        "title": ("Tagesordnungspunkt", "text"), "description": ("Beschreibung", "text"),
        "meeting_date": ("Geplante Versammlung", "date"), "status": ("Status", "text"),
        "notes": ("Ergebnis / Notizen", "text"), "dated_notes": ("Datierte Notizen", "meeting_notes"),
        "created_at": ("Erstellt", "date"),
    }),
    "units": ("Eigentümer und Mieter", "CommunityUnit", {
        "number": ("Einheit", "text"), "ownership_share": ("Miteigentumsanteile", "text"),
        "rented": ("Vermietet", "text"), "square_meters": ("Quadratmeter", "text"),
        "location": ("Lage", "text"), "owner_name": ("Eigentümer", "text"),
        "owner_email": ("E-Mail Eigentümer", "text"), "owner_phone": ("Telefon Eigentümer", "text"),
        "tenant_name": ("Mieter", "text"), "tenant_email": ("E-Mail Mieter", "text"),
        "tenant_phone": ("Telefon Mieter", "text"), "created_at": ("Erstellt", "date"),
        "cellar": ("Kellerkennzeichnung", "text"), "notes": ("Bemerkungen", "text"),
        "owner_address": ("Anschrift Eigentümer", "text"), "tenant_address": ("Anschrift Mieter", "text"),
    }),
    "events": ("Ereignisnotizen", "EventNote", {
        "event_date": ("Ereignisdatum", "date"), "title": ("Titel", "text"),
        "notes": ("Notiz", "text"), "report_detail": ("Berichtsumfang", "text"),
        "created_at": ("Erstellt", "date"),
    }),
    "items": ("Vorgänge", "WorkItem", {
        "title": ("Titel", "text"), "category": ("Kategorie", "text"), "status": ("Status", "text"),
        "priority": ("Priorität", "text"), "assignee": ("Verantwortlich", "text"),
        "due_date": ("Frist", "date"), "description": ("Beschreibung", "text"), "created_at": ("Erstellt", "date"),
        "number": ("Vorgangsnummer", "text"), "creation_date": ("Erstellungsdatum", "date"),
        "contractor_contact_name": ("Ansprechpartner Firma", "text"), "contractor_contact_phone": ("Telefon Ansprechpartner", "text"),
    }),
    "documents": ("Dokumente", "Document", {
        "name": ("Name", "text"), "category": ("Kategorie", "text"), "version": ("Version", "text"),
        "document_date": ("Dokumentdatum", "date"), "created_at": ("Erstellt", "date"),
    }),
    "resolutions": ("Beschlüsse", "Resolution", {
        "number": ("Nummer", "text"), "title": ("Titel", "text"), "meeting_date": ("Versammlung", "date"),
        "status": ("Status", "text"), "text": ("Beschlusstext", "text"), "created_at": ("Erstellt", "date"),
        "work_item_numbers": ("Vorgangsnummern", "list"),
    }),
    "offers": ("Angebote", "Offer", {
        "supplier": ("Firma / Anbieter", "text"), "subject": ("Betreff", "text"), "amount": ("Betrag (EUR)", "money"),
        "offer_date": ("Angebotsdatum", "date"), "binding_until": ("Bindefrist", "date"),
        "status": ("Status", "text"), "details": ("Details", "text"), "created_at": ("Erstellt", "date"),
    }),
    "inspections": ("Prüfungen und Wartungen", "Inspection", {
        "object_name": ("Objekt", "text"), "inspection_type": ("Prüfungsart", "text"),
        "due_date": ("Frist", "date"), "provider": ("Dienstleister", "text"), "status": ("Status", "text"),
        "notes": ("Notizen", "text"), "created_at": ("Erstellt", "date"),
    }),
    "contractors": ("Handwerker und Firmen", "Contractor", {
        "name": ("Name", "text"), "trade": ("Gewerk", "text"), "services": ("Leistungen", "text"),
        "contact_person": ("Ansprechpartner", "text"), "phone": ("Telefon", "text"),
        "mobile": ("Mobil", "text"), "email": ("E-Mail Firma", "text"), "contact_email": ("E-Mail Ansprechpartner", "text"), "website": ("Webseite", "text"),
        "street": ("Straße", "text"), "postal_code": ("PLZ", "text"), "city": ("Ort", "text"),
        "notes": ("Notizen", "text"), "created_at": ("Erstellt", "date"),
    }),
    "projects": ("Projekte", "Project", {
        "title": ("Titel", "text"), "description": ("Beschreibung", "text"), "status": ("Status", "text"),
        "assignee": ("Verantwortlich", "text"), "contractor_contact_name": ("Ansprechpartner Firma", "text"),
        "contractor_contact_phone": ("Telefon Ansprechpartner", "text"), "start_date": ("Beginn", "date"), "end_date": ("Ende", "date"),
        "tasks": ("Aufgaben", "tasks"), "milestones": ("Meilensteine", "tasks"), "created_at": ("Erstellt", "date"),
    }),
    "warranties": ("Gewährleistungen", "Warranty", {
        "title": ("Titel", "text"), "object_name": ("Objekt", "text"), "supplier": ("Firma / Anbieter", "text"),
        "start_date": ("Beginn", "date"), "end_date": ("Ende", "date"), "status": ("Status", "text"),
        "notes": ("Notizen", "text"), "assignee": ("Verantwortlich", "text"), "created_at": ("Erstellt", "date"),
    }),
}


class ReportSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    area: str
    columns: list[str] = Field(min_length=1, max_length=20)
    search: str = Field(default="", max_length=200)
    status: str = Field(default="", max_length=80)
    date_field: str = ""
    date_from: date | None = None
    date_to: date | None = None
    sort_by: str = ""
    descending: bool = False
    project_report: Literal["", "status", "completion", "combined"] = ""
    project_id: int | None = Field(default=None, gt=0)
    agenda_report: bool = False
    meeting_date: date | None = None

    @model_validator(mode="after")
    def validate_section(self):
        if self.area not in CATALOG:
            raise ValueError("Unbekannter Berichtsbereich")
        fields = CATALOG[self.area][2]
        if self.area != "agenda" and (self.agenda_report or self.meeting_date is not None):
            raise ValueError("Versammlungsauswahl ist nur für Versammlungsplanung zulässig")
        if self.meeting_date is not None and not self.agenda_report:
            raise ValueError("Versammlungsauswahl benötigt einen Versammlungsbericht")
        if self.agenda_report:
            if self.search or self.status or self.date_field or self.date_from or self.date_to:
                raise ValueError("Der Versammlungsbericht enthält alle Punkte der gewählten Versammlung ohne weitere Filter")
            self.columns = list(fields)
        if self.area != "projects" and (self.project_report or self.project_id is not None):
            raise ValueError("Projektauswahl und Projektbericht sind nur für Projekte zulässig")
        if len(set(self.columns)) != len(self.columns) or any(column not in fields for column in self.columns):
            raise ValueError("Unbekannte oder doppelte Berichtsspalte")
        if self.status and "status" not in fields:
            raise ValueError("Dieser Bereich hat keinen Statusfilter")
        if self.sort_by and (self.sort_by not in fields or fields[self.sort_by][1] == "tasks"):
            raise ValueError("Ungültige Sortierspalte")
        if self.date_field and (self.date_field not in fields or fields[self.date_field][1] != "date"):
            raise ValueError("Ungültige Datumsspalte")
        if (self.date_from or self.date_to) and not self.date_field:
            raise ValueError("Bitte eine Datumsspalte auswählen")
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError("Das Enddatum darf nicht vor dem Anfang liegen")
        return self


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    sections: list[ReportSection] = Field(min_length=1, max_length=len(CATALOG))

    @model_validator(mode="after")
    def validate_report(self):
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("Bitte einen Berichtstitel eingeben")
        if len({section.area for section in self.sections}) != len(self.sections):
            raise ValueError("Berichtsbereiche dürfen nicht mehrfach vorkommen")
        return self


def _task_text(value):
    return "\n".join(
        f"{'Erledigt' if task.get('done') else 'Offen'}: {task.get('title', '')}"
        f" | {task.get('assignee', '')} | {task.get('due_date') or ''}"
        for task in (value or [])
    )


def _project_summary(entries):
    completed = sum(bool(entry.get("done")) for entry in entries)
    overdue = sum(not entry.get("done") and bool(entry.get("due_date"))
                  and entry["due_date"] < date.today().isoformat() for entry in entries)
    return f"{completed} / {len(entries)} erledigt; {len(entries) - completed} offen; {overdue} überfällig"


def _cell(value, kind):
    if kind == "list":
        return ", ".join(value or [])
    if kind == "tasks":
        return _task_text(value)
    if kind == "meeting_notes":
        return "\n".join(f"{entry['date']} – {entry['text']}" for entry in (value or []))
    if kind == "money":
        # Offer.amount is stored in cents, like the existing offer editor.
        return Decimal(value or 0) / Decimal(100)
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return value
    if kind == "date" and value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return "" if value is None else str(value)


def _display(value):
    if isinstance(value, (date, datetime)):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"
    return str(value)


def _search_column(column):
    # SQLite's built-in lower() only handles ASCII; normalize German letters explicitly.
    normalized = func.lower(cast(column, String))
    for source, target in (("Ä", "ä"), ("Ö", "ö"), ("Ü", "ü"), ("ẞ", "ss"), ("ß", "ss")):
        normalized = func.replace(normalized, source, target)
    return normalized


def _xlsx(title, community, sections):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    output = BytesIO()
    workbook = Workbook()
    workbook.remove(workbook.active)
    for label, columns, rows in sections:
        sheet = workbook.create_sheet(label[:31])
        sheet.append([title])
        sheet.append([community])
        sheet.append([column[0] for column in columns])
        for cell in sheet[3]:
            cell.font = Font(bold=True)
        for row in rows:
            sheet.append(row)
            for cell, (_, kind) in zip(sheet[sheet.max_row], columns):
                if isinstance(cell.value, str):
                    # Explicit string cells also defeat formula injection with leading whitespace.
                    cell.value = ILLEGAL_CHARACTERS_RE.sub("", cell.value)
                    cell.data_type = "s"
                    cell.hyperlink = None
                elif kind == "money":
                    cell.number_format = '#,##0.00 "€"'
                elif kind == "date":
                    cell.number_format = "DD.MM.YYYY"
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        # Titles and headings are user-controlled strings as well.
        for row in sheet.iter_rows(min_row=1, max_row=3):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = ILLEGAL_CHARACTERS_RE.sub("", cell.value)
                    cell.data_type = "s"
                    cell.hyperlink = None
        for index in range(1, len(columns) + 1):
            sheet.column_dimensions[get_column_letter(index)].width = 28
        sheet.freeze_panes = "A4"
        sheet.auto_filter.ref = f"A3:{get_column_letter(len(columns))}{max(3, sheet.max_row)}"
        sheet.print_title_rows = "1:3"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
    workbook.save(output)
    return output.getvalue()


def _pdf(title, community, sections):
    from .events import template_pdf

    data = {
        "report": {"title": title, "propertyName": community, "objectCode": community,
                   "reportDate": date.today().isoformat()},
        "sections": [{"label": label, "entries": [
            {"title": f"Eintrag {index}", "fields": [
                {"label": name, "value": _display(value)} for (name, _), value in zip(columns, row)
            ]} for index, row in enumerate(rows, start=1)
        ]} for label, columns, rows in sections],
    }
    return template_pdf(data, "overview")


def _validate_docx_template(content):
    if not content.startswith(b"PK"):
        raise HTTPException(415, "Bitte eine gültige DOCX-Datei auswählen.")
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if (len(entries) > 500 or len(names) != len(set(names))
                    or any(entry.flag_bits & 1 or entry.is_dir() for entry in entries)
                    or sum(entry.file_size for entry in entries) > 50 * 1024 * 1024
                    or "word/document.xml" not in names
                    or any(name.startswith(("/", "\\")) or ".." in Path(name).parts for name in names)):
                raise HTTPException(415, "Die DOCX-Datei ist ungültig oder enthält zu viele Daten.")
            if archive.testzip() is not None:
                raise HTTPException(415, "Die DOCX-Datei ist beschädigt.")
    except (OSError, RuntimeError, zipfile.BadZipFile, zlib.error) as error:
        raise HTTPException(415, "Bitte eine gültige DOCX-Datei auswählen.") from error


def _render_docx(template_content, data):
    renderer = Path(__file__).resolve().parents[2] / "doc" / "berichtsvorlage_webapp" / "render-docx.mjs"
    node = shutil.which("node")
    if not node or not renderer.is_file():
        raise HTTPException(503, "DOCX-Berichtsvorlage nicht verfügbar. Node.js und Docxtemplater installieren.")
    payload = json.dumps({
        "template": base64.b64encode(template_content).decode("ascii"),
        "data": data,
    }, ensure_ascii=False).encode("utf-8")
    try:
        result = subprocess.run(
            [node, str(renderer)], input=payload, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=120, check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(503, "Die DOCX-Erstellung dauert zu lange. Bitte den Bericht eingrenzen.") from error
    except (OSError, subprocess.CalledProcessError) as error:
        logging.getLogger(__name__).error("DOCX-Renderer fehlgeschlagen: %s", type(error).__name__)
        raise HTTPException(503, "DOCX-Erstellung fehlgeschlagen. Vorlagen-Platzhalter und Docxtemplater prüfen.") from error
    if not result.stdout.startswith(b"PK"):
        raise HTTPException(503, "Die DOCX-Vorlage hat keine gültige DOCX-Datei erzeugt.")
    return result.stdout


def register(m):
    """Call once at main module import, before lifespan creates/seeds the database."""
    if hasattr(m, "Warranty"):
        return
    warranty_documents = Table(
        "warranty_documents", m.Base.metadata,
        Column("record_id", ForeignKey("warranties.id"), primary_key=True),
        Column("document_id", ForeignKey("documents.id"), primary_key=True),
    )

    class Warranty(m.HasWorkItems, m.HasDocuments, m.CommunityOwned, m.Base):
        __tablename__ = "warranties"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(240))
        object_name: Mapped[str] = mapped_column(String(180), default="")
        supplier: Mapped[str] = mapped_column(String(180), default="")
        contractor_id: Mapped[int | None] = mapped_column(ForeignKey("contractors.id"), nullable=True)
        contractor_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
        start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
        end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
        status: Mapped[str] = mapped_column(String(40), default="Offen")
        notes: Mapped[str] = mapped_column(Text, default="")
        assignee: Mapped[str] = mapped_column(String(120), default="")
        documents = relationship(m.Document, secondary=warranty_documents, lazy="selectin")
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    class ReportTemplate(m.CommunityOwned, m.Base):
        __tablename__ = "report_templates"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(180))
        config: Mapped[dict[str, Any]] = mapped_column(JSON)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    class DocxReportTemplate(m.CommunityOwned, m.Base):
        __tablename__ = "docx_report_templates"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(120))
        filename: Mapped[str] = mapped_column(String(80), unique=True)
        original_filename: Mapped[str] = mapped_column(String(255))
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    class WarrantyInput(m.WorkItemLinksInput, m.DocumentLinksInput):
        model_config = ConfigDict(extra="forbid")
        title: str = Field(min_length=1, max_length=240)
        object_name: str = Field(default="", max_length=180)
        supplier: str = Field(default="", max_length=180)
        contractor_id: int | None = Field(default=None, gt=0)
        contractor_contact_id: int | None = Field(default=None, gt=0)
        start_date: date | None = None
        end_date: date | None = None
        status: Literal["Offen", "Gemeldet", "In Bearbeitung", "Erledigt"] = "Offen"
        notes: str = Field(default="", max_length=20000)
        assignee: str = Field(default="", max_length=120)

        @model_validator(mode="after")
        def validate_warranty(self):
            self.title = self.title.strip()
            if not self.title:
                raise ValueError("Bitte einen Titel eingeben")
            if self.start_date and self.end_date and self.end_date < self.start_date:
                raise ValueError("Das Gewährleistungsende darf nicht vor dem Beginn liegen")
            return self

    class WarrantyOutput(WarrantyInput):
        model_config = ConfigDict(from_attributes=True)
        id: int
        created_at: datetime
        document_ids: list[int]

    m.Warranty = Warranty
    m.WarrantyInput = WarrantyInput
    m.WarrantyOutput = WarrantyOutput
    m.warranty_documents = warranty_documents
    m.ReportTemplate = ReportTemplate
    m.DocxReportTemplate = DocxReportTemplate

    def prepare_warranty(db, user, body, existing=None):
        if body.contractor_id is not None:
            if (existing is None or existing.contractor_id != body.contractor_id) and not m.has_permission(db, user, "contractors", "view"):
                raise HTTPException(403, "Keine Berechtigung für Handwerker und Firmen")
            contractor = m.scoped_record(db, m.Contractor, body.contractor_id)
            if contractor is None:
                raise HTTPException(400, "Die ausgewählte Firma ist dieser WEG nicht zugeordnet")
            body.supplier = contractor.name
        m.validate_contractor_contact(
            db, user, body.contractor_id, body.contractor_contact_id,
            existing.contractor_id if existing else None,
            existing.contractor_contact_id if existing else None,
        )

    @m.app.get("/api/warranties", response_model=list[WarrantyOutput])
    def list_warranties(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("warranties", "view"))):
        return list(db.scalars(m.scoped_query(db, Warranty).order_by(Warranty.end_date, Warranty.id)))

    @m.app.post("/api/warranties", response_model=WarrantyOutput, status_code=201)
    def create_warranty(body: WarrantyInput, db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("warranties", "create"))):
        prepare_warranty(db, user, body)
        record = Warranty(**m.record_values(body, {"document_ids"}), community_id=db.info["community_id"])
        m.set_work_item_links(db, user, record, body, "warranties")
        m.set_document_links(db, user, record, body.document_ids)
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "warranty", record.id, record.title)
        db.commit()
        db.refresh(record)
        return record

    @m.app.get("/api/warranties/{record_id}", response_model=WarrantyOutput)
    def get_warranty(record_id: int, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("warranties", "view"))):
        record = m.scoped_record(db, Warranty, record_id)
        if record is None:
            raise HTTPException(404, "Gewährleistung nicht gefunden")
        return record

    @m.app.patch("/api/warranties/{record_id}", response_model=WarrantyOutput)
    def update_warranty(record_id: int, body: WarrantyInput, db: Session = Depends(m.get_scoped_db),
                        user=Depends(m.require_permission("warranties", "edit"))):
        existing = m.scoped_record(db, Warranty, record_id)
        if existing is None:
            raise HTTPException(404, "Gewährleistung nicht gefunden")
        prepare_warranty(db, user, body, existing)
        return m.apply_record_update(db, user, Warranty, record_id, body, "warranty")

    @m.app.delete("/api/warranties/{record_id}", status_code=204)
    def delete_warranty(record_id: int, db: Session = Depends(m.get_scoped_db),
                        user=Depends(m.require_permission("warranties", "delete"))):
        m.delete_record(db, user, Warranty, record_id, "warranty")

    def permitted(db, user, body):
        if any(not m.has_permission(db, user, section.area, "view") for section in body.sections):
            raise HTTPException(403, "Keine Leseberechtigung für mindestens einen Berichtsbereich")

    def template_data(record):
        return {"id": record.id, "title": record.title, "sections": record.config["sections"]}

    def accessible_template(db, user, record_id):
        record = m.scoped_record(db, ReportTemplate, record_id)
        if record is None:
            raise HTTPException(404, "Berichtsvorlage nicht gefunden")
        permitted(db, user, ReportInput(title=record.title, **record.config))
        return record

    def docx_template_path(record):
        path = (m.UPLOAD_DIR / record.filename).resolve()
        if path.parent != m.UPLOAD_DIR.resolve() or path.suffix != ".docx":
            raise HTTPException(409, "Die DOCX-Vorlagendatei ist ungültig.")
        return path

    @m.app.get("/api/reports/docx-templates")
    def list_docx_templates(db: Session = Depends(m.get_scoped_db),
                            user=Depends(m.require_permission("reports", "view"))):
        return [{
            "id": record.id, "title": record.title, "original_filename": record.original_filename,
            "created_at": record.created_at,
        } for record in db.scalars(m.scoped_query(db, DocxReportTemplate).order_by(DocxReportTemplate.title))]

    @m.app.post("/api/reports/docx-templates", status_code=201)
    async def upload_docx_template(title: str = Form(...), file: UploadFile = File(...),
                                   db: Session = Depends(m.get_scoped_db),
                                   user=Depends(m.require_permission("reports", "create"))):
        title = title.strip()
        if not title or len(title) > 120:
            raise HTTPException(422, "Der Vorlagentitel muss zwischen 1 und 120 Zeichen lang sein.")
        original_filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not original_filename.lower().endswith(".docx") or len(original_filename) > 255:
            raise HTTPException(415, "Bitte eine DOCX-Datei auswählen.")
        content = await file.read(MAX_DOCX_TEMPLATE_BYTES + 1)
        if len(content) > MAX_DOCX_TEMPLATE_BYTES:
            raise HTTPException(413, "Die DOCX-Vorlage darf höchstens 10 MB groß sein.")
        _validate_docx_template(content)
        filename = f"report-template-{uuid.uuid4().hex}.docx"
        path = (m.UPLOAD_DIR / filename).resolve()
        if path.parent != m.UPLOAD_DIR.resolve():
            raise HTTPException(400, "Ungültiger Speicherpfad für die Berichtsvorlage.")
        try:
            path.write_bytes(content)
            record = DocxReportTemplate(
                title=title, filename=filename, original_filename=original_filename,
                community_id=db.info["community_id"],
            )
            db.add(record)
            db.flush()
            m.record_audit(db, user, "create", "docx_report_template", record.id, title)
            db.commit()
            db.refresh(record)
        except (OSError, SQLAlchemyError):
            path.unlink(missing_ok=True)
            raise
        return {
            "id": record.id, "title": record.title, "original_filename": record.original_filename,
            "created_at": record.created_at,
        }

    @m.app.delete("/api/reports/docx-templates/{record_id}", status_code=204)
    def delete_docx_template(record_id: int, db: Session = Depends(m.get_scoped_db),
                             user=Depends(m.require_permission("reports", "delete"))):
        record = m.scoped_record(db, DocxReportTemplate, record_id)
        if record is None:
            raise HTTPException(404, "DOCX-Berichtsvorlage nicht gefunden")
        path = docx_template_path(record)
        db.delete(record)
        m.record_audit(db, user, "delete", "docx_report_template", record_id, record.title)
        db.commit()
        path.unlink(missing_ok=True)

    @m.app.get("/api/reports/catalog")
    def report_catalog(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "view"))):
        areas = [{"area": area, "label": label,
                  "columns": [{"key": key, "label": value[0], "type": value[1]} for key, value in fields.items()]}
                 for area, (label, _, fields) in CATALOG.items() if m.has_permission(db, user, area, "view")]
        return {"areas": areas, "max_rows": MAX_ROWS,
                "variables": [
                    {"key": "title", "label": "Berichtstitel", "scope": ""},
                    {"key": "community", "label": "Name der WEG", "scope": ""},
                    {"key": "report_date", "label": "Berichtsdatum", "scope": ""},
                    *[{"key": key, "label": key, "scope": "weg"} for key in m.CommunityInput.model_fields
                      if key not in {"waste_calendar", "reminders"}],
                ],
                "rights": {action: m.has_permission(db, user, "reports", action) for action in ("view", "create", "edit", "delete")},
                "default": {"title": "WEG-Gesamtbericht", "sections": [
                    {"area": area["area"], "columns": [column["key"] for column in area["columns"]]} for area in areas
                ]},
                "project_reports": [
                    {"title": title, "sections": [{
                        "area": "projects", "columns": list(CATALOG["projects"][2]),
                        "project_report": mode, "sort_by": "title",
                    }]}
                    for mode, title in (
                        ("status", "Projekt-Statusbericht"),
                        ("completion", "Projekt-Abschlussbericht"),
                        ("combined", "Projekt-Status- und Abschlussbericht"),
                    )
                ] if m.has_permission(db, user, "projects", "view") else [],
                "agenda_reports": [{
                    "title": "Versammlungsplanung – Besprechung mit der Verwaltung",
                    "sections": [{"area": "agenda", "columns": list(CATALOG["agenda"][2]),
                                  "agenda_report": True}],
                }] if m.has_permission(db, user, "agenda", "view") else [],
                "unit_reports": [{
                    "title": "Eigentümer & Mieter – Einheitenübersicht",
                    "sections": [{"area": "units", "columns": [
                        "number", "ownership_share", "square_meters", "owner_name", "tenant_name",
                    ], "sort_by": "number"}],
                }] if m.has_permission(db, user, "units", "view") else [],
                "meter_reports": [{
                    "title": "Zählerstandsbericht",
                    "sections": [{"area": "meters", "columns": list(CATALOG["meters"][2]),
                                  "date_field": "reading_date", "sort_by": "reading_date", "descending": True}],
                }] if m.has_permission(db, user, "meters", "view") else []}

    @m.app.get("/api/reports")
    @m.app.get("/api/reports/templates")
    def list_templates(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "view"))):
        return [template_data(record) for record in db.scalars(m.scoped_query(db, ReportTemplate).order_by(ReportTemplate.title))
                if all(m.has_permission(db, user, section["area"], "view") for section in record.config["sections"])]

    @m.app.get("/api/reports/templates/{record_id}")
    def get_template(record_id: int, db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "view"))):
        return template_data(accessible_template(db, user, record_id))

    @m.app.post("/api/reports/templates", status_code=201)
    def create_template(body: ReportInput, db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "create"))):
        permitted(db, user, body)
        record = ReportTemplate(title=body.title, config=body.model_dump(mode="json", exclude={"title"}), community_id=db.info["community_id"])
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "report_template", record.id, record.title)
        db.commit()
        return template_data(record)

    @m.app.patch("/api/reports/templates/{record_id}")
    def update_template(record_id: int, body: ReportInput, db: Session = Depends(m.get_scoped_db),
                        user=Depends(m.require_permission("reports", "edit"))):
        record = accessible_template(db, user, record_id)
        permitted(db, user, body)
        before = template_data(record)
        record.title = body.title
        record.config = body.model_dump(mode="json", exclude={"title"})
        m.record_audit(db, user, "update", "report_template", record.id,
                       json.dumps({"before": before, "after": template_data(record)}, ensure_ascii=False))
        db.commit()
        return template_data(record)

    @m.app.delete("/api/reports/templates/{record_id}", status_code=204)
    def delete_template(record_id: int, db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "delete"))):
        record = accessible_template(db, user, record_id)
        m.delete_record(db, user, ReportTemplate, record.id, "report_template")

    def build_report(db, user, body, format, docx_template_id=None):
        permitted(db, user, body)
        from . import vcard

        def unit_value(record, key, contacts):
            if key == "ownership_share":
                return record.ownership_share_display
            prefix, _, suffix = key.partition("_")
            if prefix not in ("owner", "tenant") or suffix not in ("name", "email", "phone", "address"):
                return getattr(record, key)
            if prefix == "tenant" and not record.rented:
                return "-" if suffix == "name" else ""
            ids = getattr(record, f"{prefix}_contact_ids") or (
                [getattr(record, f"{prefix}_contact_id")] if getattr(record, f"{prefix}_contact_id") else [])
            assigned = [contacts[value] for value in ids if value in contacts]
            values = [", ".join(part for part in vcard.structured(contact.vcard, "ADR") if part)
                      if suffix == "address" else vcard.first(contact.vcard, {"name": "FN", "email": "EMAIL", "phone": "TEL"}[suffix])
                      for contact in assigned]
            if prefix == "tenant" and suffix == "name" and not ids:
                return "unbekannt"
            return "; ".join(value for value in values if value) or getattr(record, key) or ("unbekannt" if key == "tenant_name" else "")

        docx_template = None
        if format == "docx":
            if docx_template_id is None:
                raise HTTPException(422, "Bitte eine DOCX-Berichtsvorlage auswählen.")
            docx_template = m.scoped_record(db, DocxReportTemplate, docx_template_id)
            if docx_template is None:
                raise HTTPException(404, "DOCX-Berichtsvorlage nicht gefunden")
            template_path = docx_template_path(docx_template)
            if not template_path.is_file():
                raise HTTPException(409, "Die DOCX-Vorlagendatei fehlt.")
            template_content = template_path.read_bytes()
            _validate_docx_template(template_content)
        sections = []
        docx_sections = []
        count = characters = 0
        for section in body.sections:
            label, model_name, fields = CATALOG[section.area]
            model = getattr(m, model_name)
            query = m.scoped_query(db, model)
            meter_columns = {}
            meter_previous = {}
            meter_offsets = {}
            meter_differences = {}
            if section.area == "meters":
                all_readings = list(db.scalars(m.scoped_query(db, m.MeterReading)))
                grouped_readings = {}
                for reading in all_readings:
                    grouped_readings.setdefault(reading.meter_id, []).append(reading)
                for entries in grouped_readings.values():
                    for item in m.meter_reading_output(entries):
                        meter_previous[item["id"]] = item["previous_value"]
                        meter_offsets[item["id"]] = item["reading_offset"]
                        meter_differences[item["id"]] = item["difference"]
                previous = aliased(m.MeterReading)
                previous_value = (select(previous.value)
                    .where(previous.community_id == model.community_id, previous.meter_id == model.meter_id,
                           or_(previous.reading_date < model.reading_date,
                               and_(previous.reading_date == model.reading_date,
                                    previous.reading_time < model.reading_time)))
                    .order_by(previous.reading_date.desc(), previous.reading_time.desc(), previous.id.desc()).limit(1).scalar_subquery())
                meter_columns = {
                    **{key: getattr(m.Meter, key) for key in
                       ("name", "meter_number", "meter_type", "building", "installation_location", "unit")},
                    **{key: getattr(model, key) for key in ("reading_date", "reading_time", "value", "rollover_modulus", "created_by", "is_replacement_reading")},
                    "reading_offset": literal(""), "previous_value": previous_value, "difference": model.value - previous_value,
                }
                query = (query.join(m.Meter, and_(m.Meter.id == model.meter_id,
                                                  m.Meter.community_id == model.community_id))
                         .add_columns(m.Meter, previous_value).options(lazyload("*")))

            def column(key):
                return meter_columns[key] if section.area == "meters" else getattr(model, key)

            def meter_values(record):
                reading, meter, _ = record
                previous = meter_previous.get(reading.id)
                values = {key: getattr(meter, key) for key in
                          ("name", "meter_number", "meter_type", "building", "installation_location", "unit")}
                values.update({key: getattr(reading, key) for key in ("reading_date", "reading_time", "value", "rollover_modulus", "created_by")})
                values["reading_offset"] = meter_offsets.get(reading.id)
                values.update(previous_value=previous, difference=meter_differences.get(reading.id),
                              is_replacement_reading="Ja" if reading.is_replacement_reading else "Nein")
                return values

            unit_contacts = {contact.id: contact for contact in db.scalars(m.scoped_query(db, m.AddressContact).where(
                m.AddressContact.deleted.is_(False),
            ))} if section.area == "units" else {}
            if section.area == "documents":
                query = query.where(model.id.in_([entry["id"] for entry in m.document_catalog(db)]))
            if section.agenda_report:
                query = query.where(model.meeting_date == section.meeting_date)
                label = "Versammlung am " + section.meeting_date.strftime("%d.%m.%Y") if section.meeting_date else "Planungspunkte ohne Versammlungsdatum"
            if section.area == "projects":
                if section.project_id is not None:
                    query = query.where(model.id == section.project_id)
                if section.project_report == "status":
                    query = query.where(model.status != "Abgeschlossen")
                elif section.project_report == "completion":
                    query = query.where(model.status == "Abgeschlossen")
            if section.status:
                query = query.where(model.status == section.status)
            if section.search and section.area != "meters":
                searches = [
                    _search_column(column(key)).contains(section.search.casefold(), autoescape=True)
                    for key, (_, kind) in fields.items() if kind == "text"
                ]
                if section.area == "units":
                    matching_units = [record.id for record in db.scalars(m.scoped_query(db, model))
                                      if section.search.casefold() in " ".join(str(unit_value(record, key, unit_contacts))
                                                                              for key, (_, kind) in fields.items() if kind == "text").casefold()]
                    searches.append(model.id.in_(matching_units))
                    try:
                        share = m.UnitInput(number="_", ownership_share=section.search)
                    except ValidationError:
                        pass
                    else:
                        searches.append(and_(
                            model.ownership_share == share.ownership_share,
                            model.ownership_share_denominator == share.ownership_share_denominator,
                        ) if share.ownership_share_denominator is not None else model.ownership_share == share.ownership_share)
                query = query.where(or_(*searches))
            if section.date_field:
                date_column = column(section.date_field)
                is_timestamp = section.date_field == "created_at"
                if section.date_from:
                    start = datetime.combine(section.date_from, datetime.min.time()) if is_timestamp else (
                        section.date_from if section.area == "meters" else section.date_from.isoformat())
                    query = query.where(date_column >= start)
                if section.date_to:
                    if is_timestamp:
                        if section.date_to < date.max:
                            query = query.where(date_column < datetime.combine(section.date_to + timedelta(days=1), datetime.min.time()))
                    else:
                        query = query.where(date_column <= (section.date_to if section.area == "meters" else section.date_to.isoformat()))
            sort = model.ownership_share_value if section.area == "units" and section.sort_by == "ownership_share" else (
                column(section.sort_by) if section.sort_by else model.id)
            query = query.order_by(sort.desc() if section.descending else sort.asc(), model.id.asc())
            if section.area == "meters":
                records = list(db.execute(query))
                if section.search:
                    needle = section.search.casefold()
                    records = [record for record in records if any(
                        needle in str(value).casefold() for key, value in meter_values(record).items()
                        if fields[key][1] == "text" and value is not None)]
                if section.sort_by in {"previous_value", "difference", "reading_date", "reading_time", "reading_offset"}:
                    from .meter_alerts import meter_instant
                    def meter_sort(record):
                        if section.sort_by in {"reading_date", "reading_time"}:
                            try:
                                return (True, meter_instant(record[0]))
                            except ValueError:
                                return (False, datetime.min)
                        value = meter_values(record)[section.sort_by]
                        return (value is not None, value if value is not None else "")
                    records.sort(key=meter_sort, reverse=section.descending)
                records = records[:MAX_ROWS - count + 1]
            else:
                records = list(db.scalars(query.limit(MAX_ROWS - count + 1)))
            count += len(records)
            if count > MAX_ROWS:
                raise HTTPException(422, f"Der Bericht enthält mehr als {MAX_ROWS} Einträge. Bitte Filter eingrenzen.")
            rows = []
            for record in records:
                if section.area == "meters":
                    values = meter_values(record)
                row = [_cell(values[key] if section.area == "meters" else
                             unit_value(record, key, unit_contacts) if section.area == "units"
                             else getattr(record, key), fields[key][1]) for key in section.columns]
                if section.project_report:
                    row.extend([
                        "Abschlussbericht" if record.status == "Abgeschlossen" else "Statusbericht",
                        _project_summary(record.tasks), _project_summary(record.milestones),
                    ])
                if any(isinstance(value, str) and len(value) > 32767 for value in row):
                    raise HTTPException(422, "Ein Berichtsfeld überschreitet 32.767 Zeichen. Bitte andere Spalten oder Filter wählen.")
                characters += sum(len(str(value)) for value in row)
                if characters > MAX_CHARACTERS:
                    raise HTTPException(422, "Der Bericht ist zu umfangreich. Bitte Spalten oder Filter eingrenzen.")
                rows.append(row)
            columns = [fields[key] for key in section.columns]
            if section.project_report:
                columns.extend([(name, "text") for name in (
                    "Berichtsart", "Aufgabenfortschritt", "Meilensteinfortschritt",
                )])
            sections.append((label, columns, rows))
            docx_sections.append({
                "area": section.area,
                "label": label,
                "headers": [name for name, _ in columns],
                "rows": [{
                    **{key: _display(value) for key, value in zip(section.columns, row)},
                    **(dict(zip(("report_type", "tasks_progress", "milestones_progress"), map(_display, row[-3:])))
                       if section.project_report else {}),
                    "cells": [{"value": _display(value)} for value in row],
                } for row in rows],
            })
        community_record = db.get(m.CommunityRecord, db.info["community_id"])
        community = community_record.name
        try:
            if format == "pdf":
                content = _pdf(body.title, community, sections)
            elif format == "xlsx":
                content = _xlsx(body.title, community, sections)
            else:
                content = _render_docx(template_content, {
                    "title": body.title, "community": community, "report_date": date.today().strftime("%d.%m.%Y"),
                    "sections": docx_sections,
                    "weg": {key: value for key, value in m.community_data(community_record).items()
                            if key in m.CommunityInput.model_fields and key not in {"waste_calendar", "reminders"}},
                    **{section["area"]: section["rows"] for section in docx_sections},
                })
        except ImportError as error:
            raise HTTPException(503, "Berichtsexport nicht installiert. reportlab und openpyxl installieren.") from error
        media = {
            "pdf": "application/pdf",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }[format]
        return Response(content, media_type=media, headers={
            "Content-Disposition": f'attachment; filename="beiratio-bericht.{format}"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    @m.app.post("/api/reports/export")
    def export_report(body: ReportInput, format: Literal["pdf", "xlsx", "docx"] = "pdf",
                      docx_template_id: int | None = None,
                      db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "view"))):
        return build_report(db, user, body, format, docx_template_id)

    @m.app.get("/api/reports/items/{record_id}/pdf")
    def export_item(record_id: int, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("reports", "view"))):
        if not m.has_permission(db, user, "items", "view"):
            raise HTTPException(403, "Keine Berechtigung für Vorgänge")
        item = m.scoped_record(db, m.WorkItem, record_id)
        if item is None:
            raise HTTPException(404, "Vorgang nicht gefunden")
        linked = {"items": [item]}
        if m.has_permission(db, user, "events", "view"):
            linked["events"] = list(db.scalars(m.scoped_query(db, m.EventNote).where(
                m.EventNote.work_item_number == item.number))) if item.number else []
        if m.has_permission(db, user, "resolutions", "view"):
            linked["resolutions"] = [entry for entry in db.scalars(m.scoped_query(db, m.Resolution))
                                     if item.number and item.number in entry.work_item_numbers]
        if m.has_permission(db, user, "contractors", "view"):
            company = m.scoped_record(db, m.Contractor, item.contractor_id) if item.contractor_id else None
            linked["contractors"] = [company] if company else []
        if m.has_permission(db, user, "documents", "view"):
            documents = {document.id: document for entries in linked.values() for entry in entries
                         for document in getattr(entry, "documents", [])}
            linked["documents"] = list(documents.values())
            if documents:
                ids = set(documents)
                for area in ("offers", "inspections", "warranties", "projects"):
                    if m.has_permission(db, user, area, "view"):
                        model = getattr(m, CATALOG[area][1])
                        linked[area] = [entry for entry in db.scalars(m.scoped_query(db, model))
                                        if ids.intersection(entry.document_ids)]
        from .work_item_links import references
        for reference in references(m, db, user, item):
            model = m.work_item_link_models()[reference["area"]]
            record = m.scoped_record(db, model, reference["id"])
            entries = linked.setdefault(reference["area"], [])
            if all(entry.id != record.id for entry in entries):
                entries.append(record)
        item_catalog = {**CATALOG, "appointments": ("Termine", "AppointmentActivity", {
            "title": ("Titel", "text"), "start": ("Beginn", "text"),
            "end": ("Ende", "text"), "description": ("Beschreibung", "text"),
        })}
        sections, count, characters = [], 0, 0
        for area, entries in linked.items():
            label, _, fields = item_catalog[area]
            rows = [[_cell(getattr(entry, key), kind) for key, (_, kind) in fields.items()] for entry in entries]
            if area == "documents":
                catalog = {entry["id"]: entry for entry in m.document_catalog(db, include_versions=True)}
                version_column = list(fields).index("version")
                for entry, row in zip(entries, rows):
                    version = catalog[entry.id]
                    if not version["is_latest"]:
                        row[version_column] += f' (Veraltete Version - aktuell: {version["latest_version"]})'
            count += len(rows)
            characters += sum(len(str(cell)) for row in rows for cell in row)
            if count > MAX_ROWS or characters > MAX_CHARACTERS:
                raise HTTPException(422, "Der Vorgangsbericht ist zu umfangreich.")
            sections.append((label, list(fields.values()), rows))
        community = db.get(m.CommunityRecord, db.info["community_id"]).name
        content = _pdf(f"Vorgang {item.number or item.id}: {item.title}", community, sections)
        return Response(content, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="vorgang-{item.id}.pdf"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    @m.app.post("/api/reports/templates/{record_id}/export")
    def export_template(record_id: int, format: Literal["pdf", "xlsx", "docx"] = "pdf",
                        docx_template_id: int | None = None,
                        db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("reports", "view"))):
        record = accessible_template(db, user, record_id)
        return build_report(db, user, ReportInput(title=record.title, **record.config), format, docx_template_id)
