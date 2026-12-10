"""WEG event notes and the HTML/CSS annual board report template."""

from datetime import date, datetime, timezone
import json
import logging
from pathlib import Path
import shutil
import subprocess
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from sqlalchemy import Date, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from .reporting import MAX_CHARACTERS, MAX_ROWS
from .work_item_links import HasWorkItems, WorkItemLinksInput, record_values


MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni",
          "Juli", "August", "September", "Oktober", "November", "Dezember")


class EventNoteInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid")
    event_date: date
    title: str = Field(min_length=1, max_length=240)
    notes: str = Field(min_length=1, max_length=20000)
    report_detail: Literal["ausführlich", "kurz", "nicht_berücksichtigen"] = "ausführlich"
    work_item_number: str | None = Field(default=None, max_length=80)
    contractor_id: int | None = Field(default=None, gt=0)
    contractor_contact_id: int | None = Field(default=None, gt=0)

    @field_validator("work_item_number")
    @classmethod
    def normalize_number(cls, value):
        return value.strip() or None if value is not None else None

    @model_validator(mode="after")
    def validate_note(self):
        self.title = self.title.strip()
        self.notes = self.notes.strip()
        if not self.title or not self.notes:
            raise ValueError("Bitte Titel und Ereignisnotiz eingeben")
        return self


