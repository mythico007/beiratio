"""Shared WEG agenda proposals for upcoming owners' meetings."""

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy import Date, DateTime, JSON, String, Text
from sqlalchemy.orm import Mapped, Session, mapped_column
from .work_item_links import HasWorkItems, WorkItemLinksInput, record_values


class AgendaNote(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    date: date
    text: str = Field(min_length=1, max_length=20000)


class AgendaItemInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=20000)
    meeting_date: date | None = None
    status: Literal["Geplant", "Verworfen", "Besprochen", "Übernommen", "Zurückgestellt"] = "Geplant"
    notes: str = Field(default="", max_length=20000)
    dated_notes: list[AgendaNote] = Field(default_factory=list, max_length=100)

    @field_serializer("dated_notes")
    def serialize_dated_notes(self, value):
        return [note.model_dump(mode="json") for note in value]


class AgendaItemOutput(AgendaItemInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


def register(m):
    class AgendaItem(HasWorkItems, m.CommunityOwned, m.Base):
        __tablename__ = "agenda_items"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(240))
        description: Mapped[str] = mapped_column(Text, default="")
        meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
        status: Mapped[str] = mapped_column(String(40), default="Geplant")
        notes: Mapped[str] = mapped_column(Text, default="")
        dated_notes: Mapped[list[dict]] = mapped_column(JSON, default=list)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    m.AgendaItem = AgendaItem
    m.AgendaItemInput = AgendaItemInput

    @m.app.get("/api/agenda", response_model=list[AgendaItemOutput])
    def list_agenda(db: Session = Depends(m.get_scoped_db), user=Depends(m.require_permission("agenda", "view"))):
        return list(db.scalars(m.scoped_query(db, AgendaItem).order_by(AgendaItem.created_at.desc(), AgendaItem.id.desc())))

    @m.app.post("/api/agenda", response_model=AgendaItemOutput, status_code=201)
    def create_agenda(body: AgendaItemInput, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.require_permission("agenda", "create"))):
        record = AgendaItem(**record_values(body), community_id=db.info["community_id"])
        m.set_work_item_links(db, user, record, body, "agenda")
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "agenda_item", record.id, record.title)
        db.commit()
        db.refresh(record)
        return record

    @m.app.get("/api/agenda/{record_id}", response_model=AgendaItemOutput)
    def get_agenda(record_id: int, db: Session = Depends(m.get_scoped_db),
                   user=Depends(m.require_permission("agenda", "view"))):
        record = m.scoped_record(db, AgendaItem, record_id)
        if record is None:
            raise HTTPException(404, "Tagesordnungspunkt nicht gefunden")
        return record

    @m.app.patch("/api/agenda/{record_id}", response_model=AgendaItemOutput)
    def update_agenda(record_id: int, body: AgendaItemInput, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.require_permission("agenda", "edit"))):
        return m.apply_record_update(db, user, AgendaItem, record_id, body, "agenda_item")

    @m.app.delete("/api/agenda/{record_id}", status_code=204)
    def delete_agenda(record_id: int, db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.require_permission("agenda", "delete"))):
        m.delete_record(db, user, AgendaItem, record_id, "agenda_item")
