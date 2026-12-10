"""Shared, tenant-checked links from activities to stable work item IDs."""

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column


class HasWorkItems:
    work_item_ids: Mapped[list[int]] = mapped_column(JSON, default=list)


class RecordLinkChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    area: Literal["items", "projects", "warranties", "offers", "inspections", "resolutions",
                  "events", "agenda", "meetings", "documents", "contractors", "appointments"]
    id: int = Field(gt=0)
    linked: bool


class RecordLinksInput(BaseModel):
    link_changes: list[RecordLinkChange] | None = Field(default=None, max_length=1000)

    @field_validator("link_changes")
    @classmethod
    def unique_changes(cls, values):
        if values is not None and len({(value.area, value.id) for value in values}) != len(values):
            raise ValueError("Verknüpfungen dürfen nicht mehrfach geändert werden")
        return values


class WorkItemLinksInput(RecordLinksInput):
    work_item_ids: list[int] | None = Field(default=None, max_length=100)
    create_work_item: bool = False

    @field_validator("work_item_ids")
    @classmethod
    def validate_ids(cls, values):
        if values is not None and (len(set(values)) != len(values) or any(value <= 0 for value in values)):
            raise ValueError("Vorgänge müssen eindeutig sein und gültige IDs haben")
        return values


def record_values(body, exclude=()):
    return body.model_dump(exclude={*exclude, "work_item_ids", "create_work_item", "link_changes"})


def linked_models(m):
    return {
        "projects": m.Project, "warranties": m.Warranty, "offers": m.Offer,
        "inspections": m.Inspection, "resolutions": m.Resolution,
        "events": m.EventNote, "agenda": m.AgendaItem, "meetings": m.Meeting,
        "documents": m.Document, "contractors": m.Contractor,
        "appointments": m.AppointmentActivity,
    }


def set_links(m, db, user, record, body, area):
    if body.link_changes and not getattr(record, "id", None):
        raise HTTPException(422, "Weitere Verknüpfungen können nach dem Anlegen bearbeitet werden")
    existing = list(record.work_item_ids or [])
    selected = body.work_item_ids
    if selected is None and not body.create_work_item:
        record.work_item_ids = existing
        return
    if not m.has_permission(db, user, "items", "view"):
        if body.create_work_item or selected != existing:
            raise HTTPException(403, "Vorgangsverknüpfungen erfordern das Ansehen-Recht für Vorgänge")
        return
    scoped_ids = set(db.scalars(m.scoped_query(db, m.WorkItem).with_only_columns(m.WorkItem.id)))
    selected = list(selected if selected is not None else (value for value in existing if value in scoped_ids))
    if not set(selected).issubset(scoped_ids):
        raise HTTPException(400, "Mindestens ein Vorgang wurde in dieser WEG nicht gefunden")
    if body.create_work_item:
        if len(selected) >= 100:
            raise HTTPException(422, "Höchstens 100 Vorgänge je Eintrag verknüpfen")
        if not m.has_permission(db, user, "items", "create"):
            raise HTTPException(403, "Keine Berechtigung zum Anlegen von Vorgängen")
        title = next((getattr(record, key) for key in ("title", "subject", "name", "object_name")
                      if getattr(record, key, None)), "Aktivität")
        category = {
            "projects": "Projekte", "warranties": "Gewährleistungen", "offers": "Angebote",
            "inspections": "Wartung", "resolutions": "Beschlüsse", "events": "Ereignisnotizen",
            "agenda": "Versammlungsplanung", "meetings": "Besprechungsplanung", "documents": "Dokumente",
            "contractors": "Handwerker & Firmen", "appointments": "Termine",
        }[area]
        item = m.WorkItem(
            community_id=db.info["community_id"],
            title=(f"Angebot prüfen: {title}" if area == "offers" else str(title))[:240], category=category,
            description=(f"Angebot von {record.supplier}.\n{record.details}" if area == "offers" else
                         body.notes if area == "inspections" else
                         next((getattr(record, key) for key in ("description", "notes", "details", "text")
                               if getattr(record, key, None)), "")),
            assignee=getattr(record, "assignee", "") or "",
            due_date=str(getattr(record, "due_date", None) or getattr(record, "end_date", None)
                         or (getattr(record, "start", "")[:10] if area == "appointments" else "") or ""),
            status=(m.read_setting(db, "item_statuses", m.DEFAULT_ITEM_STATUSES) or m.DEFAULT_ITEM_STATUSES)[0],
        )
        db.add(item)
        db.flush()
        m.record_audit(db, user, "create", "work_item", item.id, item.title)
        selected.append(item.id)
    if area == "contractors":
        selected.extend(value for value in existing if value not in scoped_ids)
    record.work_item_ids = selected
    if body.work_item_ids is not None:
        if area == "resolutions":
            record.work_item_numbers = []
        if area == "events":
            record.work_item_number = None


def references(m, db, user, item):
    from .record_links import catalog

    return [{key: entry[key] for key in ("area", "id", "title", "status")}
            for entry in catalog(m, db, user, "items", item)]