class EventNoteOutput(EventNoteInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


class EventReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date_from: date
    date_to: date
    author: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def validate_period(self):
        if self.date_to < self.date_from:
            raise ValueError("Das Bis-Datum darf nicht vor dem Von-Datum liegen")
        self.author = self.author.strip()
        return self


def event_report_data(community, author, period, records):
    years = str(period.date_from.year) if period.date_from.year == period.date_to.year else f"{period.date_from.year}/{period.date_to.year}"
    sections = []
    current_month = None
    for record in records:
        detail = getattr(record, "report_detail", "ausführlich")
        if detail == "nicht_berücksichtigen":
            continue
        month = (record.event_date.year, record.event_date.month)
        if month != current_month:
            sections.append({"label": f"{MONTHS[month[1] - 1]} {month[0]}", "entries": []})
            current_month = month
        sections[-1]["entries"].append({
            "title": f"{record.event_date:%d.%m.%Y} – {record.title}",
            "keepTogether": False,
            "paragraphs": (
                [paragraph for paragraph in record.notes.replace("\r\n", "\n").split("\n\n") if paragraph.strip()]
                if detail == "ausführlich"
                else [next((line.strip() for line in record.notes.splitlines() if line.strip()), "")]
            ),
            "bullets": [],
        })
    if not sections:
        sections.append({"label": "Ereignisnotizen", "entries": [{
            "title": "Keine Ereignisnotizen im gewählten Zeitraum.", "paragraphs": [], "bullets": [],
        }]})
    return {
        "report": {
            "objectCode": community, "periodLabel": years,
            "documentType": "Jahresbericht der Verwaltungsbeiräte",
            "title": "Jahresbericht der Verwaltungsbeiräte", "propertyName": community,
            "reportDate": date.today().isoformat(),
            "periodStart": period.date_from.isoformat(), "periodEnd": period.date_to.isoformat(),
            "author": author, "titleImageUrl": "", "titleImageAlt": "",
        },
        "sections": sections,
    }


def event_report_pdf(community, author, period, records):
    return template_pdf(event_report_data(community, author, period, records))


def template_pdf(data, template="annual"):
    renderer = Path(__file__).resolve().parents[2] / "doc" / "berichtsvorlage_webapp" / "render-report.mjs"
    node = shutil.which("node")
    if not node or not renderer.is_file():
        raise HTTPException(503, "PDF-Berichtsvorlage nicht verfügbar. Node.js und die Berichtsvorlage installieren.")
    try:
        result = subprocess.run(
            [node, str(renderer), "-", "-", template],
            input=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(503, "Die PDF-Erstellung dauert zu lange. Bitte den Berichtszeitraum eingrenzen.") from error
    except (OSError, subprocess.CalledProcessError) as error:
        logging.getLogger(__name__).error("Ereignisbericht-Renderer fehlgeschlagen: %s", type(error).__name__)
        raise HTTPException(503, "PDF-Erstellung fehlgeschlagen. Berichtsvorlage, Node-Abhängigkeiten und Playwright-Chromium prüfen.") from error
    if not result.stdout.startswith(b"%PDF-"):
        raise HTTPException(503, "Die Berichtsvorlage hat kein gültiges PDF erzeugt.")
    return result.stdout


def register(m):
    class EventNote(HasWorkItems, m.CommunityOwned, m.Base):
        __tablename__ = "event_notes"
        id: Mapped[int] = mapped_column(primary_key=True)
        event_date: Mapped[date] = mapped_column(Date, index=True)
        title: Mapped[str] = mapped_column(String(240))
        notes: Mapped[str] = mapped_column(Text)
        report_detail: Mapped[str] = mapped_column(String(32), default="ausführlich", server_default="ausführlich")
        work_item_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
        contractor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
        contractor_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    m.EventNote = EventNote
    m.EventNoteInput = EventNoteInput

    def validate_link(db, user, number, existing=None):
        if not number or (existing and existing.work_item_number == number):
            return
        if not m.has_permission(db, user, "items", "view"):
            raise HTTPException(403, "Keine Berechtigung für Vorgänge")
        if db.scalar(m.scoped_query(db, m.WorkItem).where(m.WorkItem.number == number)) is None:
            raise HTTPException(400, "Kein Vorgang mit dieser Nummer in dieser WEG gefunden.")

    @m.app.get("/api/events", response_model=list[EventNoteOutput])
    def list_events(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("events", "view"))):
        return list(db.scalars(m.scoped_query(db, EventNote).order_by(EventNote.event_date.desc(), EventNote.id.desc())))

    @m.app.post("/api/events", response_model=EventNoteOutput, status_code=201)
    def create_event(body: EventNoteInput, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("events", "create"))):
        validate_link(db, user, body.work_item_number)
        m.validate_company_assignment(db, user, body.contractor_id, body.contractor_contact_id)
        record = EventNote(**record_values(body), community_id=db.info["community_id"])
        m.set_work_item_links(db, user, record, body, "events")
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "event_note", record.id, record.title)
        db.commit()
        db.refresh(record)
        return record

    @m.app.post("/api/events/export")
    def export_events(body: EventReportInput, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.require_permission("events", "view"))):
        records = list(db.scalars(m.scoped_query(db, EventNote).where(
            EventNote.event_date >= body.date_from, EventNote.event_date <= body.date_to,
        ).order_by(EventNote.event_date, EventNote.id).limit(MAX_ROWS + 1)))
        if len(records) > MAX_ROWS or sum(len(record.title) + len(record.notes) for record in records) > MAX_CHARACTERS:
            raise HTTPException(422, "Der Bericht ist zu umfangreich. Bitte den Zeitraum eingrenzen.")
        community = db.get(m.CommunityRecord, db.info["community_id"])
        content = event_report_pdf(community.name, body.author or user.name, body, records)
        return Response(content, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="ereignisbericht-{body.date_from}-{body.date_to}.pdf"',
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        })

    @m.app.get("/api/events/{record_id}", response_model=EventNoteOutput)
    def get_event(record_id: int, db: Session = Depends(m.get_scoped_db),
                  user=Depends(m.require_permission("events", "view"))):
        record = m.scoped_record(db, EventNote, record_id)
        if record is None:
            raise HTTPException(404, "Ereignisnotiz nicht gefunden")
        return record

    @m.app.patch("/api/events/{record_id}", response_model=EventNoteOutput)
    def update_event(record_id: int, body: EventNoteInput, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("events", "edit"))):
        existing = m.scoped_record(db, EventNote, record_id)
        if existing is None:
            raise HTTPException(404, "Ereignisnotiz nicht gefunden")
        validate_link(db, user, body.work_item_number, existing)
        m.validate_company_assignment(db, user, body.contractor_id, body.contractor_contact_id,
                                      existing.contractor_id, existing.contractor_contact_id)
        return m.apply_record_update(db, user, EventNote, record_id, body, "event_note")

    @m.app.delete("/api/events/{record_id}", status_code=204)
    def delete_event(record_id: int, db: Session = Depends(m.get_scoped_db),
                     user=Depends(m.require_permission("events", "delete"))):
        m.delete_record(db, user, EventNote, record_id, "event_note")
