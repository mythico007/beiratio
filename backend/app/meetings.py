"""Meeting topics owned by a WEG, with a cross-community overview."""

import json
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import ConfigDict, Field
from sqlalchemy import Date, DateTime, JSON, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .record_links import ENTITIES, editable as record_link_editable, models as record_link_models
from .work_item_links import HasWorkItems, WorkItemLinksInput, record_values


class MeetingInput(WorkItemLinksInput):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    community_id: int | None = Field(default=None, gt=0)
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(min_length=1, max_length=20000)
    status: str | None = Field(default=None, min_length=1, max_length=100)
    priority: Literal["Niedrig", "Mittel", "Hoch"] = "Mittel"
    creation_date: date = Field(default_factory=date.today)
    meeting_date: date | None = None
    follow_up_date: date | None = None
    assignee: str = Field(default="", max_length=120)
    result: str = Field(default="", max_length=20000)
    appointment_id: str | None = Field(default=None, max_length=2048)


class MeetingOutput(MeetingInput):
    model_config = ConfigDict(from_attributes=True)
    id: int
    community_id: int
    created_at: datetime
    appointment_title: str | None = None
    appointment_calendar: str | None = None


def register(m):
    class Meeting(HasWorkItems, m.CommunityOwned, m.Base):
        __tablename__ = "meeting_topics"
        id: Mapped[int] = mapped_column(primary_key=True)
        title: Mapped[str] = mapped_column(String(240))
        description: Mapped[str] = mapped_column(Text)
        status: Mapped[str] = mapped_column(String(100))
        priority: Mapped[str] = mapped_column(String(20), default="Mittel")
        creation_date: Mapped[date] = mapped_column(Date)
        meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
        follow_up_date: Mapped[date | None] = mapped_column(Date, nullable=True)
        assignee: Mapped[str] = mapped_column(String(120), default="")
        result: Mapped[str] = mapped_column(Text, default="")
        linked_records: Mapped[dict] = mapped_column(JSON, default=dict)
        appointment_id: Mapped[str | None] = mapped_column(String(2048), nullable=True)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    m.Meeting = Meeting
    m.MeetingInput = MeetingInput

    def validate_status(db, body, existing=None):
        choices = m.read_setting(db, "meeting_statuses", m.DEFAULT_MEETING_STATUSES)
        body.status = body.status or choices[0]
        if body.status not in choices and (existing is None or body.status != existing.status):
            raise HTTPException(422, "Bitte einen gültigen Besprechungsstatus auswählen")

    def assignment(db, user, requested):
        community_id = requested or db.info["community_id"]
        allowed = {community.id for community in m.accessible_communities(db, user)}
        if community_id not in allowed:
            raise HTTPException(403, "Kein Zugriff auf diese WEG")
        return community_id

    def meeting_responses(db, user, records):
        responses = [MeetingOutput.model_validate(record).model_dump() for record in records]
        if not m.has_permission(db, user, "appointments", "view"):
            for response in responses:
                response["appointment_id"] = None
            return responses
        by_community = {}
        for response in responses:
            if response["appointment_id"]:
                by_community.setdefault(response["community_id"], set()).add(response["appointment_id"])
        for community_id, appointment_ids in by_community.items():
            events, _ = m.meeting_appointment_events(db, user, community_id, marker_only=False)
            appointments = {event["id"]: event for event in events}
            for response in responses:
                if response["community_id"] != community_id or response["appointment_id"] not in appointment_ids:
                    continue
                event = appointments.get(response["appointment_id"])
                if event:
                    response["appointment_title"] = event["title"]
                    response["appointment_calendar"] = event["calendar"]
                    response["meeting_date"] = date.fromisoformat(event["start"][:10])
        return responses

    def validate_appointment(db, user, community_id, appointment_id, existing=None):
        if not appointment_id or appointment_id == existing:
            return
        if not m.has_permission(db, user, "appointments", "view"):
            raise HTTPException(403, "Die Terminauswahl erfordert das Ansehen-Recht für Termine")
        events, _ = m.meeting_appointment_events(db, user, community_id, marker_only=True)
        if not any(event["id"] == appointment_id for event in events):
            raise HTTPException(422, "Der ausgewählte Termin ist nicht mehr verfügbar oder erfüllt den WEG-Filter nicht")

    def transfer_linked_records(db, user, record, body, source_community_id, target_community_id):
        related_ids = dict(record.linked_records or {})
        related_ids["items"] = list(dict.fromkeys(
            body.work_item_ids if body.work_item_ids is not None
            else [*(record.work_item_ids or []), *related_ids.get("items", [])]
        ))
        for change in body.link_changes or []:
            selected = list(related_ids.get(change.area, []))
            if change.linked and change.id not in selected:
                selected.append(change.id)
            elif not change.linked:
                selected = [record_id for record_id in selected if record_id != change.id]
            related_ids[change.area] = selected
        models = record_link_models(m)
        unknown_areas = set(related_ids) - set(models)
        if unknown_areas:
            raise HTTPException(409, "Mindestens eine verknüpfte Fachbereichszuordnung kann nicht übertragen werden")

        moved = set()
        for area, ids in related_ids.items():
            model = models[area]
            for record_id in ids:
                key = (area, record_id)
                if key in moved:
                    continue
                moved.add(key)
                linked = db.get(model, record_id)
                if linked is None:
                    raise HTTPException(409, "Mindestens ein verknüpfter Eintrag wurde nicht gefunden")
                if not record_link_editable(m, db, user, area, linked):
                    raise HTTPException(403, f"Keine Berechtigung zum Übertragen des verknüpften Bereichs: {area}")

                if area == "contractors":
                    community_ids = set(linked.community_ids)
                    if source_community_id not in community_ids and target_community_id not in community_ids:
                        raise HTTPException(409, "Eine verknüpfte Firma ist weder der bisherigen noch der neuen WEG zugeordnet")
                    if target_community_id not in community_ids:
                        linked.memberships.append(m.ContractorCommunity(community_id=target_community_id))
                        db.add(m.AuditLog(
                            actor=user.email, action="assign", entity=ENTITIES[area], entity_id=linked.id,
                            community_id=target_community_id,
                            details=json.dumps({"name": linked.name, "assigned": True}, ensure_ascii=False),
                        ))
                    continue

                if not hasattr(linked, "community_id"):
                    raise HTTPException(409, "Ein verknüpfter Eintrag unterstützt keine WEG-Zuordnung")
                if linked.community_id == target_community_id:
                    continue
                if linked.community_id != source_community_id:
                    raise HTTPException(409, "Ein verknüpfter Eintrag gehört nicht zur bisherigen WEG")
                before = linked.community_id
                linked.community_id = target_community_id
                if area == "items":
                    linked.updated_at = datetime.now(timezone.utc)
                db.flush()
                m.record_audit(db, user, "update", ENTITIES[area], linked.id,
                               json.dumps({"before": {"community_id": before},
                                           "after": {"community_id": target_community_id}}))

    @m.app.get("/api/meetings", response_model=list[MeetingOutput])
    def list_meetings(db: Session = Depends(m.get_scoped_db),
                      user=Depends(m.require_permission("meetings", "view"))):
        records = list(db.scalars(m.scoped_query(db, Meeting).order_by(Meeting.creation_date.desc(), Meeting.id.desc())))
        return meeting_responses(db, user, records)

    @m.app.get("/api/meetings-overview", response_model=list[MeetingOutput])
    def overview(db: Session = Depends(m.get_scoped_db),
                 user=Depends(m.require_permission("meetings", "view"))):
        ids = [community.id for community in m.accessible_communities(db, user)]
        records = list(db.scalars(select(Meeting).where(Meeting.community_id.in_(ids))
                                  .order_by(Meeting.creation_date.desc(), Meeting.id.desc())))
        return meeting_responses(db, user, records)

    @m.app.post("/api/meetings", response_model=MeetingOutput, status_code=201)
    def create_meeting(body: MeetingInput, db: Session = Depends(m.get_scoped_db),
                       user=Depends(m.require_permission("meetings", "create"))):
        community_id = assignment(db, user, body.community_id)
        validate_appointment(db, user, community_id, body.appointment_id)
        validate_status(db, body)
        db.info["community_id"] = community_id
        record = Meeting(**record_values(body, {"community_id"}), community_id=community_id)
        m.set_work_item_links(db, user, record, body, "meetings")
        db.add(record)
        db.flush()
        m.record_audit(db, user, "create", "meeting", record.id, record.title)
        db.commit()
        db.refresh(record)
        return meeting_responses(db, user, [record])[0]

    @m.app.get("/api/meetings/{record_id}", response_model=MeetingOutput)
    def get_meeting(record_id: int, db: Session = Depends(m.get_scoped_db),
                    user=Depends(m.require_permission("meetings", "view"))):
        record = m.scoped_record(db, Meeting, record_id)
        if record is None:
            raise HTTPException(404, "Besprechungspunkt nicht gefunden")
        return meeting_responses(db, user, [record])[0]

    @m.app.patch("/api/meetings/{record_id}", response_model=MeetingOutput)
    def update_meeting(record_id: int, body: MeetingInput, db: Session = Depends(m.get_scoped_db),
                       user=Depends(m.require_permission("meetings", "edit"))):
        existing = m.scoped_record(db, Meeting, record_id)
        if existing is None:
            raise HTTPException(404, "Besprechungspunkt nicht gefunden")
        community_id = assignment(db, user, body.community_id or existing.community_id)
        if "appointment_id" not in body.model_fields_set:
            body.appointment_id = existing.appointment_id
        validate_appointment(db, user, community_id, body.appointment_id,
                             existing.appointment_id if existing.community_id == community_id else None)
        body.community_id = community_id
        db.info["community_id"] = community_id
        validate_status(db, body, existing)
        if community_id != existing.community_id:
            transfer_linked_records(db, user, existing, body, existing.community_id, community_id)
        updated = m.apply_record_update(db, user, Meeting, record_id, body, "meeting", existing_record=existing)
        return meeting_responses(db, user, [updated])[0]

    @m.app.delete("/api/meetings/{record_id}", status_code=204)
    def delete_meeting(record_id: int, db: Session = Depends(m.get_scoped_db),
                       user=Depends(m.require_permission("meetings", "delete"))):
        m.delete_record(db, user, Meeting, record_id, "meeting")
